"""Sales contests: define, live leaderboard, payout proposals and approval.

Approved payout records are internal records of what was earned. Nothing here
moves money or writes to QuickBooks or payroll.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission
from app.intelligence.sales_ops import contests as engine

from app.utils.company_date import company_today

from ._shared import db_rows, first_row, is_rep_scoped, load_sales_lines, rows, subtract_returns

log = logging.getLogger(__name__)
router = APIRouter()


class ContestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    metric: str
    period_start: date
    period_end: date
    participant_user_ids: list[str] = Field(min_length=1, max_length=100)
    brands: list[str] = Field(default_factory=list, max_length=50)
    payout_rule: dict


def _contest(db, company_id: str, contest_id: str) -> dict:
    row = None
    try:
        row = first_row(db.table("sales_contests").select("*").eq("company_id", company_id)
                        .eq("id", contest_id).execute())
    except Exception as exc:
        raise HTTPException(503, "Contest could not be read") from exc
    if not row:
        raise HTTPException(404, "Contest not found")
    return row


@router.post("")
async def create_contest(body: ContestIn, user: dict = Depends(require_permission("approve_actions")),
                         db=Depends(get_db)):
    company_id = user["company_id"]
    members = {str(u["id"]) for u in db_rows(
        lambda: db.table("users").select("id").eq("company_id", company_id).execute(), "Team members")}
    unknown = [u for u in body.participant_user_ids if u not in members]
    if unknown:
        raise HTTPException(422, "Every participant must be a user in your company")
    contest = engine.Contest(
        name=body.name.strip(), metric=body.metric, start=body.period_start, end=body.period_end,
        participants=[f"user:{u}" for u in body.participant_user_ids],
        brands=[b.strip() for b in body.brands if b.strip()], payout_rule=body.payout_rule,
    )
    try:
        engine.validate_contest(contest)
    except engine.ContestError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        written = rows(db.table("sales_contests").insert({
            "company_id": company_id, "name": contest.name, "metric": contest.metric,
            "period_start": contest.start.isoformat(), "period_end": contest.end.isoformat(),
            "brands": contest.brands, "participants": contest.participants,
            "payout_rule": contest.payout_rule, "created_by": user.get("sub"),
        }).execute())
    except Exception as exc:
        raise HTTPException(503, "Contest could not be saved") from exc
    if len(written) != 1 or written[0].get("company_id") != company_id:
        raise HTTPException(503, "Contest save was not confirmed")
    return written[0]


@router.get("")
async def list_contests(user: dict = Depends(require_permission("view_own_accounts")), db=Depends(get_db)):
    found = db_rows(lambda: db.table("sales_contests").select("*").eq("company_id", user["company_id"])
                    .order("period_end", desc=True).execute(), "Contests")
    if is_rep_scoped(user):
        me = f"user:{user.get('sub')}"
        found = [c for c in found if me in (c.get("participants") or [])]
    return {"contests": found}


async def _net_of_returns(adapter, contest, lines: list, end: date) -> list:
    """Returns lower money and case totals. They never change who was sold to."""
    if contest.metric not in ("revenue", "cases", "gross_margin"):
        return lines
    return await subtract_returns(adapter, lines, contest.start, end)


@router.get("/{contest_id}/leaderboard")
async def contest_leaderboard(contest_id: str, user: dict = Depends(require_permission("view_own_accounts")),
                              adapter=Depends(get_adapter), db=Depends(get_db)):
    row = _contest(db, user["company_id"], contest_id)
    contest = engine.contest_from_row(row)
    me = f"user:{user.get('sub')}"
    if is_rep_scoped(user) and me not in contest.participants:
        raise HTTPException(404, "Contest not found")
    end = min(contest.end, company_today(db, user["company_id"]))
    if end < contest.start:
        return {"contest": row, "rows": [], "status": "not_started"}
    # Leaderboards compare reps, so they read all reps' lines; a rep then sees
    # only their own name, others are anonymised.
    reader = {**user, "role": "manager"} if is_rep_scoped(user) else user
    lines, quality = await load_sales_lines(adapter, db, reader, contest.start, end)
    board = engine.leaderboard(contest, await _net_of_returns(adapter, contest, lines, end))
    if is_rep_scoped(user):
        for r in board["rows"]:
            if r["rep_key"] != me:
                r["rep_key"], r["rep_label"] = "", f"Rep ranked {r['rank']}"
            if contest.metric == "gross_margin":
                r["value"] = None  # the place in the contest is theirs to see, the margin is not
        quality = {}
    return advisory_response({"contest": row, **board, "as_of": end.isoformat(), "quality": quality},
                             source="connected_data")


@router.post("/{contest_id}/payouts/propose")
async def propose_payouts(contest_id: str, user: dict = Depends(require_permission("approve_actions")),
                          adapter=Depends(get_adapter), db=Depends(get_db)):
    company_id = user["company_id"]
    row = _contest(db, company_id, contest_id)
    contest = engine.contest_from_row(row)
    if contest.end >= company_today(db, company_id):
        raise HTTPException(409, "Payouts can be proposed only after the contest ends")
    existing = db_rows(lambda: db.table("sales_contest_payouts").select("id,status")
                       .eq("company_id", company_id).eq("contest_id", contest_id).execute(), "Payouts")
    if any(p.get("status") != "rejected" for p in existing):
        raise HTTPException(409, "Payouts for this contest already exist")
    lines, _ = await load_sales_lines(adapter, db, user, contest.start, contest.end)
    lines = await _net_of_returns(adapter, contest, lines, contest.end)
    result = engine.calculate_payouts(contest, engine.leaderboard(contest, lines))
    if result["status"] != "proposed":
        raise HTTPException(409, result["reason"])
    records = [{
        "company_id": company_id, "contest_id": contest_id, "participant": p["rep_key"],
        "amount": p["amount"], "metric_value": p["metric_value"], "basis": p["basis"],
        "status": "pending_approval", "requested_by": user.get("sub"),
    } for p in result["payouts"] if Decimal(p["amount"]) > 0]
    if not records:
        return {"status": "no_payouts_earned", "payouts": result["payouts"], "total": "0.00"}
    try:
        written = rows(db.table("sales_contest_payouts").upsert(
            records, on_conflict="company_id,contest_id,participant").execute())
    except Exception as exc:
        raise HTTPException(503, "Payout proposals could not be saved") from exc
    if len(written) != len(records):
        raise HTTPException(503, "Payout save was not confirmed")
    return {"status": "pending_approval", "payouts": written, "total": result["total"],
            "note": "A different manager or owner must approve each payout record."}


@router.get("/{contest_id}/payouts")
async def list_payouts(contest_id: str, user: dict = Depends(require_permission("approve_actions")),
                       db=Depends(get_db)):
    _contest(db, user["company_id"], contest_id)
    return {"payouts": db_rows(lambda: db.table("sales_contest_payouts").select("*")
                               .eq("company_id", user["company_id"]).eq("contest_id", contest_id)
                               .execute(), "Payouts")}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]


@router.post("/{contest_id}/payouts/{payout_id}/decision")
async def decide_payout(contest_id: str, payout_id: str, body: Decision,
                        user: dict = Depends(require_permission("approve_actions")), db=Depends(get_db)):
    company_id = user["company_id"]
    payout = None
    try:
        payout = first_row(db.table("sales_contest_payouts").select("*").eq("company_id", company_id)
                           .eq("contest_id", contest_id).eq("id", payout_id).execute())
    except Exception as exc:
        raise HTTPException(503, "Payout could not be read") from exc
    if not payout:
        raise HTTPException(404, "Payout not found")
    if payout.get("status") != "pending_approval":
        raise HTTPException(409, "Payout was already decided")
    if str(payout.get("requested_by")) == str(user.get("sub")):
        raise HTTPException(403, "The person who proposed a payout cannot approve it")
    if body.decision == "approve":
        from app.domain.contracts import ActionClass, ActionProposal
        from app.domain.policy import PolicyEngine, PolicySourceUnavailable
        proposal = ActionProposal(
            action_type="approve_contest_payout", action_class=ActionClass.COMMIT,
            description="Approve a sales contest payout record", company_id=company_id,
            requested_by=str(user.get("sub")), entity_type="sales_contest_payout", entity_id=payout_id,
            amount=Decimal(str(payout.get("amount"))),
        )
        try:
            decision = await PolicyEngine(company_id=company_id, db=db).evaluate(proposal)
        except PolicySourceUnavailable as exc:
            raise HTTPException(503, "Approval policy unavailable; nothing changed") from exc
        if decision.effect == "deny":
            raise HTTPException(403, f"Denied by company policy: {decision.rule_name or 'rule'}")
    new_status = "approved" if body.decision == "approve" else "rejected"
    try:
        written = rows(db.table("sales_contest_payouts").update({
            "status": new_status, "approved_by": user.get("sub"),
            "decided_at": datetime.now(timezone.utc).isoformat(),
        }).eq("company_id", company_id).eq("id", payout_id).eq("status", "pending_approval").execute())
    except Exception as exc:
        raise HTTPException(503, "Decision could not be saved") from exc
    if len(written) != 1 or written[0].get("status") != new_status:
        raise HTTPException(409, "Payout changed while you were deciding; reload")
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=company_id, event_type=f"contest_payout_{new_status}",
                          actor_id=user.get("sub"), action_class="commit", approved_by=user.get("sub"),
                          metadata={"payout_id": payout_id, "contest_id": contest_id,
                                    "amount": str(payout.get("amount"))})
    except Exception:
        log.warning("Contest payout audit unavailable")
    return written[0]
