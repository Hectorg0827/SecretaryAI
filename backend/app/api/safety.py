"""Safety controls: the automation kill switch and audit-chain verification.

Not behind the paywall: an owner must always be able to stop automation.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.safety.kill_switch import KillSwitch, KillSwitchPermissionError

log = logging.getLogger(__name__)
router = APIRouter()

_LEADERS = ("owner", "manager")


class PauseRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


class ManagerAccessRequest(BaseModel):
    allowed: bool


def _state_response(state, role: str) -> dict:
    data = state.to_public()
    data["can_toggle"] = role == "owner" or (role == "manager" and state.allow_manager_toggle)
    data["can_change_manager_access"] = role == "owner"
    return data


@router.get("/automation")
async def automation_state(user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Every member may see whether automation is paused (header indicator)."""
    state = KillSwitch(db).state(user["company_id"])
    return _state_response(state, user.get("role", ""))


def _change(db, user: dict, *, paused: bool, reason: Optional[str]) -> dict:
    if user.get("role") not in _LEADERS:
        raise HTTPException(status_code=403, detail="Only the owner or an allowed manager can do this")
    try:
        state = KillSwitch(db).set_paused(
            user["company_id"], paused=paused, actor_id=user["sub"],
            actor_role=user["role"], reason=reason,
        )
    except KillSwitchPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception:
        log.exception("Kill-switch change failed")
        raise HTTPException(status_code=503, detail="Could not change automation state; try again")
    return _state_response(state, user["role"])


@router.post("/automation/pause")
async def pause_automation(req: PauseRequest, user: dict = Depends(get_current_user), db=Depends(get_db)):
    return _change(db, user, paused=True, reason=req.reason)


@router.post("/automation/resume")
async def resume_automation(req: PauseRequest, user: dict = Depends(get_current_user), db=Depends(get_db)):
    return _change(db, user, paused=False, reason=req.reason)


@router.put("/automation/manager-access")
async def set_manager_access(
    req: ManagerAccessRequest, user: dict = Depends(get_current_user), db=Depends(get_db),
):
    if user.get("role") != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can do this")
    try:
        state = KillSwitch(db).set_manager_allowed(
            user["company_id"], allowed=req.allowed, actor_id=user["sub"], actor_role="owner",
        )
    except Exception:
        log.exception("Manager kill-switch access change failed")
        raise HTTPException(status_code=503, detail="Could not save; try again")
    return _state_response(state, "owner")


@router.get("/audit/verify")
async def verify_audit_chain(user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Recompute the company's action_log hash chain and report any break."""
    if user.get("role") not in _LEADERS:
        raise HTTPException(status_code=403, detail="Only the owner or a manager can do this")
    try:
        result = db.rpc("verify_action_log_chain", {"p_company_id": user["company_id"]}).execute()
        rows = result.data
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError("unexpected verification response")
        row = rows[0]
    except Exception:
        log.exception("Audit chain verification unavailable")
        raise HTTPException(status_code=503, detail="Audit verification unavailable")
    ok = row.get("ok") is True
    return {
        "intact": ok,
        "rows_checked": int(row.get("rows_checked") or 0),
        "first_broken_seq": row.get("first_broken_seq"),
        "problem": row.get("problem"),
    }
