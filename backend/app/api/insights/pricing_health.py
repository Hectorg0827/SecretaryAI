"""Monthly pricing health: margin given away, by whom, trend and top fixes.

GET /api/insights/pricing-health?month=YYYY-MM   computed now from live sources
GET /api/insights/pricing-health/latest          the stored scheduled report
Fixes are suggestions for a person; no price is changed.
"""
from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_adapter, get_db
from app.api.insights._common import advisory_response
from app.api.insights._pricing_access import get_pricing_user
from app.api.insights._pricing_sources import PricingSourceUnavailable, utc_today
from app.scheduler.pricing_health import (
    compute_pricing_health, default_report_month, latest_pricing_health_report,
)

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/pricing-health"
TAG = "Insights: pricing health"


@router.get("")
async def pricing_health(
    month: str | None = Query(None, pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$"),
    user: dict = Depends(get_pricing_user),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    today = utc_today()
    report_month = date.fromisoformat(f"{month}-01") if month else default_report_month(today)
    if report_month > today:
        raise HTTPException(status_code=422, detail="Month is in the future")
    try:
        report = await compute_pricing_health(adapter, db, user["company_id"], report_month=report_month, today=today)
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Pricing health sources unavailable")
        raise HTTPException(status_code=503, detail="Pricing sources unavailable; no report was produced") from exc
    return advisory_response({**report, "company_id": user["company_id"], "stored": False},
                             source="connected_data")


@router.get("/latest")
async def latest_pricing_health(user: dict = Depends(get_pricing_user), db=Depends(get_db)):
    try:
        row = latest_pricing_health_report(db, user["company_id"])
    except PricingSourceUnavailable as exc:
        raise HTTPException(status_code=503, detail="Stored pricing reports unavailable") from exc
    if row is None:
        return {"report": None, "message": "No monthly pricing report has been generated yet."}
    return {"report": row.get("payload"), "generated_at": row.get("generated_at"),
            "generated_by": row.get("generated_by")}
