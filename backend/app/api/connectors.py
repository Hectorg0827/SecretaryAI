"""
Connector API — cloud side of the cloud ↔ local connector protocol.

Endpoints
---------
POST /api/connectors/register       — Connector registers itself on startup
POST /api/connectors/registration-code — Desktop app (Rust side) gets a one-time code for the helper
POST /api/connectors/register-with-code — Helper registers itself with that one-time code
POST /api/connectors/heartbeat      — Connector sends periodic heartbeat
POST /api/connectors/task-result    — Connector submits completed task result
POST /api/connectors/sync-status    — Connector reports sync progress
POST /api/connectors/error          — Connector reports a non-task error
GET  /api/connectors/tasks          — Connector polls for pending tasks
GET  /api/connectors/status         — Web UI reads connector health (user-facing)
GET  /api/connectors/status/{id}    — Single connector detail

Authentication
--------------
- /register: requires a valid user JWT + install_secret (pre-shared per company,
  single use: the registration that uses it clears it)
- /registration-code: requires an owner or manager user JWT
- /register-with-code: no user JWT; the one-time registration code is the
  credential (short-lived, single use, company-bound, hashed at rest; see
  app/services/connector_registration_codes.py)
- All other endpoints: require a connector_token (JWT issued at registration)
  with scope="connector"
"""
from __future__ import annotations

import logging
import secrets
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db, get_current_user
from app.auth.rbac import require_permission
from app.middleware.module_guard import require_module_enabled
from app.middleware.subscription_guard import require_active_subscription
from app.auth.jwt import create_access_token
from app.config import get_settings
from app.domain.connector_protocol import (
    HEARTBEAT_INTERVAL_SECONDS,
    STALE_THRESHOLD_SECONDS,
    ConnectorErrorReport,
    ConnectorErrorResponse,
    ConnectorType,
    FetchTaskResponse,
    HeartbeatRequest,
    HeartbeatResponse,
    RegisterRequest,
    RegisterResponse,
    SubmitResultResponse,
    SyncStatusReport,
    SyncStatusResponse,
    TaskResult,
    TaskStatus,
)
from app.domain.contracts import ConnectorStatus
from app.utils.log_safety import sanitize_log_value

log = logging.getLogger(__name__)
router = APIRouter()
settings = get_settings()


# ─── Connector token auth ─────────────────────────────────────────────────────

def _get_connector_token(
    authorization: str | None = None,
) -> dict:
    """
    Dependency that validates a connector_token JWT (scope='connector').
    Used for all connector endpoints except /register.
    """
    from fastapi import Header
    from app.auth.jwt import decode_access_token
    # Import here to avoid circular; fastapi injects via the explicit param below
    raise NotImplementedError("use _connector_token_dep directly")


from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer = HTTPBearer(auto_error=False)

# The local connector holds the operator's Conductor key, so it is OFF unless
# the operator sets LOCAL_CONNECTOR_ENABLED=true. When off, nothing can set up
# or feed a connector: install secrets, registration, task dispatch and
# connector tokens are all refused with 403. The status pages stay readable.
_local_connector_enabled = require_module_enabled(
    "local_connector_enabled", "The local QuickBooks Desktop connector"
)


# NOTE on the paywall: the endpoints below that a *person* calls
# (/register, /status, /status/{id}, /generate-install-secret,
# /dispatch-task) each carry require_active_subscription individually.
# The ones a *connector* calls (/heartbeat, /tasks, /task-result,
# /sync-status, /error) authenticate with a connector token through the
# helper below and are intentionally NOT gated: they hold no user JWT, so a
# subscription check would reject the agent with a 401 it cannot act on.
# Gating /dispatch-task is what stops new work being queued for an unpaid
# account. (Scheduled Celery tasks enqueue connector work without passing
# through this router; that path is not subscription-checked yet.)
def get_connector_identity(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db=Depends(get_db),
) -> dict:
    """
    Validates the connector JWT and returns the connector registration row.
    Raises 401 if invalid or registration not found, and 403 for every
    connector while the local connector is switched off.
    """
    _local_connector_enabled()
    if not creds:
        raise HTTPException(status_code=401, detail="Missing connector token")

    from app.auth.jwt import decode_access_token
    payload = decode_access_token(creds.credentials)
    if not payload or payload.get("scope") != "connector":
        raise HTTPException(status_code=401, detail="Invalid connector token")

    registration_id = payload.get("registration_id")
    company_id = payload.get("company_id")
    if not registration_id or not company_id:
        raise HTTPException(status_code=401, detail="Malformed connector token")

    try:
        result = (
            db.table("connector_registrations")
            .select("*")
            .eq("id", registration_id)
            .eq("company_id", company_id)
            .execute()
        )
    except Exception as exc:
        log.error("Connector auth DB lookup failed: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not result.data:
        raise HTTPException(status_code=401, detail="Connector registration not found")

    return result.data[0]


# ─── Helper ───────────────────────────────────────────────────────────────────

def _mark_stale_connectors(db, company_id: str) -> None:
    """Mark connectors that haven't heartbeated recently as stale."""
    stale_cutoff = (
        datetime.now(timezone.utc) - timedelta(seconds=STALE_THRESHOLD_SECONDS)
    ).isoformat()
    try:
        db.table("connector_registrations").update({
            "status": "stale",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).eq("company_id", company_id).eq("status", "connected").lt(
            "last_heartbeat", stale_cutoff
        ).execute()
    except Exception as exc:
        log.warning("Failed to mark stale connectors for %s: %s", company_id, exc)


# ─── Registration ─────────────────────────────────────────────────────────────

@router.post(
    "/register", response_model=RegisterResponse,
    dependencies=[Depends(_local_connector_enabled)],
)
async def register_connector(
    req: RegisterRequest,
    user: dict = Depends(require_permission("view_all")),
    _sub=Depends(require_active_subscription()),
    db=Depends(get_db),
):
    """
    Called by a local connector on first startup.

    The install_secret is validated against the company's stored secret.
    On success, returns a long-lived connector_token JWT.
    The connector must store this token securely and use it for all
    subsequent API calls.
    """
    if "role" in user and user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Only owners or managers can register connectors")
    if req.company_id != user["company_id"]:
        raise HTTPException(status_code=403, detail="company_id mismatch")

    # Validate install_secret against the company's stored secret
    try:
        company = (
            db.table("companies")
            .select("connector_install_secret")
            .eq("id", req.company_id)
            .execute()
        )
    except Exception as exc:
        log.error("Register: company lookup failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not company.data:
        raise HTTPException(status_code=404, detail="Company not found")

    stored_secret = (company.data[0] or {}).get("connector_install_secret")
    # Only sha256 digests are accepted; database migration must run before
    # deploying this version. Legacy plaintext rows are deliberately refused.
    supplied_digest = "sha256:" + hashlib.sha256(req.install_secret.encode()).hexdigest()
    if not stored_secret or not stored_secret.startswith("sha256:") or not secrets.compare_digest(
        supplied_digest, stored_secret
    ):
        raise HTTPException(status_code=403, detail="Invalid install secret")

    # The secret works once. Claim it atomically BEFORE registering: the
    # conditional update only matches while the stored digest is still the one
    # just checked, so two registrations racing with one secret cannot both
    # succeed, and a newer secret generated meanwhile is never wiped.
    try:
        claimed = (
            db.table("companies")
            .update({"connector_install_secret": None})
            .eq("id", req.company_id)
            .eq("connector_install_secret", supplied_digest)
            .execute()
        )
    except Exception as exc:
        log.error("Register: install secret claim failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    if not getattr(claimed, "data", None):
        raise HTTPException(status_code=403, detail="Invalid install secret")

    return _complete_registration(
        db,
        company_id=req.company_id,
        connector_type=req.connector_type.value,
        connector_id=req.connector_id,
        version=req.version,
        capabilities=req.capabilities,
        metadata=req.metadata,
    )


def _complete_registration(
    db, *, company_id: str, connector_type: str, connector_id: str, version: str,
    capabilities: list, metadata: dict,
) -> RegisterResponse:
    """Upsert the registration row and issue the connector token."""
    now = datetime.now(timezone.utc).isoformat()
    # Upsert registration row
    try:
        result = (
            db.table("connector_registrations")
            .upsert(
                {
                    "company_id": company_id,
                    "connector_type": connector_type,
                    "connector_id": connector_id,
                    "version": version,
                    "status": "connected",
                    "capabilities": capabilities,
                    "metadata": metadata,
                    "last_heartbeat": now,
                    "registered_at": now,
                    "updated_at": now,
                },
                on_conflict="company_id,connector_type,connector_id",
            )
            .execute()
        )
    except Exception as exc:
        log.error("Register: upsert failed: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    registration_id = result.data[0]["id"]

    # Issue connector JWT (long-lived: 100 days)
    connector_token = create_access_token(
        {
            "scope": "connector",
            "registration_id": registration_id,
            "company_id": company_id,
            "connector_type": connector_type,
        },
        expires_delta=timedelta(days=100),
    )

    log.info(
        "Connector registered: type=%s id=%s company=%s",
        sanitize_log_value(connector_type),
        sanitize_log_value(connector_id),
        sanitize_log_value(company_id),
    )
    return RegisterResponse(
        registration_id=registration_id,
        connector_token=connector_token,
        task_poll_interval_seconds=30,
        heartbeat_interval_seconds=HEARTBEAT_INTERVAL_SECONDS,
        cloud_api_base=settings.frontend_url or "http://localhost:8000",
        message="registered",
    )


# ─── One-time registration codes (QuickBooks Desktop helper) ─────────────────

class RegistrationCodeResponse(BaseModel):
    registration_code: str
    expires_at: datetime


class RegisterWithCodeRequest(BaseModel):
    """First registration of the QuickBooks Desktop helper, with a one-time code."""
    model_config = ConfigDict(extra="forbid")

    company_id: str = Field(min_length=36, max_length=36)
    connector_type: ConnectorType
    connector_id: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=40)
    registration_code: str = Field(min_length=1, max_length=100)
    capabilities: list[str] = Field(default_factory=list, max_length=20)
    metadata: dict = Field(default_factory=dict)


def _code_http_error(exc) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


@router.post(
    "/registration-code", response_model=RegistrationCodeResponse,
    dependencies=[Depends(_local_connector_enabled)],
)
async def issue_registration_code(
    response: Response,
    user: dict = Depends(require_permission("view_all")),
    _sub=Depends(require_active_subscription()),
    db=Depends(get_db),
):
    """
    One-time code the desktop app hands to the QuickBooks Desktop helper so it
    can register itself. Called by the desktop app's Rust side, not by web
    pages. Owners and managers only; 10 minutes; single use; rate-limited.
    """
    from app.services import connector_registration_codes as codes

    response.headers["Cache-Control"] = "no-store"
    try:
        issued = codes.issue_code(
            db, company_id=user["company_id"], user_id=str(user.get("sub") or user.get("id") or ""),
            role=str(user.get("role") or ""),
        )
    except codes.CodeError as exc:
        raise _code_http_error(exc)
    return RegistrationCodeResponse(registration_code=issued.code, expires_at=issued.expires_at)


@router.post(
    "/register-with-code", response_model=RegisterResponse,
    dependencies=[Depends(_local_connector_enabled)],
)
async def register_with_code(
    req: RegisterWithCodeRequest,
    response: Response,
    db=Depends(get_db),
):
    """
    Called once by the QuickBooks Desktop helper. The one-time code is the
    credential: it must be unexpired, unused, issued for this company, and its
    issuer must still be an active owner or manager. Any failure gives the same
    403 so a caller learns nothing about which check failed.
    """
    from app.services import connector_registration_codes as codes

    response.headers["Cache-Control"] = "no-store"
    if req.connector_type != ConnectorType.QB_DESKTOP:
        raise HTTPException(status_code=403, detail=codes.INVALID_CODE)
    try:
        redeemed = codes.redeem_code(db, code=req.registration_code, company_id=req.company_id)
        if not codes.issuer_still_allowed(db, company_id=redeemed.company_id, user_id=redeemed.issued_by):
            codes._audit(db, redeemed.company_id, "connector_registration_code_refused", None,
                         {"code_id": redeemed.code_id, "reason": "issuer_no_longer_allowed"})
            raise codes.CodeError(403, codes.INVALID_CODE, "issuer")
    except codes.CodeError as exc:
        raise _code_http_error(exc)

    # Same paywall as /register, checked for the code's company.
    require_active_subscription()(user={"company_id": redeemed.company_id}, db=db)

    result = _complete_registration(
        db,
        company_id=redeemed.company_id,
        connector_type=req.connector_type.value,
        connector_id=req.connector_id,
        version=req.version,
        capabilities=req.capabilities,
        metadata=req.metadata,
    )
    codes.link_registration(db, code_id=redeemed.code_id, registration_id=result.registration_id)
    codes._audit(db, redeemed.company_id, "connector_registered", redeemed.issued_by,
                 {"code_id": redeemed.code_id, "registration_id": result.registration_id,
                  "method": "registration_code", "connector_type": req.connector_type.value})
    return result


# ─── Heartbeat ────────────────────────────────────────────────────────────────

@router.post("/heartbeat", response_model=HeartbeatResponse)
async def connector_heartbeat(
    req: HeartbeatRequest,
    connector: dict = Depends(get_connector_identity),
    db=Depends(get_db),
):
    """
    Periodic liveness ping from the connector.
    Updates last_heartbeat and clears stale status.
    Returns count of pending tasks as a hint.
    """
    now = datetime.now(timezone.utc)
    try:
        db.table("connector_registrations").update({
            "last_heartbeat": now.isoformat(),
            "status": "connected" if req.status == "ok" else req.status,
            "last_error": req.metrics.get("last_error"),
            "updated_at": now.isoformat(),
        }).eq("id", connector["id"]).execute()
    except Exception as exc:
        log.warning("Heartbeat DB update failed for %s: %s", connector["id"], exc)

    # Count pending tasks for this connector
    pending = 0
    try:
        result = (
            db.table("connector_tasks")
            .select("id", count="exact")
            .eq("company_id", connector["company_id"])
            .eq("connector_type", connector["connector_type"])
            .eq("status", "pending")
            .execute()
        )
        pending = result.count or 0
    except Exception:
        pass  # table may not exist yet; non-fatal

    return HeartbeatResponse(
        acknowledged=True,
        server_time=now,
        pending_task_count=pending,
    )


# ─── Task polling ─────────────────────────────────────────────────────────────

# Re-delivery window: if a task was dispatched but no result received within
# this many seconds, it becomes eligible for re-dispatch to another connector.
_TASK_REDELIVERY_SECONDS = 300  # 5 minutes


@router.get("/tasks", response_model=FetchTaskResponse)
async def fetch_connector_tasks(
    max_tasks: Annotated[int, Query(ge=1, le=10)] = 1,
    connector: dict = Depends(get_connector_identity),
    db=Depends(get_db),
):
    """
    Connector polls for pending tasks.

    Returns up to max_tasks tasks and marks them as 'dispatched'.

    Idempotency: a task dispatched more than _TASK_REDELIVERY_SECONDS ago without
    a result is treated as 'pending' again, preventing permanent loss on connector
    crash.  A task is never returned twice within the redelivery window.
    """
    now = datetime.now(timezone.utc)
    redelivery_cutoff = (now - timedelta(seconds=_TASK_REDELIVERY_SECONDS)).isoformat()

    tasks_out = []
    try:
        # Fetch tasks that are either:
        #   a) status='pending'  (never dispatched), OR
        #   b) status='dispatched' AND dispatched_at < redelivery_cutoff
        #      (dispatched but no result within the window — eligible for re-dispatch)
        result = (
            db.table("connector_tasks")
            .select("*")
            .eq("company_id", connector["company_id"])
            .eq("connector_type", connector["connector_type"])
            .in_("status", ["pending", "dispatched"])
            .order("priority", desc=False)
            .order("issued_at", desc=False)
            .limit(max_tasks * 5)  # over-fetch to filter in Python
            .execute()
        )
        rows = result.data or []

        for row in rows:
            if len(tasks_out) >= max_tasks:
                break
            # Defense in depth: quarantine legacy write tasks already in the
            # queue before this policy gate was deployed. Never hand them to
            # an agent without recorded PolicyEngine approval.
            if row["task_type"] in ("create_invoice", "create_po", "update_item"):
                db.table("connector_tasks").update({
                    "status": "cancelled",
                    "error_message": "Write requires PolicyEngine approval",
                }).eq("id", row["id"]).eq("company_id", connector["company_id"]).execute()
                log.warning("Blocked unapproved legacy connector write %s", row["id"])
                continue

            # Skip recently-dispatched tasks (still within redelivery window)
            if (
                row["status"] == "dispatched"
                and row.get("dispatched_at")
                and row["dispatched_at"] >= redelivery_cutoff
            ):
                continue

            # Atomically mark dispatched — only this connector gets this task
            db.table("connector_tasks").update({
                "status": "dispatched",
                "dispatched_at": now.isoformat(),
                "dispatcher_id": connector["id"],
            }).eq("id", row["id"]).in_("status", ["pending", "dispatched"]).execute()

            tasks_out.append(row)

    except Exception as exc:
        log.warning("Task fetch failed for connector %s: %s", connector["id"], exc)

    return FetchTaskResponse(tasks=tasks_out, server_time=now)


# ─── Task result submission ───────────────────────────────────────────────────

@router.post("/task-result", response_model=SubmitResultResponse)
async def submit_task_result(
    result: TaskResult,
    connector: dict = Depends(get_connector_identity),
    db=Depends(get_db),
):
    """
    Connector submits the result of a completed (or failed) task.
    The cloud stores the result, updates the workflow, and optionally
    returns the next task.
    """
    if result.company_id != connector["company_id"]:
        raise HTTPException(status_code=403, detail="company_id mismatch")

    now = datetime.now(timezone.utc)
    try:
        # Scope the update to the connector's own tenant: the company_id check
        # above only validates the client-supplied body, not the target row.
        updated = db.table("connector_tasks").update({
            "status": result.status.value,
            "result_data": result.data,
            "rows_returned": result.rows_returned,
            "error_message": result.error_message,
            "error_code": result.error_code,
            "duration_ms": result.duration_ms,
            "completed_at": (result.completed_at or now).isoformat(),
        }).eq("id", result.task_id).eq("company_id", connector["company_id"]).execute()
        if not (getattr(updated, "data", None) or []):
            raise HTTPException(status_code=404, detail="Task not found")
    except HTTPException:
        raise
    except Exception as exc:
        log.error("Task result update failed for %s: %s", result.task_id, exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    # Update last_sync_at on registration
    if result.status == TaskStatus.COMPLETED:
        try:
            db.table("connector_registrations").update({
                "last_sync_at": now.isoformat(),
                "last_sync_status": "ok",
                "updated_at": now.isoformat(),
            }).eq("id", connector["id"]).execute()
        except Exception as exc:
            log.warning("Failed to update last_sync_at: %s", exc)

    return SubmitResultResponse(acknowledged=True)


# ─── Sync status ──────────────────────────────────────────────────────────────

@router.post("/sync-status", response_model=SyncStatusResponse)
async def report_sync_status(
    report: SyncStatusReport,
    connector: dict = Depends(get_connector_identity),
    db=Depends(get_db),
):
    """Connector reports incremental sync progress."""
    now = datetime.now(timezone.utc)
    try:
        db.table("connector_sync_logs").insert({
            "connector_id": connector["id"],
            "company_id": connector["company_id"],
            "sync_type": report.sync_type,
            "entity_type": report.entity_type,
            "status": "ok" if report.is_final and not report.error_detail else (
                "error" if report.error_detail else "running"
            ),
            "rows_fetched": report.rows_fetched,
            "rows_upserted": report.rows_upserted,
            "rows_errored": report.rows_errored,
            "error_detail": report.error_detail,
            "started_at": now.isoformat(),
            "completed_at": now.isoformat() if report.is_final else None,
            "metadata": report.metadata,
        }).execute()
    except Exception as exc:
        log.warning("Sync status insert failed: %s", exc)

    if report.is_final:
        try:
            db.table("connector_registrations").update({
                "last_sync_at": now.isoformat(),
                "last_sync_status": "error" if report.error_detail else "ok",
                "last_error": report.error_detail,
                "updated_at": now.isoformat(),
            }).eq("id", connector["id"]).execute()
        except Exception as exc:
            log.warning("Failed to update connector last_sync: %s", exc)

    return SyncStatusResponse(acknowledged=True)


# ─── Error reporting ──────────────────────────────────────────────────────────

@router.post("/error", response_model=ConnectorErrorResponse)
async def report_connector_error(
    report: ConnectorErrorReport,
    connector: dict = Depends(get_connector_identity),
    db=Depends(get_db),
):
    """Connector reports a non-task error (network down, QB crash, etc.)."""
    now = datetime.now(timezone.utc)
    try:
        db.table("connector_registrations").update({
            "status": "error",
            "last_error": f"[{report.error_type}] {report.error_message}",
            "updated_at": now.isoformat(),
        }).eq("id", connector["id"]).execute()
    except Exception as exc:
        log.warning("Connector error update failed: %s", exc)

    log.warning(
        "Connector error reported: type=%s company=%s error=%s",
        report.error_type,
        connector["company_id"],
        report.error_message,
    )
    return ConnectorErrorResponse(
        acknowledged=True,
        remediation_hint=_remediation_hint(report.error_type),
    )


def _remediation_hint(error_type: str) -> str | None:
    hints = {
        "qb_connection": "Ensure QuickBooks Desktop is running and logged in.",
        "credential_expired": "Re-authenticate QuickBooks from Settings → Integrations.",
        "network": "Check network connectivity from the connector machine.",
    }
    return hints.get(error_type)


# ─── Status read (web UI) ─────────────────────────────────────────────────────

@router.get("/status")
async def get_connector_status(
    user: dict = Depends(require_permission("view_all")),
    _sub=Depends(require_active_subscription()),
    db=Depends(get_db),
):
    """
    Returns health status of all connectors for the current company.
    Used by the web UI connector-health dashboard.
    """
    if "role" in user and user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Connector status requires owner or manager access")
    company_id = user["company_id"]
    _mark_stale_connectors(db, company_id)

    try:
        result = (
            db.table("connector_registrations")
            .select("*")
            .eq("company_id", company_id)
            .execute()
        )
    except Exception as exc:
        log.error("Connector status fetch failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    connectors = []
    now = datetime.now(timezone.utc)
    for row in (result.data or []):
        last_hb_str = row.get("last_heartbeat")
        last_hb = None
        is_stale = False
        if last_hb_str:
            try:
                last_hb = datetime.fromisoformat(last_hb_str)
                if last_hb.tzinfo is None:
                    last_hb = last_hb.replace(tzinfo=timezone.utc)
                is_stale = (now - last_hb).total_seconds() > STALE_THRESHOLD_SECONDS
            except ValueError:
                pass

        connectors.append(ConnectorStatus(
            id=str(row["id"]),
            company_id=str(row["company_id"]),
            connector_type=row["connector_type"],
            connector_id=row["connector_id"],
            version=row.get("version"),
            status=row["status"],
            last_heartbeat=last_hb,
            last_sync_at=row.get("last_sync_at"),
            last_sync_status=row.get("last_sync_status"),
            last_error=row.get("last_error"),
            capabilities=row.get("capabilities") or [],
            is_stale=is_stale,
        ))

    return {
        "connectors": [
            {
                "id": c.id,
                "connector_type": c.connector_type,
                "connector_id": c.connector_id,
                "version": c.version,
                "status": "stale" if c.is_stale else c.status,
                "last_heartbeat": c.last_heartbeat.isoformat() if c.last_heartbeat else None,
                "last_sync_at": c.last_sync_at,
                "last_sync_status": c.last_sync_status,
                "last_error": c.last_error,
                "capabilities": c.capabilities,
            }
            for c in connectors
        ]
    }


@router.get("/status/{registration_id}")
async def get_single_connector_status(
    registration_id: str,
    user: dict = Depends(require_permission("view_all")),
    _sub=Depends(require_active_subscription()),
    db=Depends(get_db),
):
    """Single connector detail with recent sync logs."""
    if "role" in user and user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Connector status requires owner or manager access")
    company_id = user["company_id"]
    try:
        reg = (
            db.table("connector_registrations")
            .select("*")
            .eq("id", registration_id)
            .eq("company_id", company_id)
            .execute()
        )
    except Exception as exc:
        log.error("Single connector fetch failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not reg.data:
        raise HTTPException(status_code=404, detail="Connector not found")

    # Last 20 sync logs
    try:
        logs = (
            db.table("connector_sync_logs")
            .select("*")
            .eq("connector_id", registration_id)
            .order("started_at", desc=True)
            .limit(20)
            .execute()
        )
        sync_logs = logs.data or []
    except Exception:
        sync_logs = []

    return {
        "connector": reg.data[0],
        "sync_logs": sync_logs,
    }


# ─── Install secret generation (owner-only) ───────────────────────────────────

@router.post("/generate-install-secret", dependencies=[Depends(_local_connector_enabled)])
async def generate_install_secret(
    user: dict = Depends(get_current_user),
    _sub=Depends(require_active_subscription()),
    db=Depends(get_db),
):
    """
    Generate (or rotate) the install_secret for this company.
    The secret is shown once here; the user copies it into the connector installer.
    Returns the plaintext secret (stored hashed in DB).
    """
    from app.auth.rbac import require_permission
    if user.get("role") not in ("owner",):
        raise HTTPException(status_code=403, detail="Only owners can generate install secrets")

    raw_secret = secrets.token_urlsafe(32)
    try:
        db.table("companies").update({
            "connector_install_secret": "sha256:" + hashlib.sha256(raw_secret.encode()).hexdigest(),
        }).eq("id", user["company_id"]).execute()
    except Exception as exc:
        log.error("Failed to store install secret: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    return {
        "install_secret": raw_secret,
        "warning": "Copy this secret now — it will not be shown again. "
                   "Use it during connector installation; it works for one installation.",
    }


# ─── Task dispatch (cloud → connector queue) ─────────────────────────────────

class DispatchTaskRequest(BaseModel):
    task_type: str
    parameters: dict = {}
    priority: int = 5
    timeout_seconds: int = 300
    correlation_id: str | None = None


@router.post("/dispatch-task", dependencies=[Depends(_local_connector_enabled)])
async def dispatch_task(
    body: DispatchTaskRequest,
    user: dict = Depends(get_current_user),
    _sub=Depends(require_active_subscription()),
    db=Depends(get_db),
):
    """
    Enqueue a task for the company's connector to execute.
    The connector will pick it up on its next task poll (within 30s).

    Returns the task_id that can be used to query the result via
    GET /api/connectors/task-result/{task_id}.
    """
    import uuid
    from app.domain.connector_protocol import QB_DESKTOP_CAPABILITIES, TaskType

    # Dispatching work to the tenant's QuickBooks connector is an action, not a
    # read: only owner/manager may trigger it (viewer/sales_rep/back_office
    # could previously enqueue create_invoice / create_po / update_item).
    if user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Insufficient role to dispatch connector tasks")

    # The connector executes whatever task_type it is handed — validate it
    # against the protocol enum instead of accepting a free-form string.
    valid_types = {t.value for t in TaskType}
    if body.task_type not in valid_types:
        raise HTTPException(status_code=422, detail=f"Unknown task_type '{body.task_type}'")

    # The local connector does not implement write tasks. In particular, an
    # owner role is NOT equivalent to a PolicyEngine-approved action. Block
    # all three writes until a durable approval-queue consumer, explicit policy
    # evaluation and an executable connector implementation exist. Do not
    # enqueue anything that a connector can execute without those gates.
    if body.task_type in ("create_invoice", "create_po", "update_item"):
        raise HTTPException(
            status_code=403,
            detail="Connector writes require PolicyEngine approval; this path is disabled",
        )

    company_id = user["company_id"]

    # Verify connector exists and is connected (or stale — still try)
    try:
        reg_result = (
            db.table("connector_registrations")
            .select("id, connector_type, status")
            .eq("company_id", company_id)
            .in_("status", ["connected", "stale"])
            .limit(1)
            .execute()
        )
    except Exception as exc:
        log.error("dispatch_task: connector lookup failed: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    if not reg_result.data:
        raise HTTPException(
            status_code=404,
            detail="No connected connector found for this company. "
                   "Please install and start the QB Desktop connector.",
        )

    connector = reg_result.data[0]
    task_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    try:
        db.table("connector_tasks").insert({
            "id": task_id,
            "task_id": task_id,
            "company_id": company_id,
            "connector_type": connector["connector_type"],
            "task_type": body.task_type,
            "parameters": body.parameters,
            "status": "pending",
            "priority": body.priority,
            "timeout_seconds": body.timeout_seconds,
            "correlation_id": body.correlation_id,
            "issued_at": now,
        }).execute()
    except Exception as exc:
        log.error("dispatch_task: insert failed: %s", exc)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")

    log.info(
        "Task dispatched: type=%s task_id=%s company=%s",
        body.task_type, task_id, company_id,
    )
    return {
        "task_id": task_id,
        "status": "pending",
        "connector_status": connector["status"],
        "issued_at": now,
    }
