"""Owner leadership API: goals, watch items, research findings, business
health, monthly portfolio report, what-if scenarios and bottlenecks.

Owners and managers only. The tenant always comes from the authenticated
user; no request body or query parameter can choose a company. Nothing here
sends anything outside the company or changes QuickBooks.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.auth.rbac import require_permission
from app.leadership import bottlenecks as bn
from app.leadership import goals as goal_store
from app.leadership import health
from app.leadership import research
from app.leadership import watch as watch_store
from app.leadership import what_if

log = logging.getLogger(__name__)
router = APIRouter()

_LEADERS = require_permission("view_financials")   # owner + manager only


def _ids(user: dict) -> tuple[str, Optional[str]]:
    company_id = user.get("company_id")
    if not company_id:
        raise HTTPException(status_code=403, detail="No company on this session")
    return company_id, user.get("sub") or user.get("user_id")


def _optional_adapter(user: dict = Depends(_LEADERS), db=Depends(get_db)):
    """The QuickBooks adapter, or None when it cannot be built (shown as unavailable)."""
    try:
        return get_adapter(user=user, db=db)
    except Exception:
        log.warning("Leadership adapter unavailable")
        return None


def _store_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (goal_store.GoalNotFound, watch_store.WatchNotFound, research.FindingNotFound)):
        return HTTPException(status_code=404, detail="Not found")
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    log.warning("Leadership storage unavailable")
    return HTTPException(status_code=503, detail="This information is unavailable right now")


# ─── Goals ────────────────────────────────────────────────────────────────────

@router.get("/goals")
async def list_goals(
    with_progress: bool = Query(True),
    include_archived: bool = Query(False),
    user: dict = Depends(_LEADERS), db=Depends(get_db), adapter=Depends(_optional_adapter),
):
    company_id, _ = _ids(user)
    try:
        goals = goal_store.list_goals(db, company_id, include_archived=include_archived)
    except Exception as exc:
        raise _store_error(exc) from None
    progress = []
    if with_progress and goals:
        if adapter is None:
            progress = [goal_store.compute_goal_progress(g, None, today=date.today()) for g in goals]
        else:
            progress = await goal_store.progress_for_goals(
                goals, adapter=adapter, db=db, company_id=company_id, today=date.today())
    by_id = {p.get("goal_id"): p for p in progress}
    return {"goals": [{**g, "progress": by_id.get(g.get("id"))} for g in goals]}


@router.post("/goals", status_code=201)
async def create_goal(body: goal_store.GoalCreate, user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return goal_store.create_goal(db, company_id, user_id, body, created_via="web", confirm=True)
    except Exception as exc:
        raise _store_error(exc) from None


@router.patch("/goals/{goal_id}")
async def update_goal(goal_id: str, body: goal_store.GoalUpdate,
                      user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, _ = _ids(user)
    try:
        return goal_store.update_goal(db, company_id, goal_id, body)
    except Exception as exc:
        raise _store_error(exc) from None


@router.post("/goals/{goal_id}/confirm")
async def confirm_goal(goal_id: str, user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return goal_store.confirm_goal(db, company_id, goal_id, user_id)
    except Exception as exc:
        raise _store_error(exc) from None


@router.post("/goals/{goal_id}/blockers")
async def add_blocker(goal_id: str, body: goal_store.BlockerIn,
                      user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return goal_store.add_blocker(db, company_id, goal_id, body.text, user_id)
    except Exception as exc:
        raise _store_error(exc) from None


@router.post("/goals/{goal_id}/blockers/{index}/resolve")
async def resolve_blocker(goal_id: str, index: int, user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, _ = _ids(user)
    try:
        return goal_store.resolve_blocker(db, company_id, goal_id, index)
    except Exception as exc:
        raise _store_error(exc) from None


class RelatedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)


@router.post("/goals/related")
async def related_goals(body: RelatedIn, user: dict = Depends(_LEADERS), db=Depends(get_db)):
    """Which open goals an alert or event text relates to (for tagging)."""
    company_id, _ = _ids(user)
    try:
        goals = goal_store.list_goals(db, company_id)
    except Exception as exc:
        raise _store_error(exc) from None
    return {"related": goal_store.related_goals(body.text, goals)}


# ─── Watch items and research findings ────────────────────────────────────────

@router.get("/watch-items")
async def list_watch_items(user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, _ = _ids(user)
    try:
        return {"watch_items": watch_store.list_watch_items(db, company_id),
                "research_enabled": _research_enabled()}
    except Exception as exc:
        raise _store_error(exc) from None


@router.post("/watch-items", status_code=201)
async def create_watch_item(body: watch_store.WatchCreate, user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return watch_store.create_watch_item(db, company_id, user_id, body, created_via="web", confirm=True)
    except Exception as exc:
        raise _store_error(exc) from None


@router.patch("/watch-items/{item_id}")
async def update_watch_item(item_id: str, body: watch_store.WatchUpdate,
                            user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, _ = _ids(user)
    try:
        return watch_store.update_watch_item(db, company_id, item_id, body)
    except Exception as exc:
        raise _store_error(exc) from None


@router.post("/watch-items/{item_id}/confirm")
async def confirm_watch_item(item_id: str, user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return watch_store.confirm_watch_item(db, company_id, item_id, user_id)
    except Exception as exc:
        raise _store_error(exc) from None


@router.get("/research/findings")
async def list_findings(
    status: Optional[Literal["unverified", "confirmed", "rejected"]] = Query(None),
    user: dict = Depends(_LEADERS), db=Depends(get_db),
):
    company_id, _ = _ids(user)
    try:
        return {"findings": research.list_findings(db, company_id, status=status),
                "note": "Unverified findings are leads from outside sources, not facts. "
                        "Open the source link and confirm or reject each one."}
    except Exception as exc:
        raise _store_error(exc) from None


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["confirmed", "rejected"]
    note: str = Field(default="", max_length=1000)


@router.post("/research/findings/{finding_id}/review")
async def review_finding(finding_id: str, body: ReviewIn, user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return research.review_finding(db, company_id, finding_id, decision=body.decision,
                                       user_id=user_id or "", note=body.note)
    except Exception as exc:
        raise _store_error(exc) from None


def _research_enabled() -> bool:
    from app.config import get_settings
    return bool(getattr(get_settings(), "research_watch_enabled", False))


# ─── Health, portfolio report, what-if, bottlenecks ───────────────────────────

@router.get("/health")
async def business_health(user: dict = Depends(_LEADERS), db=Depends(get_db),
                          adapter=Depends(_optional_adapter)):
    company_id, _ = _ids(user)
    return await health.business_health(db, adapter, company_id)


@router.get("/portfolio-report")
async def latest_portfolio_report(user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, _ = _ids(user)
    try:
        return {"report": health.read_portfolio_report(db, company_id)}
    except Exception as exc:
        raise _store_error(exc) from None


@router.post("/portfolio-report/preview")
async def preview_portfolio_report(user: dict = Depends(_LEADERS), db=Depends(get_db),
                                   adapter=Depends(_optional_adapter)):
    """Build this month's report now without storing or sending it."""
    company_id, _ = _ids(user)
    company = {"id": company_id, "name": user.get("company_name") or "Your company"}
    return await health.build_portfolio_report(db, adapter, company)


@router.post("/what-if")
async def run_what_if(body: what_if.Scenario, user: dict = Depends(_LEADERS), db=Depends(get_db),
                      adapter=Depends(_optional_adapter)):
    company_id, _ = _ids(user)
    if adapter is None:
        raise HTTPException(status_code=503, detail="QuickBooks is unavailable; no scenario was calculated")
    try:
        body.target_components()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        products, warnings = await what_if.load_economics(adapter, db, company_id, today=date.today())
    except Exception:
        raise HTTPException(status_code=503, detail="Product data is unavailable; no scenario was calculated") from None
    result = what_if.run_scenario(products, body)
    return {**result, "warnings": warnings, "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "analysis_only", "actions_executed": False}


@router.get("/bottlenecks")
async def bottlenecks(user: dict = Depends(_LEADERS), db=Depends(get_db)):
    company_id, _ = _ids(user)
    return bn.find_bottlenecks(db, company_id)


# Company leadership shares these assignments. Source records are resolved
# on the server even when the caller supplies a previously listed identifier.
from app.api._desk_access import LEADERS, desk_user
from app.leadership import agent

_live_leader = desk_user(LEADERS)


from uuid import UUID
from app.leadership import assignments as monitors


def _monitor_ids(user):
    company, actor = _ids(user)
    if not actor or user.get("role") not in ("owner", "manager"):
        raise HTTPException(403, "Leadership access required")
    return company, actor


@router.get("/assignments")
def list_assignments(user: dict = Depends(_live_leader), db=Depends(get_db)):
    company, _ = _monitor_ids(user)
    try:
        return monitors.rows(db, company)
    except Exception:
        raise HTTPException(503, "Assignments unavailable") from None


@router.get("/assignment-sources/{kind}")
async def assignment_sources(kind: monitors.Kind, user: dict = Depends(_live_leader),
                             db=Depends(get_db), adapter=Depends(_optional_adapter)):
    company, _ = _monitor_ids(user)
    try:
        sources = await monitors.choices(db, company, adapter, kind)
        return [{k: v for k, v in item.items() if k != "source_context"} for item in sources]
    except Exception:
        raise HTTPException(503, "Source unavailable") from None


@router.post("/assignments", status_code=201)
async def create_assignment(body: monitors.Assignment, user: dict = Depends(_live_leader),
                            db=Depends(get_db), adapter=Depends(_optional_adapter)):
    company, actor = _monitor_ids(user)
    try:
        return await monitors.create(db, company, actor, adapter, body)
    except LookupError:
        raise HTTPException(404, "Source unavailable") from None
    except Exception as exc:
        if getattr(exc, "code", "") == "23505":
            raise HTTPException(409, "Already monitored") from None
        raise HTTPException(503, "Could not create assignment") from None


@router.patch("/assignments/{key}")
def control_assignment(key: UUID, body: monitors.Control, user: dict = Depends(_live_leader), db=Depends(get_db)):
    company, actor = _monitor_ids(user)
    try:
        updated = monitors.control(db, company, actor, str(key), body)
    except LookupError:
        raise HTTPException(404, "Assignment unavailable") from None
    except Exception:
        raise HTTPException(503, "Could not update assignment") from None
    if not updated:
        raise HTTPException(409, "Refresh this assignment")
    return {"updated": True}


@router.get("/my-preferences")
def read_preferences(user: dict = Depends(_live_leader), db=Depends(get_db)):
    return agent.preferences(db, *_monitor_ids(user))


@router.put("/my-preferences")
def remember_preferences(body: agent.Preferences, user: dict = Depends(_live_leader), db=Depends(get_db)):
    return agent.preferences(db, *_monitor_ids(user), save=body)


@router.delete("/my-preferences")
def forget_preferences(user: dict = Depends(_live_leader), db=Depends(get_db)):
    cid, actor = _monitor_ids(user)
    db.table("lola_preferences").delete().eq("company_id", cid).eq("user_id", actor).execute()
    return {"cleared": True}


class SettlementApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    confirm: Literal["record_matched_settlement"]


@router.post("/assignments/{key}/settle")
async def confirm_settlement(key: UUID, body: SettlementApproval, user: dict = Depends(_live_leader),
                             db=Depends(get_db), adapter=Depends(get_adapter)):
    from app.bill_backs import service
    from app.safety.kill_switch import KillSwitch
    cid, actor = _monitor_ids(user)
    if KillSwitch(db).state(cid).paused:
        raise HTTPException(409, "Automation paused")
    try:
        records = (db.table(monitors.TABLE).select("*").eq("company_id", cid).eq("id", str(key))
                   .eq("kind", "claim").eq("state", "active").eq("mode", "draft")
                   .eq("revision", body.revision).limit(1).execute().data)
        if not records or not records[0]["finding"].get("match"):
            raise HTTPException(409, "Refresh the assignment")
        row = records[0]
        claim = service.claim(db, cid, row["source_id"])
        match = await agent.settlement_match(db, cid, adapter, claim, service.today())
        if not match or match != row["finding"]["match"] or KillSwitch(db).state(cid).paused:
            raise HTTPException(409, "Request a new check before approving")
        result = db.rpc("confirm_lola_claim", dict(p_company=cid, p_actor=actor, p_assignment=str(key),
                        p_revision=body.revision, p_match=match)).execute().data
        if not isinstance(result, dict) or result.get("status") != "paid":
            raise HTTPException(503, "Review claim history before retrying")
        return result
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(409, "Settlement unconfirmed. Refresh and review claim history") from None
