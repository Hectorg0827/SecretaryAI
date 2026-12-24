"""Password recovery and password changes for existing accounts.

Uses the current `users.hashed_password` field, not the older Pass 4 database
layout. Reset links are short-lived, single-use opaque tokens held only as
SHA-256 digests in Redis. Staging only ever emails its one approved mailbox;
production emails account holders once account email is switched on.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool

from app.auth.jwt import create_access_token, hash_password, password_session_version, verify_password
from app.auth.rbac import get_current_user
from app.config import get_settings
from app.utils.deployment import (
    deployed_environment, identity_email_allowed, product_name, trusted_web_origin,
)
from app.utils.qbo_token_store import create_qbo_client
from app.utils.rate_limiter import RedisRateLimiter, require_rate_limit


router = APIRouter()
log = logging.getLogger(__name__)
_RESET_SECONDS = 30 * 60
_RESET_PREFIX = "lionbi_password_reset:"
_KDF_ITERATIONS = 100_000
_IP_LIMITER = RedisRateLimiter(max_calls=10, window_seconds=60, prefix="rl:account-recovery")
_EMAIL_LIMITER = RedisRateLimiter(max_calls=3, window_seconds=60 * 60, prefix="rl:password-reset-email")
_CHANGE_LIMITER = RedisRateLimiter(max_calls=5, window_seconds=15 * 60, prefix="rl:change-password")


def _is_plausible_email(value: str) -> bool:
    """Linear-time email syntax check immune to regex backtracking."""
    if not value or len(value) > 254 or any(ch.isspace() for ch in value):
        return False
    local, sep, domain = value.partition("@")
    if not sep or not local or "@" in domain:
        return False
    host, dot, tld = domain.rpartition(".")
    return bool(dot and host and tld and not host.startswith(".") and ".." not in domain)


def _settings():
    settings = get_settings()
    if not deployed_environment(settings):
        raise HTTPException(status_code=404, detail="Not found")
    return settings


def _db():
    return create_qbo_client(get_settings())


def _redis():
    import redis
    return redis.from_url(get_settings().redis_url, decode_responses=True)


def _fingerprint(password_hash: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256",
        password_hash.encode("utf-8"),
        b"lionbi-pw-fingerprint-v1",
        _KDF_ITERATIONS,
    ).hex()


def _reset_key(token: str) -> str:
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        token.encode("utf-8"),
        b"lionbi-reset-token-v1",
        _KDF_ITERATIONS,
    ).hex()
    return f"{_RESET_PREFIX}{digest}"


def _reset_url(token: str, settings) -> str:
    origin = trusted_web_origin(settings)
    if origin is None:
        raise HTTPException(status_code=503, detail="Recovery URL not configured safely")
    # The fragment stays in the browser and is not sent in the HTTP request.
    return f"{origin}/reset-password#token={token}"


def _send_reset_mail(email: str, url: str, settings) -> None:
    _send_identity_mail(email, f"{product_name(settings)} — Reset your password", (
        f"Someone requested a password reset for your {product_name(settings)} account.\n\n"
        "Open this link within 30 minutes to choose a new password:\n"
        f"{url}\n\nIf you didn't request this, you can ignore this email.\n\nLion BI"
    ), settings)


def _send_identity_mail(email: str, subject: str, message: str, settings) -> None:
    if not identity_email_allowed(settings, email):
        raise HTTPException(status_code=403, detail="Account emails are disabled")
    resend_key = settings.resend_api_key or settings.resed_api_key
    if resend_key:
        import httpx
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
            json={"from": settings.from_email, "to": [email], "subject": subject, "text": message},
            timeout=10.0,
        )
        if response.status_code not in (200, 201, 202):
            raise RuntimeError("Mail provider rejected the account email")
        return
    if settings.sendgrid_api_key:
        from sendgrid import SendGridAPIClient
        from sendgrid.helpers.mail import Mail
        response = SendGridAPIClient(api_key=settings.sendgrid_api_key).send(
            Mail(from_email=settings.from_email, to_emails=email, subject=subject,
                 plain_text_content=message)
        )
        if response.status_code not in (200, 201, 202):
            raise RuntimeError("Mail provider rejected the account email")
        return
    raise RuntimeError("No identity email provider configured")


def _require_audit(db, *, company_id: str, actor_id: str, event_type: str) -> None:
    from app.utils.audit import write_audit_event
    try:
        audit_id = write_audit_event(
            db, company_id=company_id, event_type=event_type,
            actor_id=actor_id, action_class="commit", capability="account_security",
            path_used="api", metadata={"gate": "password_security"},
        )
    except Exception:
        audit_id = None
    if not audit_id:
        raise HTTPException(status_code=503, detail="Account security audit unavailable")


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=254)


def _valid_password(value: str) -> str:
    if (len(value) < 8 or len(value.encode("utf-8")) > 72 or "\x00" in value
            or not re.search(r"[A-Za-z]", value) or not re.search(r"[0-9]", value)):
        raise ValueError("Password needs 8+ characters including a letter and number (72-byte limit)")
    return value


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=200)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return _valid_password(value)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return _valid_password(value)


@router.post("/forgot-password", dependencies=[Depends(require_rate_limit(_IP_LIMITER))])
async def forgot_password(body: ForgotPasswordRequest, background: BackgroundTasks = None):
    settings = _settings()
    generic = {"status": "ok", "message": "If that email has an account, a reset link is on its way."}
    email = body.email.strip().lower()
    if (deployed_environment(settings) == "production"
            and not settings.secretaryai_invite_delivery_enabled):
        # Same answer for every address, so it reveals nothing about accounts,
        # and nobody waits for an email that cannot be sent.
        raise HTTPException(
            status_code=503,
            detail="Password reset emails are not switched on yet. Please contact support.",
        )
    # Staging: never email an unapproved test mailbox or reveal whether it exists.
    if not _is_plausible_email(email) or not identity_email_allowed(settings, email):
        return generic
    if not _EMAIL_LIMITER.is_allowed(email):
        return generic
    if background is None:
        await _issue_reset_link(email, settings)
    else:
        # Reply first: otherwise a slower answer would show that an account exists.
        background.add_task(_issue_reset_link, email, settings)
    return generic


async def _issue_reset_link(email: str, settings) -> None:
    """Email a one-use link if the account exists. Never raises or reports back."""
    try:
        db = _db()
        rows = db.table("users").select("id,company_id,hashed_password,is_active").eq(
            "email", email
        ).limit(2).execute().data
    except Exception:
        log.warning("Password recovery lookup unavailable")
        return
    if len(rows or []) != 1 or rows[0].get("is_active") is not True or not rows[0].get("hashed_password"):
        return
    row = rows[0]
    try:
        _require_audit(db, company_id=row["company_id"], actor_id=row["id"],
                       event_type="password_reset_link_requested")
        token = secrets.token_urlsafe(32)
        key = _reset_key(token)
        value = json.dumps({"user_id": row["id"], "company_id": row["company_id"],
                            "password_fingerprint": _fingerprint(row["hashed_password"])})
        if not _redis().setex(key, _RESET_SECONDS, value):
            raise RuntimeError("Recovery token not saved")
        try:
            await run_in_threadpool(_send_reset_mail, email, _reset_url(token, settings), settings)
        except Exception:
            try:
                _redis().delete(key)
            except Exception:
                log.warning("Could not revoke undelivered password reset link")
            raise
    except Exception:
        log.warning("Password recovery request could not be delivered")


@router.post("/reset-password", dependencies=[Depends(require_rate_limit(_IP_LIMITER))])
async def reset_password(body: ResetPasswordRequest):
    _settings()
    bad = HTTPException(status_code=400, detail="This reset link is invalid or expired")
    try:
        raw = _redis().getdel(_reset_key(body.token))
    except Exception:
        raise HTTPException(status_code=503, detail="Password recovery temporarily unavailable") from None
    if not raw:
        raise bad
    try:
        link = json.loads(raw)
        user_id, company_id = str(UUID(link["user_id"])), str(UUID(link["company_id"]))
        fingerprint = link["password_fingerprint"]
        if not isinstance(fingerprint, str):
            raise ValueError("Invalid password marker")
    except (ValueError, TypeError, KeyError):
        raise bad from None
    db = _db()
    try:
        rows = db.table("users").select("id,company_id,hashed_password,is_active").eq(
            "id", user_id
        ).eq("company_id", company_id).limit(2).execute().data
    except Exception:
        raise HTTPException(status_code=503, detail="Password recovery temporarily unavailable") from None
    if (len(rows or []) != 1 or rows[0].get("is_active") is not True
            or not isinstance(rows[0].get("hashed_password"), str)
            or not hmac.compare_digest(_fingerprint(rows[0]["hashed_password"]), fingerprint)):
        raise bad
    old_hash = rows[0]["hashed_password"]
    new_hash = await run_in_threadpool(hash_password, body.new_password)
    _require_audit(db, company_id=company_id, actor_id=user_id,
                   event_type="password_reset_change_requested")
    try:
        updated = db.table("users").update({"hashed_password": new_hash}).eq(
            "id", user_id
        ).eq("company_id", company_id).eq("hashed_password", old_hash).eq(
            "is_active", True
        ).execute().data
    except Exception:
        raise HTTPException(status_code=503, detail="Password recovery temporarily unavailable") from None
    if len(updated or []) != 1:
        raise bad
    # Changing the password hash makes every prior access and refresh JWT's
    # signed `pwd` claim stale, across workers/devices, without a DB migration.
    try:
        _require_audit(db, company_id=company_id, actor_id=user_id,
                       event_type="password_reset_completed")
    except HTTPException:
        log.warning("Password reset completion event unavailable after write")
    return {"status": "ok", "message": "Password changed. Please sign in."}


@router.post("/change-password")
async def change_password(body: ChangePasswordRequest, actor: dict = Depends(get_current_user)):
    _settings()
    if not _CHANGE_LIMITER.is_allowed(actor["sub"]):
        raise HTTPException(status_code=429, detail="Too many password changes attempted")
    db = _db()
    try:
        rows = db.table("users").select("id,company_id,role,hashed_password,is_active").eq(
            "id", actor["sub"]
        ).eq("company_id", actor["company_id"]).limit(2).execute().data
    except Exception:
        raise HTTPException(status_code=503, detail="Account temporarily unavailable") from None
    if len(rows or []) != 1 or rows[0].get("is_active") is not True:
        raise HTTPException(status_code=401, detail="Account unavailable")
    user = rows[0]
    if user["role"] != actor["role"] or not verify_password(body.current_password, user["hashed_password"]):
        raise HTTPException(status_code=400, detail="Current password is incorrect or session changed")
    new_hash = await run_in_threadpool(hash_password, body.new_password)
    _require_audit(db, company_id=actor["company_id"], actor_id=actor["sub"],
                   event_type="password_change_requested")
    try:
        updated = db.table("users").update({"hashed_password": new_hash}).eq(
            "id", actor["sub"]
        ).eq("company_id", actor["company_id"]).eq("role", user["role"]).eq(
            "hashed_password", user["hashed_password"]
        ).eq("is_active", True).execute().data
    except Exception:
        raise HTTPException(status_code=503, detail="Password change temporarily unavailable") from None
    if len(updated or []) != 1:
        raise HTTPException(status_code=409, detail="Account changed; please sign in again")
    try:
        _require_audit(db, company_id=actor["company_id"], actor_id=actor["sub"],
                       event_type="password_changed")
    except HTTPException:
        log.warning("Password-change completion event unavailable after write")
    return {"status": "ok", "access_token": create_access_token({
        "sub": user["id"], "company_id": user["company_id"], "role": user["role"],
        "pwd": password_session_version(user["id"], new_hash),
    }), "token_type": "bearer"}


# ── Confirming that a new owner really has the email address they typed ──────

_VERIFY_SECONDS = 48 * 60 * 60
_VERIFY_PREFIX = "lionbi_verify_email:"
_VERIFY_LIMITER = RedisRateLimiter(max_calls=3, window_seconds=60 * 60, prefix="rl:verify-email")


def _verify_key(token: str) -> str:
    # The token is 32 random bytes, so one SHA-256 is enough to store it safely.
    return _VERIFY_PREFIX + hashlib.sha256(token.encode("utf-8")).hexdigest()


async def send_verification_email(user_id: str, company_id: str, email: str) -> bool:
    """Email a one-use link. False when account emails are off or it could not go."""
    settings = get_settings()
    try:
        origin = trusted_web_origin(settings)
        if origin is None or not deployed_environment(settings) or not identity_email_allowed(settings, email):
            return False
        token = secrets.token_urlsafe(32)
        if not _redis().setex(_verify_key(token), _VERIFY_SECONDS,
                              json.dumps({"user_id": user_id, "company_id": company_id, "email": email})):
            return False
        await run_in_threadpool(_send_identity_mail, email, f"{product_name(settings)} — Confirm your email", (
            f"Welcome to {product_name(settings)}.\n\nOpen this link within 48 hours to confirm your email address:\n"
            f"{origin}/verify-email#token={token}\n\nIf you did not create this account, ignore this email.\n\nLion BI"
        ), settings)
        return True
    except Exception as exc:
        log.warning("Email confirmation could not be sent (%s)", type(exc).__name__)
        return False


class VerifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=200)


@router.post("/verify-email", dependencies=[Depends(require_rate_limit(_IP_LIMITER))])
async def verify_email(body: VerifyEmailRequest):
    from datetime import datetime, timezone

    _settings()
    bad = HTTPException(status_code=400, detail="This link is invalid or expired. Sign in and ask for a new one.")
    try:
        raw = _redis().getdel(_verify_key(body.token))
    except Exception:
        raise HTTPException(status_code=503, detail="Email confirmation is temporarily unavailable") from None
    if not raw:
        raise bad
    try:
        link = json.loads(raw)
        user_id, company_id, email = str(UUID(link["user_id"])), str(UUID(link["company_id"])), str(link["email"])
    except (ValueError, TypeError, KeyError):
        raise bad from None
    try:
        # The address is checked too: a link never confirms a different address.
        updated = _db().table("users").update({"email_verified_at": datetime.now(timezone.utc).isoformat()}).eq(
            "id", user_id).eq("company_id", company_id).eq("email", email).execute().data
    except Exception:
        raise HTTPException(status_code=503, detail="Email confirmation is temporarily unavailable") from None
    if len(updated or []) != 1:
        raise bad
    return {"status": "ok", "message": "Your email address is confirmed."}


@router.get("/verify-email/status")
async def verification_status(actor: dict = Depends(get_current_user)):
    try:
        rows = _db().table("users").select("email,email_verified_at").eq("id", actor["sub"]).eq(
            "company_id", actor["company_id"]).limit(1).execute().data
    except Exception:
        raise HTTPException(status_code=503, detail="Account temporarily unavailable") from None
    if not rows:
        raise HTTPException(status_code=404, detail="Account not found")
    return {"email": rows[0].get("email"), "verified": bool(rows[0].get("email_verified_at"))}


@router.post("/verify-email/send")
async def resend_verification(actor: dict = Depends(get_current_user)):
    state = await verification_status(actor)
    if state["verified"]:
        return {"status": "already_verified"}
    if not _VERIFY_LIMITER.is_allowed(actor["sub"]):
        raise HTTPException(status_code=429, detail="Too many emails requested. Please wait an hour.")
    if not await send_verification_email(actor["sub"], actor["company_id"], state["email"]):
        raise HTTPException(status_code=503, detail="The email could not be sent. Please try again later or contact support.")
    return {"status": "sent"}
