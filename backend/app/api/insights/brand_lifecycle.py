"""Brand lifecycle (launch, growth, mature, decline) from QuickBooks sales history.

Monthly net cases per brand for the last ``months`` calendar months, the stage
each brand is in with the rule that decided it, and recommended actions for
that stage. Analysis only: nothing is written, ordered or sent.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_analyses import lifecycle_report
from app.api.insights._brand_data import load_brand_dataset
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission

router = APIRouter()
PREFIX = "/brand-lifecycle"
TAG = "insights: brand lifecycle"


@router.get("")
async def brand_lifecycle(
    months: int = Query(12, ge=6, le=24),
    growth_threshold_pct: int = Query(15, ge=5, le=100),
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    ds = await load_brand_dataset(adapter, db, user["company_id"], days=(months + 1) * 31, with_purchases=True)
    return advisory_response(
        lifecycle_report(ds, months=months, growth_threshold_pct=growth_threshold_pct),
        source="connected_data",
    )
