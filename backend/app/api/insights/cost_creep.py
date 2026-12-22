"""Cost creep across shipments, from stored cost records (Logistics switch not required).

GET /api/insights/cost-creep?window=3&threshold_pct=5
"""
from __future__ import annotations

import logging
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_db
from app.api.insights._common import advisory_response
from app.api.insights._pricing_access import get_pricing_user
from app.api.insights._pricing_sources import utc_today
from app.scheduler.pricing_health import compute_cost_creep

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/cost-creep"
TAG = "Insights: cost creep"


@router.get("")
async def cost_creep(
    window: int = Query(3, ge=2, le=12),
    threshold_pct: str = Query("5", pattern=r"^[0-9]{1,2}(?:\.[0-9]{1,2})?$"),
    user: dict = Depends(get_pricing_user),
    db=Depends(get_db),
):
    try:
        result = compute_cost_creep(db, user["company_id"], today=utc_today(), window=window,
                                    threshold_pct=Decimal(threshold_pct))
    except Exception as exc:
        log.warning("Cost creep sources unavailable")
        raise HTTPException(status_code=503, detail="Cost records unavailable; no trend was produced") from exc
    return advisory_response({**result, "company_id": user["company_id"],
                              "price_changes_applied": False}, source="connected_data")
