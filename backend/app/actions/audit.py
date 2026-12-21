"""
Audit logger — every action taken by the AI or system is recorded.

action_log is append-only and hash-chained in the database (migration
20261221120100): the chain fields are computed by a trigger, so this module
never sends chain_seq / prev_hash / row_hash.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

ALERT_DECISIONS = {"approve": "approved", "edit": "edited", "ignore": "ignored"}


def _record(
    company_id: str, actor: str, action_type: str, autonomy_level: str,
    payload: dict[str, Any], status: str, approved_by: Optional[str],
    reason: Optional[str],
) -> dict:
    record = {
        "id": str(uuid.uuid4()),
        "company_id": company_id,
        "actor": actor,
        "action_type": action_type,
        "autonomy_level": autonomy_level,
        "description": f"{actor} → {action_type}",
        "data_involved": payload,
        "status": status,
        "approved_by": approved_by,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if reason is not None:
        record["reason"] = str(reason)[:2000]
    return record


def log_action_sync(
    db,
    company_id: str,
    actor: str,
    action_type: str,
    autonomy_level: str,
    payload: dict[str, Any],
    status: str,
    approved_by: Optional[str] = None,
    reason: Optional[str] = None,
) -> str:
    """Synchronous variant for Celery tasks and other sync callers."""
    record = _record(company_id, actor, action_type, autonomy_level, payload,
                     status, approved_by, reason)
    if hasattr(db, "table"):
        db.table("action_log").insert(record).execute()
    else:
        db.execute(
            "INSERT INTO action_log (id, company_id, actor, action_type, autonomy_level, "
            "description, data_involved, status, approved_by, created_at) VALUES "
            "(:id, :company_id, :actor, :action_type, :autonomy_level, :description, "
            ":data_involved, :status, :approved_by, :created_at)",
            record,
        )
    return record["id"]


async def log_action(
    db,
    company_id: str,
    actor: str,
    action_type: str,
    autonomy_level: str,
    payload: dict[str, Any],
    status: str,
    approved_by: Optional[str] = None,
    reason: Optional[str] = None,
) -> str:
    """
    Insert an audit record. Returns the log entry ID.
    db is a Supabase client or SQLAlchemy session.
    """
    return log_action_sync(
        db, company_id=company_id, actor=actor, action_type=action_type,
        autonomy_level=autonomy_level, payload=payload, status=status,
        approved_by=approved_by, reason=reason,
    )


def record_alert_decision(
    db,
    *,
    company_id: str,
    user_id: str,
    user_role: str,
    alert_id: str,
    alert_type: str,
    decision: str,
    reason: Optional[str] = None,
    original: Optional[dict] = None,
    edited: Optional[dict] = None,
) -> str:
    """Record who decided what, when and why for an Approve / Edit / Ignore tap.

    * who: user_id + role (from the authenticated session, never the client)
    * what: alert id/type, the decision, and for edits the before/after
    * when: created_at (and the chain position assigned by the database)
    * why: reason (required for Ignore and Edit so the owner can review later)
    """
    status = ALERT_DECISIONS.get(decision)
    if status is None:
        raise ValueError("decision must be approve, edit or ignore")
    cleaned = (reason or "").strip()
    if decision in ("edit", "ignore") and not cleaned:
        raise ValueError("a reason is required to edit or ignore an alert")
    if decision == "edit" and edited is None:
        raise ValueError("an edit decision must include the edited content")
    payload: dict[str, Any] = {
        "alert_id": str(alert_id),
        "alert_type": str(alert_type),
        "decision": decision,
        "decided_by_role": user_role,
    }
    if original is not None:
        payload["original"] = original
    if edited is not None:
        payload["edited"] = edited
    return log_action_sync(
        db, company_id=company_id, actor=user_id, action_type="alert_decision",
        autonomy_level="control", payload=payload, status=status,
        approved_by=user_id if decision in ("approve", "edit") else None,
        reason=cleaned or None,
    )
