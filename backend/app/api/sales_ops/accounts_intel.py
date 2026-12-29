"""Account intelligence: explain drops, win-back/upsell ideas, dormant alerts
and drafted follow-ups. Sales reps see only their own accounts."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission
from app.intelligence.sales_ops import account_intel as engine

from app.utils.company_date import company_today

from ._shared import enqueue_customer_draft, load_sales_lines

router = APIRouter()
WINDOW = 90


async def _lines(adapter, db, user):
    today = company_today(db, user["company_id"])
    # load_sales_lines adds a 365-day lookback before start.
    return await load_sales_lines(adapter, db, user, today - timedelta(days=2 * WINDOW), today)


def _require_account(lines, account_id: str):
    if not any(l.account_id == account_id for l in lines):
        raise HTTPException(404, "Account not found in your sales history")


@router.get("/dormant")
async def dormant(user: dict = Depends(require_permission("view_own_accounts")),
                  adapter=Depends(get_adapter), db=Depends(get_db)):
    lines, quality = await _lines(adapter, db, user)
    return advisory_response({"dormant": engine.dormant_accounts(lines, company_today(db, user["company_id"])),
                              "quality": quality}, source="connected_data")


@router.get("/{account_id}/explain")
async def explain(account_id: str, window_days: int = Query(WINDOW, ge=30, le=180),
                  user: dict = Depends(require_permission("view_own_accounts")),
                  adapter=Depends(get_adapter), db=Depends(get_db)):
    lines, quality = await _lines(adapter, db, user)
    _require_account(lines, account_id)
    today = company_today(db, user["company_id"])
    return advisory_response({
        "explanation": engine.explain_account(lines, account_id, today, window_days),
        "suggestions": engine.suggestions(lines, account_id, today, window_days),
        "quality": quality,
    }, source="connected_data")


class FollowUpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_email: str = Field(min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@router.post("/{account_id}/follow-up-draft")
async def follow_up(account_id: str, body: FollowUpIn,
                    user: dict = Depends(require_permission("view_own_accounts")),
                    adapter=Depends(get_adapter), db=Depends(get_db)):
    """Draft a check-in email for a dormant account. It waits for approval."""
    lines, _ = await _lines(adapter, db, user)
    _require_account(lines, account_id)
    mine = sorted((l for l in lines if l.account_id == account_id), key=lambda l: l.day)
    brands = [b["brand"] for b in engine.suggestions(lines, account_id, company_today(db, user["company_id"]))["win_back"]]
    draft = engine.draft_follow_up(mine[-1].account_name, mine[-1].day.isoformat(), brands)
    queued = await enqueue_customer_draft(db, user, to=body.to_email, subject=draft["subject"],
                                          body=draft["body"],
                                          context={"kind": "dormant_follow_up", "account_ref": account_id})
    return {"draft": draft, **queued, "sent": False}
