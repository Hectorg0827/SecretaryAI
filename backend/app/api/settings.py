import logging
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from app.api.deps import get_db
from app.auth.rbac import ROLE_PERMISSIONS, get_current_user, require_permission
from app.config import get_settings
from app.utils.encryption import encrypt

log = logging.getLogger(__name__)
router = APIRouter()
_ALERT_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _sanitize_for_log(value: object) -> str:
    """Neutralize control characters to prevent log injection/forgery."""
    text = str(value)
    return "".join(ch for ch in text if ch == "\t" or ord(ch) >= 32)

# Settings columns stored in the `companies` table
_ALLOWED_COLUMNS = {
    "timezone",
    "preferred_language",
    "morning_briefing_enabled",
    "alert_email",
}


class CompanySettings(BaseModel):
    timezone: str | None = None
    preferred_language: str | None = None
    morning_briefing_enabled: bool | None = None
    alert_email: str | None = None

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        # The morning briefing goes out at 6 AM in this zone.
        from app.scheduler.alert_routing import valid_timezone
        if value is not None and not valid_timezone(value):
            raise ValueError("Unknown time zone")
        return value

    @field_validator("alert_email")
    @classmethod
    def validate_alert_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if cleaned and not _ALERT_EMAIL_RE.match(cleaned):
            raise ValueError("Invalid alert email address")
        return cleaned


@router.get("/")
async def get_settings_endpoint(
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    company_id = user["company_id"]
    try:
        result = (
            db.table("companies")
            .select(", ".join(_ALLOWED_COLUMNS))
            .eq("id", company_id)
            .execute()
        )
        settings_data = result.data[0] if result.data else {}
    except Exception as exc:
        log.error("Settings fetch failed (%s)", type(exc).__name__)
        settings_data = {}
    return {"settings": settings_data, "company_id": company_id}


@router.patch("/")
async def update_settings(
    body: CompanySettings,
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    company_id = user["company_id"]
    updates = {k: v for k, v in body.model_dump(exclude_none=True).items() if k in _ALLOWED_COLUMNS}
    if not updates:
        raise HTTPException(status_code=400, detail="No valid fields to update")
    try:
        db.table("companies").update(updates).eq("id", company_id).execute()
    except Exception as exc:
        log.error("Settings update failed for company %s (%s)", _sanitize_for_log(company_id), type(exc).__name__)
        raise HTTPException(status_code=500, detail="Failed to save settings")
    return {"status": "updated", "settings": updates}


# ─── Per-person language ──────────────────────────────────────────────────────

class LanguagePreference(BaseModel):
    preferred_language: str

    @field_validator("preferred_language")
    @classmethod
    def validate_language(cls, value: str) -> str:
        from app.i18n import normalize_language
        normalized = normalize_language(value, default=None)
        if normalized is None:
            raise ValueError("Language must be English or Spanish")
        return normalized


@router.get("/me/language")
async def get_my_language(
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """The signed-in person's language (own choice, else company's, else English)."""
    from app.i18n import resolve_user_language
    return {"preferred_language": resolve_user_language(db, user)}


@router.patch("/me/language")
async def update_my_language(
    body: LanguagePreference,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """Save the signed-in person's own language. Any role may change their own."""
    user_id = user.get("sub")
    company_id = user.get("company_id")
    if not user_id or not company_id:
        raise HTTPException(status_code=401, detail="Not signed in")
    try:
        (
            db.table("users")
            .update({"preferred_language": body.preferred_language})
            .eq("id", user_id)
            .eq("company_id", company_id)
            .execute()
        )
    except Exception as exc:
        # Exception class only: no caller-derived value is written to the log.
        log.error("Language preference update failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not save language right now")
    return {"status": "updated", "preferred_language": body.preferred_language}


@router.get("/modules")
async def get_enabled_modules(user: dict = Depends(get_current_user)):
    """Which optional modules this server has switched on (v1 launch scope).

    The web app uses this only to hide menu entries and routes for modules that
    are off. It is not an authorization decision: the module routers refuse
    requests themselves (app.middleware.module_guard) whatever this returns.
    """
    cfg = get_settings()
    return {
        "logistics": bool(cfg.logistics_enabled),
        "compliance": bool(cfg.compliance_enabled),
        "computer_use": bool(cfg.computer_use_enabled),
    }


@router.get("/ai-meter")
async def get_ai_meter(user: dict = Depends(get_current_user), db=Depends(get_db)):
    """How much of this month's AI allowance the team and this person have used.

    Every signed-in person may see it, so it carries shares only: no dollar
    amounts and nobody else's use.
    """
    from app.ai.usage import spend_from_row

    company_id = user["company_id"]
    today = datetime.now(timezone.utc).date()
    try:
        spend = spend_from_row(db.rpc("get_ai_spend", {"p_company_id": company_id}).execute().data)
        rows = (db.table("ai_usage_user_monthly").select("cost_micro_usd")
                .eq("company_id", company_id).eq("month", today.replace(day=1).isoformat())
                .eq("user_id", user.get("sub")).execute().data or [])
    except Exception as exc:
        log.warning("ai-meter query failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="AI use is not available yet") from None
    return {
        "percent_used": spend.percent_used,
        "your_percent": spend.percent_of_limit(sum(int(r["cost_micro_usd"]) for r in rows)),
        "limit_reached": spend.reached,
        "resets_on": (today.replace(day=28) + timedelta(days=4)).replace(day=1).isoformat(),
    }


# ─── Integrations ─────────────────────────────────────────────────────────────

@router.get("/integrations")
async def get_integrations(
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """
    Return real connection status for all integrations.
    Never exposes tokens or API keys — only boolean connected status and metadata.
    """
    company_id = user["company_id"]
    try:
        result = (
            db.table("companies")
            .select(
                "qb_type, qb_connection_status, qbo_realm_id, qbo_connected_at, "
                "conductor_end_user_id, "
                "google_access_token, google_connected_at, ms_access_token, ms_refresh_token"
            )
            .eq("id", company_id)
            .execute()
        )
        row = result.data[0] if result.data else {}
    except Exception as exc:
        log.error("Integrations fetch failed for company %s (%s)", _sanitize_for_log(company_id), type(exc).__name__)
        row = {}

    from app.api.setup import desktop_connected, online_connected

    qbo_connected = online_connected(row)
    # Revoked-token path deliberately retains realm_id but clears credentials;
    # an ordinary explicit disconnect clears realm_id as well.
    qbo_needs_reconnect = (
        row.get("qb_type") == "online"
        and row.get("qb_connection_status") == "disconnected"
        and bool(row.get("qbo_realm_id"))
    )
    qbd_connected = desktop_connected(row)
    google_connected = bool(row.get("google_access_token"))
    outlook_connected = bool(row.get("ms_access_token") and row.get("ms_refresh_token"))

    return {
        "quickbooks_online": {
            "connected": qbo_connected,
            "needs_reconnect": qbo_needs_reconnect,
            "connected_at": row.get("qbo_connected_at"),
            "realm_id": row.get("qbo_realm_id") if qbo_connected else None,
        },
        "quickbooks_desktop": {
            "connected": qbd_connected,
            # The end-user ID identifies this company's books at the QuickBooks
            # bridge. Only the owner (who manages integrations) may see it.
            "end_user_id": (
                row.get("conductor_end_user_id")
                if qbd_connected
                and "manage_users" in ROLE_PERMISSIONS.get(user.get("role") or "", set())
                else None
            ),
        },
        "gmail": {
            "connected": google_connected,
            "connected_at": row.get("google_connected_at"),
        },
        "outlook": {"connected": outlook_connected},
        # Google Sheets reuses the same Google OAuth token as Gmail
        "google_sheets": {
            "connected": google_connected,
            "connected_at": row.get("google_connected_at"),
        },
    }


class QBDConfig(BaseModel):
    end_user_id: str


@router.post("/integrations/qbd")
async def save_qbd(
    body: QBDConfig,
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    """
    Attach a QB Desktop (Conductor) end-user ID to this company.

    The ID is NOT trusted as typed: all tenants share one operator Conductor
    key (an env var users never see), so accepting an arbitrary ID would let
    one company read another company's QuickBooks. The ID is accepted only when
    Conductor confirms it was created for THIS company (sourceId == company_id)
    and no other company already uses it.
    """
    from app.api.setup import conductor_end_user_belongs_to, quickbooks_desktop_answers

    end_user_id = body.end_user_id.strip()
    if not end_user_id:
        raise HTTPException(status_code=400, detail="end_user_id is required")

    company_id = user["company_id"]

    if not await conductor_end_user_belongs_to(end_user_id, company_id):
        log.warning("Rejected a QB Desktop end-user ID that does not belong to the caller's company")
        raise HTTPException(
            status_code=403,
            detail="That QuickBooks Desktop connection does not belong to your company. "
                   "Use the desktop app's setup wizard to connect QuickBooks.",
        )

    try:
        clash = (
            db.table("companies").select("id")
            .eq("conductor_end_user_id", end_user_id).neq("id", company_id).execute()
        )
    except Exception as exc:
        log.error(
            "QB Desktop ownership lookup failed for company %s (%s)",
            _sanitize_for_log(company_id),
            _sanitize_for_log(type(exc).__name__),
        )
        raise HTTPException(status_code=503, detail="Could not verify the QuickBooks Desktop connection")
    if clash.data:
        raise HTTPException(status_code=403, detail="That QuickBooks Desktop connection is already in use.")
    if not await quickbooks_desktop_answers(end_user_id):
        raise HTTPException(
            status_code=409,
            detail="QuickBooks did not answer. Open QuickBooks and the Web Connector, then try again.",
        )

    try:
        db.table("companies").update({
            "conductor_end_user_id": end_user_id,
            "qb_type": "desktop",
            "qb_connection_status": "connected",
        }).eq("id", company_id).execute()
    except Exception as exc:
        log.error(
            "QB Desktop save failed for company %s: %s",
            _sanitize_for_log(company_id),
            _sanitize_for_log(exc),
        )
        raise HTTPException(status_code=500, detail="Failed to save QB Desktop configuration")

    return {"status": "connected", "end_user_id": end_user_id}


@router.delete("/integrations/qbd")
async def disconnect_qbd(
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    """Clear QB Desktop configuration. QuickBooks Online is never touched."""
    company_id = user["company_id"]
    try:
        # Only a company running on Desktop loses its connection. The type is
        # checked by the database, so an Online company cannot be caught here.
        db.table("companies").update({
            "qb_type": None, "qb_connection_status": "disconnected",
        }).eq("id", company_id).eq("qb_type", "desktop").execute()
        db.table("companies").update({"conductor_end_user_id": None}).eq("id", company_id).execute()
    except Exception as exc:
        log.error(
            "QB Desktop disconnect failed for company %s (%s)",
            _sanitize_for_log(company_id),
            _sanitize_for_log(type(exc).__name__),
        )
        raise HTTPException(status_code=500, detail="Failed to disconnect QB Desktop")

    return {"status": "disconnected"}


# ─── Guided Onboarding Readiness & Desktop Downloads ──────────────────────────

DESKTOP_RELEASE_DOWNLOADS = {
    "version": "1.0.6",
    "release_page": "https://github.com/Hectorg0827/SecretaryAI/releases/tag/v1.0.6",
    "windows_exe": "https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_x64-setup.exe",
    "windows_msi": "https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_x64_en-US.msi",
    "mac_apple_silicon_dmg": "https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_aarch64.dmg",
    "mac_intel_dmg": "https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_x64.dmg",
}


@router.get("/onboarding")
async def get_onboarding_status(
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    """
    Plain-English first-time setup checklist for non-technical company owners.
    Aggregates accounting connection, daily briefing email, compliance setup,
    and team readiness without exposing secrets or raw credentials.
    """
    cfg = get_settings()
    company_id = user["company_id"]
    user_id = str(user.get("sub") or "")

    row: dict = {}
    try:
        res = (
            db.table("companies")
            .select(
                "qb_type, qb_connection_status, qbo_realm_id, conductor_end_user_id, "
                "google_access_token, ms_access_token, ms_refresh_token, "
                "alert_email, morning_briefing_enabled, preferred_language"
            )
            .eq("id", company_id)
            .limit(1)
            .execute()
        )
        row = (res.data or [{}])[0] or {}
    except Exception as exc:
        log.warning("Onboarding company lookup unavailable (%s)", type(exc).__name__)

    owner_email = ""
    team_count = 1
    try:
        members_res = (
            db.table("users")
            .select("id, email, is_active")
            .eq("company_id", company_id)
            .limit(100)
            .execute()
        )
        members = [m for m in (members_res.data or []) if isinstance(m, dict)]
        active_members = [m for m in members if m.get("is_active") is not False]
        if active_members:
            team_count = len(active_members)
        me_row = next((m for m in members if str(m.get("id")) == user_id), None)
        if me_row and isinstance(me_row.get("email"), str):
            owner_email = me_row["email"].strip()
    except Exception as exc:
        log.warning("Onboarding team lookup unavailable (%s)", type(exc).__name__)

    from app.api.setup import desktop_connected, online_connected

    qbo_connected = online_connected(row)
    qbd_connected = desktop_connected(row)
    accounting_done = qbo_connected or qbd_connected

    alert_email = str(row.get("alert_email") or "").strip()
    briefing_on = bool(row.get("morning_briefing_enabled", True)) and bool(alert_email)
    mailbox_connected = bool(row.get("google_access_token")) or bool(
        row.get("ms_access_token") and row.get("ms_refresh_token")
    )
    briefing_done = briefing_on

    steps: list[dict] = [
        {
            "id": "accounting",
            "title": "Connect your QuickBooks accounting",
            "description": (
                "Link QuickBooks Online in one click, or connect QuickBooks Desktop "
                "with our step-by-step guided helper."
            ),
            "completed": accounting_done,
            "detail": (
                "QuickBooks Online connected"
                if qbo_connected
                else "QuickBooks Desktop connected"
                if qbd_connected
                else "Not connected yet"
            ),
        },
        {
            "id": "briefing",
            "title": "Turn on your daily morning briefing",
            "description": (
                "Receive Lola's plain-English daily email summary of sales, cash owed, "
                "and low-stock items before your day starts."
            ),
            "completed": briefing_done,
            "detail": (
                f"Sending daily to {alert_email}"
                + (" (mailbox also linked)" if mailbox_connected else "")
                if briefing_done
                else "One click to send daily summaries to your email"
            ),
        },
    ]

    if cfg.compliance_enabled:
        compliance_records = 0
        for tbl in ("compliance_federal_permits", "compliance_licenses", "compliance_products"):
            try:
                c_res = (
                    db.table(tbl)
                    .select("id", count="exact")
                    .eq("company_id", company_id)
                    .limit(1)
                    .execute()
                )
                cnt = getattr(c_res, "count", None)
                compliance_records += cnt if isinstance(cnt, int) else len(c_res.data or [])
            except Exception:
                pass
        steps.append(
            {
                "id": "compliance",
                "title": "Add your permits & state licenses",
                "description": (
                    "Upload a simple spreadsheet or add your TTB permits and state liquor "
                    "licenses so Lola warns you 90, 60, and 30 days before renewals."
                ),
                "completed": compliance_records > 0,
                "detail": (
                    f"{compliance_records} compliance record(s) saved"
                    if compliance_records > 0
                    else "No permits or licenses added yet"
                ),
            }
        )

    steps.append(
        {
            "id": "team",
            "title": "Invite your team (or work solo)",
            "description": (
                "Give managers, sales reps, or back-office staff their own sign-in — "
                "sales reps automatically see stock only, never your supplier costs or bank figures."
            ),
            "completed": team_count > 1,
            "detail": (
                f"{team_count} active team members"
                if team_count > 1
                else "Just you right now — invite staff or mark 'I work solo'"
            ),
        }
    )

    completed_count = sum(1 for s in steps if s["completed"])
    return {
        "completed_steps": completed_count,
        "total_steps": len(steps),
        "is_complete": completed_count == len(steps),
        "owner_email": owner_email,
        "alert_email": alert_email,
        "preferred_language": str(row.get("preferred_language") or "English"),
        "steps": steps,
        "desktop_downloads": DESKTOP_RELEASE_DOWNLOADS,
    }


# ── Industry package (per company) ───────────────────────────────────────────

class IndustryModuleChoice(BaseModel):
    industry_module: str


@router.get("/industry-module")
async def get_industry_module(
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    """Which industry package Lola uses for this company, and the choices."""
    from app.industry_modules.loader import DEFAULT_MODULE, is_registered, list_available_modules
    company_id = user.get("company_id")
    if not company_id:
        raise HTTPException(status_code=400, detail="User has no associated company")
    rows = db.table("companies").select("industry_module").eq("id", company_id).limit(1).execute().data
    stored = rows[0].get("industry_module") if rows else None
    active = stored if is_registered(stored) else DEFAULT_MODULE
    return {
        "industry_module": active,
        "stored_value_valid": stored is None or is_registered(stored),
        # Copy only the public fields; a module that failed to load is left out
        # entirely so no exception text can reach the client.
        "available": [
            {k: str(m[k]) for k in ("slug", "name", "description", "business_model")}
            for m in list_available_modules()
            if "error" not in m and all(k in m for k in ("slug", "name", "description", "business_model"))
        ],
    }


@router.put("/industry-module")
async def set_industry_module(
    body: IndustryModuleChoice,
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    """Owner-only: switch the company's industry package. Only registered slugs."""
    from app.industry_modules.loader import is_registered
    if user.get("role") != "owner":
        raise HTTPException(status_code=403, detail="Only the account owner can change the industry package")
    company_id = user.get("company_id")
    if not company_id:
        raise HTTPException(status_code=400, detail="User has no associated company")
    if not is_registered(body.industry_module):
        raise HTTPException(status_code=422, detail="That industry package is not available")
    try:
        rows = db.table("companies").select("industry_module").eq("id", company_id).limit(1).execute().data
        previous = rows[0].get("industry_module") if isinstance(rows, list) and rows else None
        db.table("companies").update({"industry_module": body.industry_module}).eq("id", company_id).execute()
    except Exception as exc:
        # Exception class only: no caller-derived value is written to the log.
        log.error("Industry package update failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not save the industry package right now")
    log.info("Industry module changed by an account owner")
    # Durable record of who switched Lola's industry package (non-fatal).
    from app.utils.audit import write_audit_event
    write_audit_event(
        db, company_id=company_id, event_type="industry_module_changed",
        actor_id=user.get("sub"), action_class="commit", capability="settings", path_used="api",
        before_snapshot={"industry_module": previous if is_registered(previous) else None},
        after_snapshot={"industry_module": body.industry_module},
    )
    return {"industry_module": body.industry_module}
