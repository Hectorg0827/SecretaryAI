"""Mail action center. The parent communications router supplies the paid gate."""
from datetime import date, datetime, timezone
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool

from app.api.deps import get_db
from app.auth.rbac import require_permission
from app.communications import center

router = APIRouter(prefix="/center")
_read = require_permission("view_all")
_owner = require_permission("manage_users")


def ensure_member(user, db):
    members = center.members(db, user["company_id"])
    if not any(m["id"] == user["sub"] for m in members):
        raise HTTPException(403, "Mailbox access unavailable")
    return members


@router.get("/summary")
def summary(user: dict = Depends(_read), db=Depends(get_db)):
    ensure_member(user, db)
    return center.summary(db, user["company_id"])


@router.get("")
def list_actions(user: dict = Depends(_read), db=Depends(get_db)):
    cid = user["company_id"]
    members = ensure_member(user, db)
    config = center.settings(db, cid)
    items = center.visible(db, cid, config["level"], include_closed=True)
    return {"items": items, "level": config["level"], "monitoring": config["monitoring"],
            "can_manage": user["role"] == "owner", "last_sync": config.get("last_sync"),
            "last_error": config.get("last_error"), "members": members,
            "impact": center.impact(db, cid, [i for i in items if i["status"] == "open"])}


class Settings(BaseModel):
    monitoring: StrictBool
    level: int = Field(ge=1, le=4, strict=True)


@router.put("/settings")
def configure(body: Settings, user: dict = Depends(_owner), db=Depends(get_db)):
    cid = user["company_id"]
    active = center.scoped(db, "users", cid, "id").eq("id", user["sub"]).eq(
        "role", "owner").eq("is_active", True).execute().data
    if user["role"] != "owner" or not active:
        raise HTTPException(403, "An active owner is required")
    db.table("mail_monitor_settings").upsert({
        "company_id": cid, "user_id": user["sub"], **body.model_dump()
    }, on_conflict="company_id").execute()
    return body


class Change(BaseModel):
    status: Optional[Literal["open", "done", "dismissed"]] = None
    assigned_to: Optional[UUID] = None
    snooze_until: Optional[date] = None


@router.patch("/{action_id}")
def change(action_id: UUID, body: Change, user: dict = Depends(_read), db=Depends(get_db)):
    cid = user["company_id"]
    members = ensure_member(user, db)
    changes = body.model_dump(mode="json", exclude_unset=True)
    if not changes or ("status" in changes and not body.status):
        raise HTTPException(422, "Choose an action")
    if body.assigned_to and (center.settings(db, cid)["level"] < 3 or
                             not any(m["id"] == str(body.assigned_to) for m in members)):
        raise HTTPException(403, "Choose an authorized mailbox member in Coordinate mode")
    if body.snooze_until and body.snooze_until <= center.today():
        raise HTTPException(422, "Choose a future date")
    if body.status in ("done", "dismissed"):
        changes["snooze_until"] = None
    changes.update(changed_by=user["sub"], changed_at=datetime.now(timezone.utc).isoformat())
    query = db.table("mail_actions").update(changes).eq("company_id", cid).eq("id", str(action_id))
    if body.status != "open":
        query = query.eq("status", "open")
    if not query.execute().data:
        raise HTTPException(404, "Action unavailable. Refresh the list.")
    return {"id": str(action_id)}
