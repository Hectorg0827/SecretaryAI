"""Rep scorecards and sales reports by brand / rep / territory / state."""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_adapter, get_db
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission
from app.intelligence.sales_ops import scorecards

from ._shared import check_period, is_rep_scoped, load_sales_lines, without_margin

router = APIRouter()


@router.get("/scorecards")
async def rep_scorecards(
    start: date = Query(...), end: date = Query(...),
    reactivation_gap_days: int = Query(90, ge=30, le=365),
    user: dict = Depends(require_permission("view_own_accounts")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """Owners/managers see every rep; a sales rep sees only their own card."""
    check_period(start, end)
    lines, quality = await load_sales_lines(adapter, db, user, start, end, net=True)
    result = scorecards.rep_scorecards(
        lines, start, end, reactivation_gap_days=reactivation_gap_days,
        lookback_start=date.fromisoformat(quality["lookback_start"]),
    )
    if is_rep_scoped(user):
        result = {**result, "scorecards": without_margin(result["scorecards"]),
                  "basis": {k: v for k, v in result["basis"].items() if k != "margin"}}
        quality = {k: v for k, v in quality.items() if "cost" not in k}
    return advisory_response({**result, "quality": quality}, source="connected_data")


@router.get("/sales")
async def sales_by(
    start: date = Query(...), end: date = Query(...),
    group_by: Literal["brand", "rep", "territory", "state", "account", "item"] = Query("brand"),
    user: dict = Depends(require_permission("view_own_accounts")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    check_period(start, end)
    lines, quality = await load_sales_lines(adapter, db, user, start, end, net=True)
    try:
        result = scorecards.sales_report(lines, start, end, group_by)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if is_rep_scoped(user):
        result = {**result, "rows": without_margin(result["rows"])}
        quality = {k: v for k, v in quality.items() if "cost" not in k}
    return advisory_response({**result, "quality": quality}, source="connected_data")
