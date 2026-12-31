"""Feed API — proactive insights for the company dashboard."""
import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from app.api.deps import get_db
from app.auth.rbac import get_current_user

log = logging.getLogger(__name__)
router = APIRouter()


def _require_feed_access(user: dict) -> None:
    if user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Company proactive feed requires owner or manager access")


@router.get("/")
async def list_feed(
    limit: int = Query(20, ge=1, le=50),
    unread_only: bool = Query(False),
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """Return proactive feed events for the user's company."""
    _require_feed_access(user)
    company_id = user["company_id"]
    q = (
        db.table("feed_events")
        .select("*")
        .eq("company_id", company_id)
        .eq("is_dismissed", False)
        .order("created_at", desc=True)
        .limit(limit)
    )
    if unread_only:
        q = q.eq("is_read", False)
    result = q.execute()
    events = result.data or []
    # Lola learning: hide this user's snoozed alerts, rank by learned relevance
    # (held-back routine items are counted, never silently dropped) and add the
    # 3-line finding with source links. Existing event fields are unchanged.
    from app.api.alert_actions import decorate_feed_events
    decorated = decorate_feed_events(db, user, [dict(e) for e in events])
    events = decorated["events"]
    unread_count = sum(1 for e in events if not e.get("is_read"))
    return {"events": events, "unread_count": unread_count,
            "held_back_count": decorated["held_back_count"],
            "snoozed_count": decorated["snoozed_count"]}


@router.post("/{event_id}/read")
async def mark_read(
    event_id: str,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    _require_feed_access(user)
    db.table("feed_events").update({"is_read": True}).eq("id", event_id).eq("company_id", user["company_id"]).execute()
    return {"status": "ok"}


@router.post("/{event_id}/dismiss")
async def dismiss_event(
    event_id: str,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    _require_feed_access(user)
    db.table("feed_events").update({"is_dismissed": True}).eq("id", event_id).eq("company_id", user["company_id"]).execute()
    return {"status": "ok"}
