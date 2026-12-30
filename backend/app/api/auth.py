"""
QBO OAuth 2.0 + local auth routes.

GET  /auth/qbo/connect       → redirect to Intuit consent screen
GET  /auth/qbo/callback      → exchange code, store encrypted tokens, redirect to app
DELETE /auth/qbo/disconnect  → revoke token, clear DB fields
POST /auth/login             → local email/password login, returns JWT
POST /auth/refresh           → refresh JWT
POST /auth/register          → create company + owner user, returns JWT
POST /auth/2fa/setup         → generate TOTP secret, store pending in Redis
POST /auth/2fa/verify        → verify TOTP code, enable 2FA in DB
DELETE /auth/2fa/disable     → verify code, disable 2FA in DB
"""
import secrets
import logging
import json
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, field_validator
import re

from app.auth.oauth import (
    build_authorization_url, exchange_code_for_tokens, revoke_token as revoke_qbo_token,
    build_google_authorization_url, exchange_google_code_for_tokens, revoke_google_token,
)
from app.auth.jwt import (
    create_access_token, decode_access_token, decode_refresh_candidate,
    verify_password, hash_password, revoke_token, password_session_version,
)
from app.auth.rbac import get_current_user, oauth2_scheme, require_permission
from app.config import get_settings
from app.utils.encryption import encrypt, decrypt
from app.utils.qbo_token_store import create_qbo_client
from app.utils.rate_limiter import login_limiter, login_email_limiter, require_rate_limit, totp_limiter

log = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter()

# ─── Redis-backed OAuth state store ───────────────────────────────────────────
_OAUTH_STATE_TTL = 600  # 10 minutes


def _redis():
    import redis as _redis_lib
    return _redis_lib.from_url(settings.redis_url, decode_responses=True)


def _state_set(state: str, company_id: str) -> None:
    """Persist OAuth state centrally or refuse to start the consent flow."""
    try:
        if not _redis().setex(f"oauth_state:{state}", _OAUTH_STATE_TTL, company_id):
            raise RuntimeError("Redis rejected OAuth state write")
    except Exception:
        # No process-local fallback: callbacks can land on a different worker.
        # Never log Redis connection details, which may contain credentials.
        log.error("OAuth state store unavailable; refusing consent flow")
        raise HTTPException(
            status_code=503, detail="OAuth temporarily unavailable"
        ) from None


def _state_pop(state: str) -> str | None:
    """Atomically consume an OAuth state exactly once; fail closed on outage."""
    try:
        # GETDEL prevents two concurrent callbacks from reusing one state.
        return _redis().getdel(f"oauth_state:{state}")
    except Exception:
        log.error("OAuth state store unavailable; refusing callback")
        raise HTTPException(
            status_code=503, detail="OAuth temporarily unavailable"
        ) from None


# ─── QBO OAuth ────────────────────────────────────────────────────────────────

# Connecting or disconnecting a company integration changes where the
# company's data comes from, so it is owner-only — the same `manage_users`
# gate as Outlook, QuickBooks Desktop and the setup wizard.
_INTEGRATION_OWNER = require_permission("manage_users")

# Standard OAuth 2.0 / OpenID error codes. A provider-supplied `error` value is
# only ever a lookup key into this set: what goes into our redirect address
# and our log is always one of these constants, never the request's text.
_OAUTH_ERROR_CODES = frozenset({
    "access_denied", "invalid_request", "unauthorized_client",
    "unsupported_response_type", "invalid_scope", "server_error",
    "temporarily_unavailable", "interaction_required", "login_required",
    "consent_required", "account_selection_required", "invalid_client",
    "invalid_grant",
})


def _safe_oauth_reason(value: str) -> str:
    code = (value or "").strip().lower()
    return code if code in _OAUTH_ERROR_CODES else "error"


_GMAIL_REASON_ALLOWLIST = frozenset(_OAUTH_ERROR_CODES | {"token_exchange", "db_write", "error"})


def _gmail_settings_redirect(status: str, reason: str | None = None) -> str:
    base = f"{_app_base_url()}/settings?gmail={status}"
    if reason is None:
        return base
    safe_reason = reason if reason in _GMAIL_REASON_ALLOWLIST else "error"
    return f"{base}&reason={safe_reason}"


def _qbo_db():
    """Keep synchronous PostgREST requests bounded when used by QBO flows."""
    return create_qbo_client(settings)


def _qbo_generation(company_id: str) -> str | None:
    result = (
        _qbo_db().table("companies")
        .select("qbo_token_refreshed_at")
        .eq("id", company_id)
        .execute()
    )
    if not getattr(result, "data", None):
        raise RuntimeError("QBO connection has no company")
    return result.data[0].get("qbo_token_refreshed_at")


async def _qbo_start_state(company_id: str) -> str:
    """Bind this one-use consent state to the current DB connection version."""
    try:
        version = await run_in_threadpool(_qbo_generation, company_id)
    except Exception:
        log.error("QBO consent could not load the connection version")
        raise HTTPException(status_code=503, detail="QBO connection temporarily unavailable") from None

    state = secrets.token_urlsafe(32)
    _state_set(state, json.dumps({"company_id": company_id, "version": version}))
    return state


def _qbo_callback_state(state: str) -> tuple[str, str | None]:
    raw = _state_pop(state)
    try:
        value = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        value = None
    if not isinstance(value, dict) or not isinstance(value.get("company_id"), str) \
            or not value["company_id"] or "version" not in value:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")
    version = value["version"]
    if version is not None and not isinstance(version, str):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")
    return value["company_id"], version


def _qbo_store_connection(company_id: str, version: str | None, realm_id: str,
                          encrypted_access: str, encrypted_refresh: str,
                          expires_at: str) -> None:
    """A disconnect or newer token write invalidates a pending OAuth callback."""
    now = datetime.now(timezone.utc).isoformat()
    query = _qbo_db().table("companies").update({
        "qb_type": "online",
        "qb_connection_status": "connected",
        "qbo_realm_id": realm_id,
        "qbo_access_token": encrypted_access,
        "qbo_refresh_token": encrypted_refresh,
        "qbo_connected_at": now,
        "qbo_token_refreshed_at": now,
        "qbo_token_expires_at": expires_at,
    }).eq("id", company_id)
    query = query.is_("qbo_token_refreshed_at", "null") if version is None else \
        query.eq("qbo_token_refreshed_at", version)
    result = query.execute()
    if not getattr(result, "data", None):
        raise RuntimeError("QBO consent is stale or matched no company")


def _qbo_read_refresh(company_id: str) -> str | None:
    result = _qbo_db().table("companies").select("qbo_refresh_token").eq("id", company_id).execute()
    return result.data[0].get("qbo_refresh_token") if result.data else None


def _qbo_clear_connection(company_id: str) -> None:
    result = _qbo_db().table("companies").update({
        "qb_connection_status": "disconnected",
        "qbo_access_token": None,
        "qbo_refresh_token": None,
        "qbo_realm_id": None,
        # A timestamp change fences any callback started before disconnect.
        "qbo_token_refreshed_at": datetime.now(timezone.utc).isoformat(),
    }).eq("id", company_id).execute()
    if not getattr(result, "data", None):
        raise RuntimeError("QBO disconnect matched no company")

@router.get("/qbo/connect-url")
async def qbo_connect_url(user: dict = Depends(_INTEGRATION_OWNER)):
    """Return the QBO OAuth consent URL as JSON (frontend handles the redirect)."""
    state = await _qbo_start_state(user["company_id"])
    url = build_authorization_url(state)
    return {"url": url}


@router.get("/qbo/connect")
async def qbo_connect(user: dict = Depends(_INTEGRATION_OWNER)):
    """Initiate QBO OAuth 2.0 — redirect to Intuit consent screen."""
    state = await _qbo_start_state(user["company_id"])
    url = build_authorization_url(state)
    return RedirectResponse(url=url)


@router.get("/qbo/callback")
async def qbo_callback(
    code: Annotated[str, Query()] = "",
    state: Annotated[str, Query()] = "",
    realm_id: Annotated[str, Query(alias="realmId")] = "",
    error: Annotated[str, Query()] = "",
):
    """
    Intuit redirects here after the user approves or denies access.

    On success: exchange code for tokens, encrypt them, persist to Supabase,
    then redirect the user to the desktop/web app.
    On error: redirect to an error page.
    """
    if error:
        reason = _safe_oauth_reason(error)
        log.warning("QBO OAuth error during callback")
        return RedirectResponse(url=f"{_app_base_url()}/settings?qbo=error&reason={reason}")

    company_id, version = _qbo_callback_state(state)

    if not code or not realm_id:
        raise HTTPException(status_code=400, detail="Missing code or realmId from Intuit")

    # Exchange authorization code for tokens
    try:
        tokens = await exchange_code_for_tokens(code, realm_id)
    except Exception as exc:
        log.error("QBO token exchange failed: %s", exc)
        return RedirectResponse(url=f"{_app_base_url()}/settings?qbo=error&reason=token_exchange")

    # Encrypt tokens before storing
    encrypted_access = encrypt(tokens["access_token"], settings.secret_key)
    encrypted_refresh = encrypt(tokens["refresh_token"], settings.secret_key)

    from datetime import timedelta
    expires_at = (
        datetime.now(timezone.utc) + timedelta(seconds=tokens.get("expires_in", 3600))
    ).isoformat()

    # Persist with an atomic version guard; a disconnect invalidates old consent.
    try:
        await run_in_threadpool(
            _qbo_store_connection, company_id, version, realm_id,
            encrypted_access, encrypted_refresh, expires_at,
        )
        log.info("QBO tokens stored for company %s (realm %s)", company_id, realm_id)
    except Exception as exc:
        log.error("Failed to store QBO tokens for company %s: %s", company_id, exc)
        return RedirectResponse(url=f"{_app_base_url()}/settings?qbo=error&reason=db_write")

    return RedirectResponse(url=f"{_app_base_url()}/settings?qbo=connected")


@router.delete("/qbo/disconnect")
async def qbo_disconnect(user: dict = Depends(_INTEGRATION_OWNER)):
    """Revoke QBO tokens and clear connection in DB."""
    company_id = user["company_id"]

    try:
        from app.utils.encryption import decrypt
        encrypted_token = await run_in_threadpool(_qbo_read_refresh, company_id)
        if encrypted_token:
            token = decrypt(encrypted_token, settings.secret_key)
            await revoke_qbo_token(token)
        await run_in_threadpool(_qbo_clear_connection, company_id)
    except Exception as exc:
        log.error("QBO disconnect failed for %s: %s", company_id, exc)
        raise HTTPException(status_code=500, detail="Failed to disconnect QuickBooks")

    return {"status": "disconnected"}


# ─── Google OAuth (Gmail + Sheets) ───────────────────────────────────────────

@router.get("/gmail/connect-url")
async def gmail_connect_url(user: dict = Depends(_INTEGRATION_OWNER)):
    """Return the Google OAuth consent URL as JSON (frontend handles the redirect)."""
    state = secrets.token_urlsafe(32)
    _state_set(state, user["company_id"])
    url = build_google_authorization_url(state)
    return {"url": url}


@router.get("/gmail/callback")
async def gmail_callback(
    code: Annotated[str, Query()] = "",
    state: Annotated[str, Query()] = "",
    error: Annotated[str, Query()] = "",
):
    """
    Google redirects here after the user approves or denies access.
    Stores encrypted access + refresh tokens, then redirects back to the app.
    """
    from app.api import meet

    if state.startswith(meet.STATE_PREFIX):   # one person connecting Google Meet
        connected = await meet.finish_connection(state, code, error)
        return RedirectResponse(url=f"{_app_base_url()}/email?meet={'connected' if connected else 'error'}")

    if error:
        reason = _safe_oauth_reason(error)
        log.warning("Google OAuth error: %s", reason)
        return RedirectResponse(url=_gmail_settings_redirect("error", reason))

    company_id = _state_pop(state)
    if not company_id:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")

    if not code:
        raise HTTPException(status_code=400, detail="Missing code from Google")

    try:
        tokens = await exchange_google_code_for_tokens(code)
    except Exception as exc:
        log.error("Google token exchange failed: %s", exc)
        return RedirectResponse(url=f"{_app_base_url()}/settings?gmail=error&reason=token_exchange")

    encrypted_access = encrypt(tokens["access_token"], settings.secret_key)
    encrypted_refresh = encrypt(tokens["refresh_token"], settings.secret_key) if tokens["refresh_token"] else None

    try:
        from supabase import create_client
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        db.table("companies").update({
            "google_access_token":  encrypted_access,
            "google_refresh_token": encrypted_refresh,
            "google_connected_at":  datetime.now(timezone.utc).isoformat(),
        }).eq("id", company_id).execute()
        log.info("Google tokens stored for company %s", company_id)
    except Exception as exc:
        log.error("Failed to store Google tokens for company %s: %s", company_id, exc)
        return RedirectResponse(url=f"{_app_base_url()}/settings?gmail=error&reason=db_write")

    return RedirectResponse(url=f"{_app_base_url()}/settings?gmail=connected")


@router.delete("/gmail/disconnect")
async def gmail_disconnect(user: dict = Depends(_INTEGRATION_OWNER)):
    """Revoke Google tokens and clear connection in DB."""
    company_id = user["company_id"]

    try:
        from supabase import create_client
        from app.utils.encryption import decrypt
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        result = db.table("companies").select("google_access_token").eq("id", company_id).execute()
        company = result.data[0] if result.data else {}

        if company.get("google_access_token"):
            token = decrypt(company["google_access_token"], settings.secret_key)
            await revoke_google_token(token)

        db.table("companies").update({
            "google_access_token":  None,
            "google_refresh_token": None,
            "google_connected_at":  None,
        }).eq("id", company_id).execute()
    except Exception as exc:
        log.error("Google disconnect failed for %s: %s", company_id, exc)
        raise HTTPException(status_code=500, detail="Failed to disconnect Google")

    return {"status": "disconnected"}


# ─── Local auth ───────────────────────────────────────────────────────────────

# A code is valid for its 30-second step plus one step either side (about
# 90 seconds); remember used codes a little longer than that.
_TOTP_REPLAY_SECONDS = 120


def _verify_totp(user_id: str, secret: str, code: str | None, *,
                 valid_window: int = 1, invalid_status: int = 401,
                 invalid_detail: str = "Invalid 2FA code") -> None:
    """
    Check a 6-digit authenticator code for one account. Raises HTTPException.

    * Guesses are limited per ACCOUNT, not per client address, so a 6-digit
      code cannot be brute-forced by spreading attempts over many addresses.
    * A code is accepted once: a code seen over someone's shoulder or captured
      in transit cannot be replayed inside its validity window.
    """
    import pyotp

    if not totp_limiter.is_allowed(str(user_id)):
        raise HTTPException(
            status_code=429,
            detail="Too many authenticator codes tried. Wait a few minutes and try again.",
            headers={"Retry-After": str(totp_limiter.window_seconds)},
        )
    code = (code or "").strip().replace(" ", "")
    if not (len(code) == 6 and code.isdigit()) or not pyotp.TOTP(secret).verify(
        code, valid_window=valid_window
    ):
        raise HTTPException(status_code=invalid_status, detail=invalid_detail)
    try:
        first_use = _redis().set(f"totp_used:{user_id}:{code}", "1", nx=True, ex=_TOTP_REPLAY_SECONDS)
    except Exception:
        log.error("2FA replay check unavailable; refusing the code")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable") from None
    if not first_use:
        raise HTTPException(
            status_code=invalid_status,
            detail="That code was already used. Wait for the next one.",
        )


class LoginRequest(BaseModel):
    email: str | None = None
    password: str | None = None
    totp_code: str | None = None
    pre_auth_token: str | None = None  # mobile 2FA second step

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().lower()
        if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', v):
            raise ValueError("Invalid email address")
        return v


@router.post("/login")
async def login(body: LoginRequest, _=Depends(require_rate_limit(login_limiter))):
    """
    Authenticate with email + password, optionally with a TOTP code.

    Two-step mobile flow: first call returns requires_2fa + pre_auth_token;
    second call sends pre_auth_token + totp_code to complete authentication.
    """
    from supabase import create_client
    db = create_client(settings.supabase_url, settings.supabase_service_role_key)

    # ── Second-step: pre_auth_token + totp_code (mobile 2FA) ─────────────────
    if body.pre_auth_token and body.totp_code:
        payload = decode_access_token(body.pre_auth_token)
        if not payload:
            raise HTTPException(status_code=401, detail="Invalid or expired 2FA session")

        if payload.get("scope") != "2fa_pending":
            raise HTTPException(status_code=401, detail="Invalid token scope")

        user_id = payload.get("sub")
        try:
            result = (
                db.table("users")
                .select("id, company_id, role, is_active, totp_enabled, totp_secret, hashed_password")
                .eq("id", user_id)
                .execute()
            )
        except Exception as exc:
            log.error("2FA step-2 DB query failed: %s", exc)
            raise HTTPException(status_code=503, detail="Service temporarily unavailable")

        if not result.data:
            raise HTTPException(status_code=401, detail="User not found")

        user = result.data[0]
        if payload.get("pwd") != password_session_version(user["id"], user["hashed_password"]):
            raise HTTPException(status_code=401, detail="Credentials changed; sign in again")
        if not user.get("is_active", True):
            raise HTTPException(status_code=403, detail="Account disabled")
        if not user.get("totp_enabled") or not user.get("totp_secret"):
            raise HTTPException(status_code=400, detail="2FA not configured")

        try:
            secret = decrypt(user["totp_secret"], settings.secret_key)
        except Exception:
            raise HTTPException(status_code=500, detail="2FA configuration error")

        _verify_totp(user["id"], secret, body.totp_code)

        token = create_access_token({
            "sub": user["id"],
            "company_id": user["company_id"],
            "role": user["role"],
            "pwd": password_session_version(user["id"], user["hashed_password"]),
        })
        return {"access_token": token, "token_type": "bearer",
                "company_id": user["company_id"], "role": user["role"]}

    # ── First-step: email + password ──────────────────────────────────────────
    if not body.email or not body.password:
        raise HTTPException(status_code=422, detail="email and password are required")

    # Per-account throttle (in addition to the per-IP dependency above). The IP
    # limiter is only meaningful when the proxy's forwarded headers are trusted;
    # this one holds regardless of where the attempts come from.
    if not login_email_limiter.is_allowed(body.email.lower().strip()):
        raise HTTPException(
            status_code=429,
            detail="Too many sign-in attempts for this account. Try again in a few minutes.",
            headers={"Retry-After": str(login_email_limiter.window_seconds)},
        )

    try:
        result = (
            db.table("users")
            .select("id, company_id, role, hashed_password, is_active, totp_enabled, totp_secret")
            .eq("email", body.email.lower().strip())
            .execute()
        )
    except Exception as exc:
        log.error("Login DB query failed: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    users = result.data or []
    if not users or not verify_password(body.password, users[0]["hashed_password"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    user = users[0]
    if not user.get("is_active", True):
        raise HTTPException(status_code=403, detail="Account disabled")

    # ── 2FA enforcement ──────────────────────────────────────────────────────
    if user.get("totp_enabled") and user.get("totp_secret"):
        if not body.totp_code:
            # Password correct but 2FA required — return a short-lived pre-auth
            # token so the frontend can prompt for TOTP without re-sending password.
            from datetime import timedelta
            pre_auth = create_access_token(
                {"sub": user["id"], "scope": "2fa_pending",
                 "pwd": password_session_version(user["id"], user["hashed_password"])},
                expires_delta=timedelta(minutes=5),
            )
            return {
                "requires_2fa": True,
                "pre_auth_token": pre_auth,
            }
        # TOTP code supplied inline (web flow) — verify it
        try:
            secret = decrypt(user["totp_secret"], settings.secret_key)
        except Exception:
            raise HTTPException(status_code=500, detail="2FA configuration error")
        _verify_totp(user["id"], secret, body.totp_code)

    token = create_access_token({
        "sub": user["id"],
        "company_id": user["company_id"],
        "role": user["role"],
        "pwd": password_session_version(user["id"], user["hashed_password"]),
    })

    # Audit successful login (non-fatal)
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(
            db,
            company_id=user["company_id"],
            event_type="user_login",
            actor_id=user["id"],
            metadata={"role": user["role"]},
        )
    except Exception:
        pass

    return {
        "access_token": token,
        "token_type": "bearer",
        "company_id": user["company_id"],
        "role": user["role"],
    }


class RefreshRequest(BaseModel):
    access_token: str  # the current (possibly expired) token — we re-sign it


@router.post("/refresh")
async def refresh_token(body: RefreshRequest):
    """
    Issue a new JWT from a recently-valid token, with bounded renewal, revocation
    enforcement, and single-use rotation.

    Security properties:
    - A revoked token (logged out, or already rotated) cannot be refreshed.
    - Renewal is bounded: a token expired longer than the refresh window can NOT
      be renewed — the user must log in again. This prevents an old leaked token
      from being renewed indefinitely.
    - Refresh is single-use: the presented token's JTI is blacklisted when a new
      token is issued, so a captured token can't be replayed for a second refresh
      (reuse detection).
    """
    from app.auth.jwt import is_token_revoked, claim_jti_once

    # Authenticate the HMAC and validate the expiry claim's type without
    # enforcing elapsed time yet. Bounded renewal is enforced below.
    payload = decode_refresh_candidate(body.access_token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid token")

    user_id = payload.get("sub")
    company_id = payload.get("company_id")
    role = payload.get("role")
    jti = payload.get("jti")
    exp = payload.get("exp")
    if not user_id or not company_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")

    # Enforce revocation (logout / prior rotation): a blacklisted token is dead.
    try:
        revoked = bool(jti and is_token_revoked(jti, payload.get("iat")))
    except Exception as exc:
        from app.auth.jwt import RevocationStoreUnavailable
        if not isinstance(exc, RevocationStoreUnavailable):
            raise
        raise HTTPException(status_code=503, detail="Authentication temporarily unavailable") from exc
    if not jti or revoked:
        raise HTTPException(status_code=401, detail="Token revoked; please log in again")

    # Bound the renewal window. A token expired for longer than the refresh
    # window cannot be renewed — this caps the lifetime of a leaked token.
    refresh_window_seconds = settings.refresh_token_expire_days * 86400
    # Unlike the legacy path, a missing/invalid expiry can never be renewed.
    # decode_refresh_candidate already validates integer exp and signed HMAC.
    expired_for = datetime.now(timezone.utc).timestamp() - exp
    if expired_for > refresh_window_seconds:
        raise HTTPException(status_code=401, detail="Session expired; please log in again")

    # Only a user-session token can be refreshed into a user-session token.
    if payload.get("scope", "access") != "access":
        raise HTTPException(status_code=401, detail="Token is not refreshable")

    # Verify the user still exists and is active, and re-read role/company from
    # the DB so a demoted or moved user does not keep stale privileges for the
    # whole refresh window.
    try:
        from supabase import create_client
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        result = (
            db.table("users")
            .select("is_active, role, company_id, hashed_password")
            .eq("id", user_id)
            .execute()
        )
    except Exception as exc:
        log.error("Refresh token DB query failed: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if (not result.data or len(result.data) != 1
            or result.data[0].get("is_active") is not True):
        raise HTTPException(status_code=401, detail="User not found or disabled")

    current = result.data[0]
    from app.auth.rbac import ROLE_PERMISSIONS
    if current.get("role") not in ROLE_PERMISSIONS or not current.get("company_id"):
        raise HTTPException(status_code=401, detail="Invalid account permissions")
    role = current["role"]
    company_id = current["company_id"]

    try:
        current_pwd = password_session_version(user_id, current.get("hashed_password"))
    except (ValueError, TypeError):
        raise HTTPException(status_code=401, detail="Account credentials unavailable") from None
    if payload.get("pwd") != current_pwd:
        raise HTTPException(status_code=401, detail="Credentials changed; please log in again")

    new_token = create_access_token({"sub": user_id, "company_id": company_id,
                                     "role": role, "pwd": current_pwd})

    # Single-use rotation with atomic SET NX: simultaneous refresh requests
    # cannot both pass a separate GET + SET check. The mark must last until
    # this token can no longer be refreshed (its expiry + the refresh window),
    # not just the window from now, or it could be replayed near the end.
    if jti:
        try:
            claim_ttl = max(1, int(exp + refresh_window_seconds - datetime.now(timezone.utc).timestamp()))
            claimed = claim_jti_once(jti, ttl_seconds=claim_ttl)
        except Exception as exc:
            from app.auth.jwt import RevocationStoreUnavailable
            if not isinstance(exc, RevocationStoreUnavailable):
                raise
            raise HTTPException(status_code=503, detail="Authentication temporarily unavailable") from exc
        if not claimed:
            raise HTTPException(status_code=401, detail="Token already used; please log in again")

    return {"access_token": new_token, "token_type": "bearer"}


@router.post("/logout")
async def logout(
    token: str = Depends(oauth2_scheme),
    _user: dict = Depends(get_current_user),
):
    """
    Revoke the current JWT by adding its JTI to the Redis blacklist.
    The token becomes invalid immediately, even before its natural expiry.
    """
    try:
        revoke_token(token)
    except Exception as exc:
        from app.auth.jwt import RevocationStoreUnavailable
        if not isinstance(exc, RevocationStoreUnavailable):
            raise
        raise HTTPException(status_code=503, detail="Logout could not be confirmed") from exc
    return {"status": "logged_out"}


@router.get("/me")
async def get_me(user: dict = Depends(get_current_user)):
    """Return the current user's profile (id, name, email, role)."""
    try:
        from supabase import create_client
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        result = (
            db.table("users")
            .select("id, full_name, email, role, totp_enabled")
            .eq("id", user["sub"])
            .execute()
        )
    except Exception as exc:
        log.error("GET /auth/me DB query failed: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")

    # A profile without a tenant has no report mode. Deployed session
    # validation requires a company before any reporting data can be read.
    company_id = user.get("company_id")
    if not isinstance(company_id, str) or not company_id.strip():
        return result.data[0]
    from app.reporting.cutover import report_access_mode
    return {**result.data[0], "report_access_mode": report_access_mode(settings, company_id)}


# ─── Registration ─────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    company_name: str
    email: str
    password: str
    full_name: str = ""

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', v):
            raise ValueError("Invalid email address")
        return v

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72 or "\x00" in v:
            raise ValueError("Password must be at most 72 UTF-8 bytes and contain no null characters")
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if not re.search(r'[A-Za-z]', v):
            raise ValueError("Password must contain at least one letter")
        if not re.search(r'[0-9]', v):
            raise ValueError("Password must contain at least one number")
        return v


@router.post("/register", status_code=201)
async def register(body: RegisterRequest, background: BackgroundTasks = None, _=Depends(require_rate_limit(login_limiter))):
    """Atomically create company, security defaults and owner or create nothing.

    Unlike the previous multi-request Supabase path, this flow never needs a
    service-role company DELETE for partial-registration cleanup.  Duplicate
    email races are resolved by the database's users_email_key constraint.
    """
    import asyncpg
    from app.auth.registration import create_company_owner_transactionally
    from app.domain.policy import _default_rules

    # Hash before opening a DB transaction; failures never create a company.
    try:
        password_hash = hash_password(body.password)
    except Exception:
        log.error("Registration password hashing unavailable")
        raise HTTPException(status_code=503, detail="Registration temporarily unavailable") from None

    try:
        if settings.secretaryai_restricted_registrar_enabled:
            # Staging pilot: isolated, least-privilege DB identity. If its
            # credentials or private RPC are missing, fail CLOSED. Never
            # downgrade to the ordinary privileged DATABASE_URL.
            from app.auth.registrar_rpc import create_owner_using_registrar
            user = await create_owner_using_registrar(
                database_url=settings.secretaryai_registrar_database_url,
                expected_project_ref=settings.secretaryai_expected_supabase_project_ref,
                company_name=body.company_name,
                email=body.email,
                hashed_password=password_hash,
                full_name=body.full_name,
            )
        else:
            # Compatibility path retained until dedicated staging registrar
            # and independent legal erasure service are actually provisioned.
            user = await create_company_owner_transactionally(
                database_url=settings.database_url,
                company_name=body.company_name,
                email=body.email,
                hashed_password=password_hash,
                full_name=body.full_name,
                policy_rules_factory=_default_rules,
            )
    except asyncpg.UniqueViolationError as exc:
        # Only a verified email uniqueness violation means a duplicate user.
        # Other constraints must fail closed instead of masking schema drift.
        if exc.constraint_name == "users_email_key":
            raise HTTPException(status_code=409, detail="Email already registered") from None
        log.error("Atomic registration uniqueness failure (%s)", exc.constraint_name)
        raise HTTPException(status_code=503, detail="Registration temporarily unavailable") from None
    except Exception as exc:
        # Never log passwords, SQL parameters, hashed_password, or tokens.
        log.error("Atomic registration unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Registration temporarily unavailable") from None

    company_id = user["company_id"]
    token = create_access_token({
        "sub": user["id"],
        "company_id": company_id,
        "role": "owner",
        "pwd": password_session_version(user["id"], password_hash),
    })
    log.info("New owner registered: user=%s company=%s", user["id"], company_id)

    # Preserve best-effort auditing after the committed transaction.  No
    # audit failure may revert the now-complete usable registration.
    try:
        from supabase import create_client
        from app.utils.audit import write_audit_event
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        write_audit_event(
            db,
            company_id=company_id,
            event_type="company_registered",
            actor_id=user["id"],
            metadata={"role": "owner"},
        )
    except Exception:
        pass

    # Reply first; a slow or switched-off mail provider never blocks sign-up.
    from app.api.account_security import send_verification_email
    if background is not None:
        background.add_task(send_verification_email, str(user["id"]), str(company_id), body.email)

    return {
        "access_token": token,
        "token_type": "bearer",
        "company_id": company_id,
        "role": "owner",
    }


async def _seed_company_defaults(company_id: str, db) -> None:
    """
    Idempotent — seeds company_features flags and default policy_rules for a
    newly registered company. Safe to call multiple times.
    """
    # 1. company_features — per-tenant feature flags
    db.table("company_features").upsert(
        {
            "company_id": company_id,
            "computer_use_enabled": False,
            "browser_auto_enabled": True,
            "require_approval_above": "500.00",
            "file_ingestion_enabled": True,
        },
        on_conflict="company_id",
    ).execute()

    # 2. policy_rules — default allow/deny rules
    from app.domain.policy import PolicyEngine
    engine = PolicyEngine(company_id=company_id, db=db)
    await engine.seed_defaults()


# ─── Two-factor authentication ────────────────────────────────────────────────

class TwoFACodeRequest(BaseModel):
    code: str


@router.post("/2fa/setup")
async def twofa_setup(user: dict = Depends(get_current_user)):
    """
    Generate a TOTP secret for the authenticated user and store it in Redis
    pending verification.  Returns the secret and an otpauth:// URL for QR
    code generation.  Does NOT persist to DB until /2fa/verify is called.
    """
    import pyotp

    secret = pyotp.random_base32()
    user_id = user["sub"]

    # Fetch user email for the otpauth URL label
    try:
        from supabase import create_client
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        result = db.table("users").select("email").eq("id", user_id).execute()
    except Exception as exc:
        log.error("2FA setup DB query failed for user %s: %s", user_id, exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")

    email = result.data[0]["email"]

    # Store pending secret in Redis with 10-minute TTL
    try:
        r = _redis()
        r.setex(f"2fa_pending:{user_id}", 600, secret)
    except Exception as exc:
        log.error("2FA setup Redis write failed for user %s: %s", user_id, exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    otpauth_url = f"otpauth://totp/SecretaryAI:{email}?secret={secret}&issuer=SecretaryAI"
    return {"secret": secret, "otpauth_url": otpauth_url}


@router.post("/2fa/verify")
async def twofa_verify(body: TwoFACodeRequest, user: dict = Depends(get_current_user)):
    """
    Verify a TOTP code against the pending secret stored in Redis.
    On success, saves the encrypted secret to the DB and enables 2FA.
    """
    import pyotp

    user_id = user["sub"]

    # Retrieve pending secret from Redis
    try:
        r = _redis()
        secret = r.get(f"2fa_pending:{user_id}")
    except Exception as exc:
        log.error("2FA verify Redis read failed for user %s: %s", user_id, exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not secret:
        raise HTTPException(status_code=400, detail="No pending 2FA setup found; call /2fa/setup first")

    if not pyotp.TOTP(secret).verify(body.code):
        raise HTTPException(status_code=400, detail="Invalid verification code")

    # Persist encrypted secret and enable 2FA
    try:
        from supabase import create_client
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        db.table("users").update({
            "totp_secret": encrypt(secret, settings.secret_key),
            "totp_enabled": True,
        }).eq("id", user_id).execute()
    except Exception as exc:
        log.error("2FA verify DB update failed for user %s: %s", user_id, exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    # Clean up pending Redis key
    try:
        r = _redis()
        r.delete(f"2fa_pending:{user_id}")
    except Exception as exc:
        log.warning("2FA verify Redis cleanup failed for user %s: %s", user_id, exc)

    log.info("2FA enabled for user %s", user_id)
    return {"enabled": True}


@router.delete("/2fa/disable")
async def twofa_disable(body: TwoFACodeRequest, user: dict = Depends(get_current_user)):
    """
    Disable 2FA for the authenticated user after verifying the current TOTP code.
    """
    user_id = user["sub"]

    # Fetch current encrypted TOTP secret from DB
    try:
        from supabase import create_client
        db = create_client(settings.supabase_url, settings.supabase_service_role_key)
        result = (
            db.table("users")
            .select("totp_secret, totp_enabled")
            .eq("id", user_id)
            .execute()
        )
    except Exception as exc:
        log.error("2FA disable DB query failed for user %s: %s", user_id, exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")

    row = result.data[0]
    if not row.get("totp_enabled") or not row.get("totp_secret"):
        raise HTTPException(status_code=400, detail="2FA is not enabled for this account")

    secret = decrypt(row["totp_secret"], settings.secret_key)

    # Same strictness and answer as before (current step only, 400), plus
    # the per-account limit and single use.
    _verify_totp(user_id, secret, body.code, valid_window=0,
                 invalid_status=400, invalid_detail="Invalid verification code")

    # Disable 2FA in DB
    try:
        db.table("users").update({
            "totp_enabled": False,
            "totp_secret": None,
        }).eq("id", user_id).execute()
    except Exception as exc:
        log.error("2FA disable DB update failed for user %s: %s", user_id, exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    log.info("2FA disabled for user %s", user_id)
    return {"enabled": False}


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _app_base_url() -> str:
    if settings.frontend_url:
        return settings.frontend_url.rstrip("/")
    if settings.debug:
        return "http://localhost:5173"
    return "https://lionbi.app"
