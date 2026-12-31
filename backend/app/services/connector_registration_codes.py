"""
One-time registration codes for the QuickBooks Desktop helper.

Why: the helper (connector/) must register once to get its connector token.
Before this, first registration needed the company's long-lived install
secret plus a user session token handed to the helper by hand, and the
desktop app's setup flow provided neither.

How:
  1. The desktop app's Rust side (never the webview) calls
     POST /api/connectors/registration-code with the signed-in owner's or
     manager's session. issue_code() returns a random code and stores only its
     SHA-256 digest, bound to the company and the person, valid for
     CODE_TTL_SECONDS, usable once. Earlier unused codes of that person are
     revoked, and a company may issue at most MAX_CODES_PER_WINDOW codes per
     RATE_WINDOW_SECONDS.
  2. The desktop app starts the helper with the code in its environment.
  3. The helper calls POST /api/connectors/register-with-code. redeem_code()
     claims the code with a conditional update (unexpired, not redeemed, not
     revoked), so a replay or a race cannot use it twice.

Every issue, redemption and refusal writes an audit event. The code itself is
never logged or audited.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

log = logging.getLogger(__name__)

TABLE = "connector_registration_codes"
CODE_PREFIX = "lbrc_"
CODE_TTL_SECONDS = 10 * 60
RATE_WINDOW_SECONDS = 15 * 60
MAX_CODES_PER_WINDOW = 5
ISSUER_ROLES = ("owner", "manager")
# lbrc_ + token_urlsafe(32) is 5 + 43 characters.
_CODE_SHAPE = re.compile(r"^lbrc_[A-Za-z0-9_-]{43}$")


class CodeError(Exception):
    """Refusal with an HTTP status and a message safe to show the caller."""

    def __init__(self, status: int, message: str, reason: str):
        super().__init__(message)
        self.status = status
        self.message = message
        self.reason = reason  # for the audit trail only


# One message for every redemption refusal, so a caller cannot tell an unknown
# code from an expired, used or other-company one.
INVALID_CODE = "This registration code is not valid. Start QuickBooks setup again in the Lion BI app."


@dataclass(frozen=True)
class IssuedCode:
    code: str
    code_id: str
    expires_at: datetime


@dataclass(frozen=True)
class RedeemedCode:
    code_id: str
    company_id: str
    issued_by: str


def digest(code: str) -> str:
    return "sha256:" + hashlib.sha256(code.encode()).hexdigest()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _audit(db, company_id: str, event: str, actor: Optional[str], metadata: dict) -> None:
    from app.utils.audit import write_audit_event
    write_audit_event(
        db, company_id=company_id, event_type=event, actor_id=actor,
        action_class="commit", capability="connectors", path_used="api",
        metadata=metadata,
    )


def issue_code(
    db, *, company_id: str, user_id: str, role: str,
    now: Optional[datetime] = None, token_factory: Callable[[], str] | None = None,
) -> IssuedCode:
    """Create a one-time code for this company and person. Raises CodeError."""
    now = now or datetime.now(timezone.utc)
    if role not in ISSUER_ROLES:
        raise CodeError(403, "Only an owner or manager can connect QuickBooks Desktop.", "role")

    since = _iso(now - timedelta(seconds=RATE_WINDOW_SECONDS))
    try:
        recent = (
            db.table(TABLE).select("id").eq("company_id", company_id)
            .gte("created_at", since).execute()
        )
    except Exception as exc:
        log.error("Registration code rate check failed (%s)", type(exc).__name__)
        raise CodeError(503, "Service temporarily unavailable", "db") from exc
    if len(recent.data or []) >= MAX_CODES_PER_WINDOW:
        _audit(db, company_id, "connector_registration_code_rate_limited", user_id, {})
        raise CodeError(
            429, "Too many QuickBooks setup attempts. Wait 15 minutes and try again.", "rate_limited",
        )

    try:
        # One live code per person: a new request replaces the old one.
        (
            db.table(TABLE).update({"revoked_at": _iso(now)})
            .eq("company_id", company_id).eq("issued_by", user_id)
            .is_("redeemed_at", "null").is_("revoked_at", "null").execute()
        )
        code = CODE_PREFIX + (token_factory or (lambda: secrets.token_urlsafe(32)))()
        expires_at = now + timedelta(seconds=CODE_TTL_SECONDS)
        inserted = db.table(TABLE).insert({
            "company_id": company_id,
            "issued_by": user_id,
            "connector_type": "qb_desktop",
            "code_digest": digest(code),
            "created_at": _iso(now),
            "expires_at": _iso(expires_at),
        }).execute()
        code_id = str((inserted.data or [{}])[0].get("id") or "")
    except Exception as exc:
        log.error("Registration code issue failed (%s)", type(exc).__name__)
        raise CodeError(503, "Service temporarily unavailable", "db") from exc
    if not code_id:
        raise CodeError(503, "Service temporarily unavailable", "db")

    _audit(db, company_id, "connector_registration_code_issued", user_id,
           {"code_id": code_id, "expires_at": _iso(expires_at)})
    return IssuedCode(code=code, code_id=code_id, expires_at=expires_at)


def redeem_code(
    db, *, code: str, company_id: str, now: Optional[datetime] = None,
) -> RedeemedCode:
    """Claim a code for `company_id`, once. Raises CodeError(403) on any mismatch."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(code, str) or not _CODE_SHAPE.fullmatch(code):
        raise CodeError(403, INVALID_CODE, "malformed")
    try:
        found = (
            db.table(TABLE)
            .select("id,company_id,issued_by,expires_at,redeemed_at,revoked_at")
            .eq("code_digest", digest(code)).limit(1).execute()
        )
    except Exception as exc:
        log.error("Registration code lookup failed (%s)", type(exc).__name__)
        raise CodeError(503, "Service temporarily unavailable", "db") from exc
    rows = found.data or []
    if not rows:
        raise CodeError(403, INVALID_CODE, "unknown")
    row = rows[0]
    code_company = str(row.get("company_id") or "")
    code_id = str(row.get("id") or "")

    def refuse(reason: str) -> CodeError:
        # Audit under the company that owns the code, never the claimed one.
        _audit(db, code_company, "connector_registration_code_refused", None,
               {"code_id": code_id, "reason": reason})
        return CodeError(403, INVALID_CODE, reason)

    if not secrets.compare_digest(code_company, str(company_id)):
        raise refuse("wrong_company")
    if row.get("revoked_at"):
        raise refuse("revoked")
    if row.get("redeemed_at"):
        raise refuse("replayed")
    expires_at = _parse(row.get("expires_at"))
    if expires_at is None or expires_at <= now:
        raise refuse("expired")

    try:
        claimed = (
            db.table(TABLE).update({"redeemed_at": _iso(now)})
            .eq("id", code_id).eq("company_id", code_company)
            .is_("redeemed_at", "null").is_("revoked_at", "null")
            .gt("expires_at", _iso(now)).execute()
        )
    except Exception as exc:
        log.error("Registration code claim failed (%s)", type(exc).__name__)
        raise CodeError(503, "Service temporarily unavailable", "db") from exc
    if not (claimed.data or []):
        raise refuse("replayed")
    return RedeemedCode(code_id=code_id, company_id=code_company, issued_by=str(row.get("issued_by") or ""))


def issuer_still_allowed(db, *, company_id: str, user_id: str) -> bool:
    """The person who asked for the code must still be an active owner or manager."""
    try:
        rows = (
            db.table("users").select("id,company_id,role,is_active")
            .eq("id", user_id).eq("company_id", company_id).limit(2).execute()
        ).data or []
    except Exception as exc:
        log.error("Registration code issuer check failed (%s)", type(exc).__name__)
        raise CodeError(503, "Service temporarily unavailable", "db") from exc
    return (
        len(rows) == 1 and rows[0].get("is_active") is True
        and rows[0].get("role") in ISSUER_ROLES
    )


def link_registration(db, *, code_id: str, registration_id: str) -> None:
    """Best-effort: record which connector registration a code produced."""
    try:
        db.table(TABLE).update({"registration_id": registration_id}).eq("id", code_id).execute()
    except Exception as exc:
        log.warning("Registration code link failed (%s)", type(exc).__name__)
