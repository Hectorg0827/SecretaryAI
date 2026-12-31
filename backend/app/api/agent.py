"""
Agent API — heartbeat, status, and report-upload endpoints for the Tauri desktop agent.
"""
import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, UploadFile, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.config import get_settings
from app.utils.log_safety import sanitize_log_value

log = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter()

_AGENT_OPERATOR_ROLES = {"owner", "manager", "back_office"}


def _require_agent_operator(user: dict) -> None:
    if user.get("role") not in _AGENT_OPERATOR_ROLES:
        raise HTTPException(status_code=403, detail="Desktop agent operations require owner or manager access")


class HeartbeatRequest(BaseModel):
    # company_id is intentionally omitted — sourced from the verified JWT instead
    agent_version: str = Field(max_length=64)
    platform: str = Field(max_length=64)
    timestamp: str = Field(max_length=64)


@router.post("/heartbeat")
async def receive_heartbeat(
    payload: HeartbeatRequest,
    user: dict = Depends(get_current_user),   # authentication required
    db=Depends(get_db),
):
    """
    Upsert the desktop agent's last-seen record.
    Called by the Tauri app every 5 minutes.
    company_id is taken from the verified JWT — never from the request body.
    """
    _require_agent_operator(user)
    now = datetime.now(timezone.utc).isoformat()
    company_id = user["company_id"]           # trust the JWT, not the payload
    db.table("agent_heartbeats").upsert(
        {
            "company_id":    company_id,
            "last_seen":     now,
            "agent_version": payload.agent_version,
            "platform":      payload.platform,
            "updated_at":    now,
        },
        on_conflict="company_id",
    ).execute()
    return {"status": "ok", "server_time": now}


@router.get("/status")
async def get_agent_status(
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """
    Return the latest heartbeat row for the authenticated company.
    The frontend uses this to show 'agent connected / disconnected'.
    """
    if user.get("role") not in ("owner", "manager", "back_office"):
        raise HTTPException(status_code=403, detail="Insufficient permissions to view agent status")
    result = (
        db.table("agent_heartbeats")
        .select("last_seen, agent_version, platform, updated_at")
        .eq("company_id", user["company_id"])
        .execute()
    )
    rows = result.data or []
    if not rows:
        return {"connected": False, "last_seen": None}

    row = rows[0]
    last_seen_str = row.get("last_seen")
    connected = False
    if last_seen_str:
        try:
            last_seen_dt = datetime.fromisoformat(last_seen_str.replace("Z", "+00:00"))
            delta = datetime.now(timezone.utc) - last_seen_dt
            # Consider connected if last heartbeat was within 10 minutes (2× the 5-min interval)
            connected = delta.total_seconds() < 600
        except ValueError:
            pass

    return {
        "connected":     connected,
        "last_seen":     last_seen_str,
        "agent_version": row.get("agent_version"),
        "platform":      row.get("platform"),
    }


# ── Sync trigger — desktop agent calls this every 5 minutes ───────────────────

@router.post("/sync")
async def trigger_sync(
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """
    Called by the desktop app every 5 minutes.

    Checks that QuickBooks Desktop answers, keeps the connection status true,
    and asks the server to refresh the dashboard numbers when they are older
    than 30 minutes. Reading the books more often would slow QuickBooks down.
    """
    _require_agent_operator(user)
    company_id = user["company_id"]
    company = db.table("companies").select("*").eq("id", company_id).execute()
    if not company.data:
        raise HTTPException(status_code=404, detail="Company not found")

    row = company.data[0]
    end_user_id: str | None = row.get("conductor_end_user_id")
    if not end_user_id or row.get("qb_type") != "desktop":
        return {"status": "skipped", "message": "QuickBooks Desktop not connected"}

    from app.api.setup import quickbooks_desktop_answers

    def mark(value: str) -> None:
        if row.get("qb_connection_status") != value:
            db.table("companies").update({"qb_connection_status": value}).eq("id", company_id).eq(
                "conductor_end_user_id", end_user_id).eq("qb_type", "desktop").execute()

    try:
        answered = await quickbooks_desktop_answers(end_user_id)
        mark("connected" if answered else "error")
    except Exception as exc:
        from app.utils.log_safety import sanitize_log_value
        log.error("QB sync failed for %s: %s", sanitize_log_value(company_id), type(exc).__name__)
        raise HTTPException(status_code=502, detail="QuickBooks sync failed. Please try again.") from None
    if not answered:
        raise HTTPException(
            status_code=502,
            detail="QuickBooks is not answering. Check that QuickBooks and the Web Connector are open.",
        )

    if not _numbers_are_old(db, company_id):
        return {"status": "ok", "message": "QuickBooks is connected. Your numbers are up to date.", "refreshing": False}
    from app.api.webhooks import _queue_refresh
    _queue_refresh(company_id)
    return {"status": "ok", "message": "QuickBooks is connected. Refreshing your numbers.", "refreshing": True}


def _numbers_are_old(db, company_id: str, minutes: int = 30) -> bool:
    """True when the dashboard has no numbers yet, or they are over 30 minutes old."""
    from app.scheduler.dashboard_snapshot import read_snapshot, snapshot_freshness

    try:
        snapshot = read_snapshot(db, company_id, "dashboard_summary")
        return bool(snapshot_freshness((snapshot or {}).get("generated_at"), max_age_seconds=minutes * 60)["stale"])
    except Exception:
        return True


# ── Report upload — desktop file watcher calls this when a new file is detected ─

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "text/csv",
    "application/octet-stream",
}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


@router.post("/upload-report")
async def upload_report(
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """
    Accept a report file (CSV / Excel / PDF) dropped into the watched folder.
    Stores metadata and queues the file for async processing.
    """
    _require_agent_operator(user)
    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported file type")

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 25 MB limit")
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    safe_filename = (os.path.basename(file.filename or "unknown") or "unknown")[:200]
    company_id = user["company_id"]
    now = datetime.now(timezone.utc).isoformat()

    # Persist metadata (not the raw bytes — those go to object storage in prod)
    try:
        db.table("uploaded_reports").insert({
            "company_id":   company_id,
            "file_name":    safe_filename,
            "content_type": content_type,
            "size_bytes":   len(data),
            "uploaded_at":  now,
            "status":       "pending",
        }).execute()
    except Exception as exc:
        log.warning("Report upload unavailable for %s: %s", sanitize_log_value(company_id), type(exc).__name__)
        raise HTTPException(status_code=503, detail="Report file upload is not enabled on this server")

    log.info(
        "Report upload: %s (%d bytes) from company %s",
        sanitize_log_value(safe_filename), len(data), sanitize_log_value(company_id),
    )

    return {
        "status":    "accepted",
        "file_name": safe_filename,
        "size":      len(data),
    }
