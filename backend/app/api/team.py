"""Owner-controlled team invitations and staff management.

Unlike the public company-registration route, this flow never creates another
company and never gives the inviting owner access to the recipient's token or
password. Staging only ever emails its one approved test mailbox.
"""

import hashlib
import json
import logging
import re
import secrets
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool

from app.auth.jwt import hash_password
from app.auth.rbac import get_current_user
from app.config import get_settings
from app.middleware.subscription_guard import require_active_subscription
from app.utils.deployment import (
    deployed_environment, identity_email_allowed, product_name, trusted_web_origin,
)
from app.utils.qbo_token_store import create_qbo_client
from app.utils.rate_limiter import RedisRateLimiter, login_limiter, require_rate_limit


from app.services.entitlements import require_user_seat_available  # noqa: E402

router = APIRouter()
log = logging.getLogger(__name__)
_TTL_SECONDS = 48 * 60 * 60
_REDIS_PREFIX = "secretaryai_manager_invite:"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Anyone can register a company, so cap how many strangers one can email a day.
_COMPANY_INVITE_LIMITER = RedisRateLimiter(
    max_calls=20, window_seconds=24 * 60 * 60, prefix="rl:team-invite-company")
_ROLE_LABELS = {
    "manager": "Manager",
    "sales_rep": "Sales Representative",
    "back_office": "Back Office",
    "finance_controller": "Finance Controller",
    "ar_specialist": "Accounts Receivable Specialist",
    "ap_specialist": "Accounts Payable Specialist",
    "pricing_billbacks": "Pricing & Billbacks Specialist",
    "warehouse": "Warehouse",
    "compliance": "Compliance",
    "accounting": "Accounting",
}
InvitableRole = Literal[
    "manager", "finance_controller", "ar_specialist", "ap_specialist", "pricing_billbacks",
    "warehouse", "compliance", "accounting", "sales_rep", "back_office",
]
# Staff roles: least-privilege sets in app/auth/rbac.py. Warehouse, compliance
# and accounting are also limited by DepartmentRoleBoundary. Not finance roles.
_STAFF_ROLES = frozenset({"warehouse", "compliance", "accounting", "sales_rep", "back_office"})


def _require_role_gate_audit(db, company_id: str, stage: str, actor: str, role: str) -> None:
    """Finance roles keep their existing gate; staff roles get their own audit."""
    if role == "manager":
        return
    if role in _STAFF_ROLES:
        _require_staff_role_audit(db, company_id, f"staff_role_{stage}_attempt", actor, role)
    else:
        _require_finance_audit(db, company_id, f"finance_role_{stage}_attempt", actor, role)


def _require_staff_role_audit(db, company_id: str, event: str, actor: str, role: str) -> None:
    """A missing audit record must block new staff-role access."""
    try:
        from app.utils.audit import write_audit_event
        audit_id = write_audit_event(
            db, company_id=company_id, event_type=event, actor_id=actor,
            metadata={"role": role, "gate": "staff_role"},
        )
    except Exception:
        audit_id = None
    if not audit_id:
        raise HTTPException(status_code=503, detail="Staff role audit unavailable")


def _team_settings():
    settings = get_settings()
    if not deployed_environment(settings):
        raise HTTPException(status_code=404, detail="Not found")
    return settings


def _db():
    return create_qbo_client(get_settings())


def _redis():
    import redis
    return redis.from_url(get_settings().redis_url, decode_responses=True)


def _owner_record(db, actor: dict) -> dict:
    """Enforce current database role; JWT roles alone can become stale."""
    if actor.get("role") != "owner" or not actor.get("sub") or not actor.get("company_id"):
        raise HTTPException(status_code=403, detail="Only an active company owner can invite managers")
    try:
        rows = (
            db.table("users").select("id,company_id,role,is_active")
            .eq("id", actor["sub"]).eq("company_id", actor["company_id"])
            .limit(2).execute().data
        )
    except Exception:
        raise HTTPException(status_code=503, detail="User authorization unavailable") from None
    if len(rows or []) != 1 or rows[0].get("role") != "owner" or rows[0].get("is_active") is not True:
        raise HTTPException(status_code=403, detail="Only an active company owner can invite managers")
    return rows[0]


def _email_is_verified(db, actor: dict) -> bool:
    try:
        rows = (db.table("users").select("email_verified_at").eq("id", actor["sub"])
                .eq("company_id", actor["company_id"]).limit(1).execute().data)
    except Exception:
        raise HTTPException(status_code=503, detail="Account lookup unavailable") from None
    return bool(rows and rows[0].get("email_verified_at"))


def _member_record(db, company_id: str, member_id: UUID) -> dict:
    """Never resolve an employee outside the authenticated owner's company."""
    try:
        rows = (
            db.table("users").select("id,company_id,role,is_active")
            .eq("id", str(member_id)).eq("company_id", company_id)
            .limit(2).execute().data
        )
    except Exception:
        raise HTTPException(status_code=503, detail="Team member lookup unavailable") from None
    if len(rows or []) != 1:
        raise HTTPException(status_code=404, detail="Team member not found")
    return rows[0]


class InviteTeamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=254)
    full_name: str = Field(min_length=2, max_length=120)
    role: InvitableRole = "manager"

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not _EMAIL.fullmatch(value):
            raise ValueError("Invalid email address")
        return value

    @field_validator("full_name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Please provide the full name")
        # The name is printed in the invitation email: no links or extra lines.
        if "://" in value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("Please provide a plain name")
        return value


# Preserve the old test/import name while the endpoint remains stable.
InviteManagerRequest = InviteTeamRequest


class AcceptInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=200)
    password: str

    @field_validator("password")
    @classmethod
    def valid_password(cls, value: str) -> str:
        if (len(value) < 8 or len(value.encode("utf-8")) > 72 or "\x00" in value
                or not re.search(r"[A-Za-z]", value) or not re.search(r"[0-9]", value)):
            raise ValueError("Password needs 8+ characters, including a letter and number (72-byte maximum)")
        return value


class ChangeTeamRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: InvitableRole


def _invitation_url(raw_token: str) -> str:
    origin = trusted_web_origin(_team_settings())
    if origin is None:
        raise HTTPException(status_code=503, detail="Invitation URL not configured safely")
    # Fragment is not sent to the web server in HTTP requests or referrer headers.
    return f"{origin}/accept-invite#token={raw_token}"


def _send_invite_email(
    email: str, full_name: str, link: str, settings, role: InvitableRole = "manager",
) -> None:
    """One explicitly gated identity email; never use ordinary business email flows."""
    if not settings.secretaryai_invite_delivery_enabled:
        raise HTTPException(status_code=503, detail="Invitation email delivery is not enabled")
    if not identity_email_allowed(settings, email):
        raise HTTPException(status_code=403, detail="Invitation recipient is not authorized in staging")
    if role not in _ROLE_LABELS:
        raise HTTPException(status_code=403, detail="Invitation role is not authorized")

    title = _ROLE_LABELS[role]
    subject = f"{product_name(settings)} — {title} invitation"
    joining = ("Lion Business Intelligence (Lion BI)"
               if deployed_environment(settings) == "production"
               else "Lion Business Intelligence (Lion BI) staging")
    body = (
        f"Hello {full_name},\n\n"
        f"You have been invited to join {joining} as a {title}. "
        "To accept, open this link and choose your own password:\n\n"
        f"{link}\n\n"
        "This invitation expires in 48 hours and can be used only once. "
        "If you did not expect it, you can ignore this message.\n\n"
        "Lola\nYour AI business assistant at Lion BI\n"
    )

    # Accept the correctly spelled key as well as the legacy RESED_API_KEY name.
    resend_key = settings.resend_api_key or settings.resed_api_key
    if resend_key:
        import httpx
        try:
            response = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
                json={
                    "from": settings.from_email,
                    "to": [email],
                    "subject": subject,
                    "text": body,
                },
                timeout=10.0,
            )
            if response.status_code not in (200, 201, 202):
                raise RuntimeError("Email provider rejected invitation")
        except Exception:
            log.warning("Invitation provider did not accept the email")
            raise HTTPException(status_code=503, detail="Could not send invitation; check email provider") from None
        return

    if settings.sendgrid_api_key:
        from sendgrid import SendGridAPIClient
        from sendgrid.helpers.mail import Mail
        try:
            resp = SendGridAPIClient(api_key=settings.sendgrid_api_key).send(
                Mail(from_email=settings.from_email, to_emails=email,
                     subject=subject,
                     plain_text_content=body)
            )
            if resp.status_code not in (200, 201, 202):
                raise RuntimeError("Email provider rejected invitation")
        except Exception:
            log.warning("Invitation provider did not accept the email")
            raise HTTPException(status_code=503, detail="Could not send invitation; check email provider") from None
        return
    raise HTTPException(status_code=503, detail="No invitation email provider configured")


def _audit(db, company_id: str, event: str, actor: str | None, metadata: dict) -> None:
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=company_id, event_type=event,
                          actor_id=actor, metadata=metadata)
    except Exception:
        log.warning("Invitation audit event unavailable")


def _require_finance_audit(
    db, company_id: str, event: str, actor: str, role: str,
) -> None:
    """A missing audit record must block new finance-role access."""
    try:
        from app.utils.audit import write_audit_event
        audit_id = write_audit_event(
            db, company_id=company_id, event_type=event, actor_id=actor,
            metadata={"role": role, "gate": "finance_role"},
        )
    except Exception:
        audit_id = None
    if not audit_id:
        raise HTTPException(status_code=503, detail="Finance role audit unavailable")


def _require_invitation_audit(db, company_id: str, actor_id: str, role: str, event: str) -> None:
    """Account creation and identity email dispatch require durable audit first."""
    from app.utils.audit import write_audit_event
    try:
        event_id = write_audit_event(
            db, company_id=company_id, event_type=event, actor_id=actor_id,
            action_class="commit", capability="team_management", path_used="api",
            metadata={"role": role, "gate": "team_invitation"},
        )
    except Exception:
        event_id = None
    if not event_id:
        raise HTTPException(status_code=503, detail="Invitation audit unavailable")


def _require_team_mutation_audit(
    db, *, company_id: str, actor_id: str, event: str,
    member_id: str, prior_role: str, next_role: str | None = None,
) -> None:
    """Refuse privileged writes when a durable pre-action audit is unavailable."""
    from app.utils.audit import write_audit_event

    try:
        event_id = write_audit_event(
            db, company_id=company_id, event_type=event, actor_id=actor_id,
            action_class="destructive" if next_role is None else "commit",
            capability="team_management", path_used="api",
            metadata={"member_id": member_id, "prior_role": prior_role,
                      "next_role": next_role, "gate": "team_management"},
        )
    except Exception:
        event_id = None
    if not event_id:
        raise HTTPException(status_code=503, detail="Team change audit unavailable")


@router.post("/invitations", status_code=201,
             dependencies=[Depends(require_active_subscription()),
                           Depends(require_user_seat_available())])
async def invite_manager(
    body: InviteTeamRequest,
    actor: dict = Depends(get_current_user),
    _=Depends(require_rate_limit(login_limiter)),
):
    settings = _team_settings()
    db = _db()
    _owner_record(db, actor)
    if not settings.secretaryai_invite_delivery_enabled:
        raise HTTPException(status_code=503, detail="Invitation email delivery is not enabled")
    if not _email_is_verified(db, actor):
        raise HTTPException(
            status_code=403, detail="Confirm your own email address first. Use the link we emailed you, or ask for a new one in Settings.",
        )
    if not identity_email_allowed(settings, body.email):
        raise HTTPException(status_code=403, detail="Invitation recipient is not authorized in staging")
    if (deployed_environment(settings) == "production"
            and not _COMPANY_INVITE_LIMITER.is_allowed(actor["company_id"])):
        raise HTTPException(status_code=429, detail="Too many invitations today; try again tomorrow")
    try:
        existing = db.table("users").select("id").eq("email", body.email).limit(1).execute().data
    except Exception:
        raise HTTPException(status_code=503, detail="Account lookup unavailable") from None
    if existing:
        raise HTTPException(status_code=409, detail="This email already has an account")

    _require_role_gate_audit(db, actor["company_id"], "invite", actor["sub"], body.role)
    _require_invitation_audit(db, actor["company_id"], actor["sub"], body.role,
                              "team_invitation_requested")

    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    key = f"{_REDIS_PREFIX}{token_hash}"
    data = {
        "company_id": actor["company_id"], "email": body.email,
        "full_name": body.full_name, "role": body.role, "invited_by": actor["sub"],
    }
    try:
        if not _redis().setex(key, _TTL_SECONDS, json.dumps(data)):
            raise RuntimeError("Redis refused token write")
    except Exception:
        raise HTTPException(status_code=503, detail="Invitation token store unavailable") from None

    try:
        args = (body.email, body.full_name, _invitation_url(token), settings)
        # Keep previously issued Manager invites and existing provider integration
        # compatible while explicitly naming new departmental roles in the mail.
        if body.role == "manager":
            await run_in_threadpool(_send_invite_email, *args)
        else:
            await run_in_threadpool(_send_invite_email, *args, body.role)
    except Exception:
        try:
            _redis().delete(key)
        except Exception:
            log.warning("Could not revoke failed invitation token")
        raise

    event = ("manager_invited" if body.role == "manager"
             else "staff_role_invited" if body.role in _STAFF_ROLES else "finance_role_invited")
    _audit(db, actor["company_id"], event, actor["sub"], {"role": body.role})
    return {"status": "sent", "role": body.role, "expires_in_hours": 48}


@router.post("/invitations/accept", status_code=201)
async def accept_invitation(body: AcceptInviteRequest, _=Depends(require_rate_limit(login_limiter))):
    _team_settings()
    try:
        password_hash = await run_in_threadpool(hash_password, body.password)
    except Exception:
        raise HTTPException(status_code=503, detail="Password processing unavailable") from None
    key = f"{_REDIS_PREFIX}{hashlib.sha256(body.token.encode('utf-8')).hexdigest()}"
    try:
        raw = _redis().getdel(key)
    except Exception:
        raise HTTPException(status_code=503, detail="Invitation token store unavailable") from None
    if not raw:
        raise HTTPException(status_code=400, detail="Invitation invalid, expired, or already used")

    try:
        invitation = json.loads(raw)
        if (invitation.get("role") not in _ROLE_LABELS or not _EMAIL.fullmatch(invitation["email"])
                or not invitation.get("company_id") or not invitation.get("invited_by")):
            raise ValueError("Malformed invitation")
    except (KeyError, ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid invitation") from None

    db = _db()
    # An owner who has since lost their permissions cannot onboard an approver.
    _owner_record(db, {"sub": invitation["invited_by"],
                       "company_id": invitation["company_id"], "role": "owner"})
    _require_invitation_audit(db, invitation["company_id"], invitation["invited_by"],
                              invitation["role"], "team_invitation_activation_requested")
    _require_role_gate_audit(db, invitation["company_id"], "activation",
                             invitation["invited_by"], invitation["role"])
    try:
        created = (
            db.table("users").insert({
                "company_id": invitation["company_id"],
                "email": invitation["email"],
                "full_name": invitation["full_name"],
                "role": invitation["role"], "is_active": True,
                "hashed_password": password_hash,
                # The invitation link reached this mailbox.
                "email_verified_at": datetime.now(timezone.utc).isoformat(),
            }).execute().data
        )
    except Exception:
        log.warning("Team invitation acceptance failed to create account")
        raise HTTPException(status_code=409, detail="Could not activate invitation; ask owner to resend") from None
    if not created:
        raise HTTPException(status_code=503, detail="Account activation unavailable")
    event = ("manager_invitation_accepted" if invitation["role"] == "manager"
             else "staff_role_invitation_accepted" if invitation["role"] in _STAFF_ROLES
             else "finance_role_invitation_accepted")
    _audit(db, invitation["company_id"], event, created[0]["id"],
           {"role": invitation["role"], "invited_by": invitation["invited_by"]})
    return {"status": "accepted", "role": invitation["role"], "message": "You can now sign in"}


@router.get("/members", dependencies=[Depends(require_active_subscription())])
async def list_team_members(actor: dict = Depends(get_current_user)):
    _team_settings()
    db = _db()
    _owner_record(db, actor)
    try:
        rows = (
            db.table("users").select("id,full_name,email,role,is_active")
            .eq("company_id", actor["company_id"]).order("created_at").limit(100).execute().data
        )
    except Exception:
        raise HTTPException(status_code=503, detail="Team members unavailable") from None
    return {"members": rows or []}


@router.patch("/members/{member_id}/role", dependencies=[Depends(require_active_subscription())])
async def change_team_member_role(
    member_id: UUID, body: ChangeTeamRoleRequest,
    actor: dict = Depends(get_current_user),
):
    _team_settings()
    db = _db()
    _owner_record(db, actor)
    member = _member_record(db, actor["company_id"], member_id)
    if member["id"] == actor["sub"] or member["role"] == "owner":
        raise HTTPException(status_code=403, detail="Company owners cannot be reassigned")
    if member["is_active"] is not True:
        raise HTTPException(status_code=409, detail="Team member is not active")
    if member["role"] == body.role:
        raise HTTPException(status_code=409, detail="Team member already has this role")

    _require_team_mutation_audit(
        db, company_id=actor["company_id"], actor_id=actor["sub"],
        event="team_role_change_requested", member_id=str(member_id),
        prior_role=member["role"], next_role=body.role,
    )
    try:
        updated = (
            db.table("users").update({"role": body.role})
            .eq("id", str(member_id)).eq("company_id", actor["company_id"])
            .eq("role", member["role"]).eq("is_active", True)
            .execute().data
        )
    except Exception:
        raise HTTPException(status_code=503, detail="Team role update unavailable") from None
    if len(updated or []) != 1:
        raise HTTPException(status_code=409, detail="Team member changed; refresh and retry")
    _audit(db, actor["company_id"], "team_role_changed", actor["sub"],
           {"member_id": str(member_id), "prior_role": member["role"], "role": body.role})
    return {"status": "updated", "member_id": str(member_id), "role": body.role}


@router.delete("/members/{member_id}", dependencies=[Depends(require_active_subscription())])
async def deactivate_team_member(
    member_id: UUID, actor: dict = Depends(get_current_user),
):
    _team_settings()
    db = _db()
    _owner_record(db, actor)
    member = _member_record(db, actor["company_id"], member_id)
    if member["id"] == actor["sub"] or member["role"] == "owner":
        raise HTTPException(status_code=403, detail="Company owners cannot be removed")
    if member["is_active"] is not True:
        raise HTTPException(status_code=409, detail="Team member already inactive")

    _require_team_mutation_audit(
        db, company_id=actor["company_id"], actor_id=actor["sub"],
        event="team_member_deactivation_requested", member_id=str(member_id),
        prior_role=member["role"],
    )
    try:
        updated = (
            db.table("users").update({"is_active": False})
            .eq("id", str(member_id)).eq("company_id", actor["company_id"])
            .eq("role", member["role"]).eq("is_active", True)
            .execute().data
        )
    except Exception:
        raise HTTPException(status_code=503, detail="Team member removal unavailable") from None
    if len(updated or []) != 1:
        raise HTTPException(status_code=409, detail="Team member changed; refresh and retry")
    _audit(db, actor["company_id"], "team_member_deactivated", actor["sub"],
           {"member_id": str(member_id), "prior_role": member["role"]})
    return {"status": "deactivated", "member_id": str(member_id)}


@router.post("/members/{member_id}/reactivate",
             dependencies=[Depends(require_active_subscription()), Depends(require_user_seat_available())])
async def reactivate_team_member(member_id: UUID, actor: dict = Depends(get_current_user)):
    """Turn a team member back on with the role they had. Their password still works."""
    _team_settings()
    db = _db()
    _owner_record(db, actor)
    member = _member_record(db, actor["company_id"], member_id)
    if member["is_active"] is True:
        raise HTTPException(status_code=409, detail="Team member is already active")
    _require_team_mutation_audit(
        db, company_id=actor["company_id"], actor_id=actor["sub"],
        event="team_member_reactivation_requested", member_id=str(member_id), prior_role=member["role"],
    )
    try:
        updated = (db.table("users").update({"is_active": True}).eq("id", str(member_id))
                   .eq("company_id", actor["company_id"]).eq("role", member["role"]).eq("is_active", False)
                   .execute().data)
    except Exception:
        raise HTTPException(status_code=503, detail="Team member could not be turned back on") from None
    if len(updated or []) != 1:
        raise HTTPException(status_code=409, detail="Team member changed; refresh and retry")
    _audit(db, actor["company_id"], "team_member_reactivated", actor["sub"],
           {"member_id": str(member_id), "role": member["role"]})
    return {"status": "active", "member_id": str(member_id)}
