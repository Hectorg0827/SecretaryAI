"""Supplier-view brand scorecard and quarterly supplier review pack.

Depletions, distribution points gained and lost, and coverage by territory
(customer state) per brand for one calendar quarter against the quarter
before, from QuickBooks invoices. The response carries the review pack as
Markdown and CSV text so it can be downloaded and shared. Analysis only:
nothing is sent to the supplier.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_analyses import supplier_review
from app.api.insights._brand_data import (
    MAX_DAYS, last_completed_quarter, load_brand_dataset, previous_quarter, quarter_bounds,
)
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission

router = APIRouter()
PREFIX = "/supplier-brand-review"
TAG = "insights: supplier brand review"


@router.get("")
async def supplier_brand_review(
    year: Optional[int] = Query(None, ge=2000, le=2100),
    quarter: Optional[int] = Query(None, ge=1, le=4),
    supplier: Optional[str] = Query(None, min_length=1, max_length=120),
    brand: Optional[str] = Query(None, min_length=1, max_length=80),
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    today = date.today()
    if (year is None) != (quarter is None):
        raise HTTPException(status_code=422, detail="Give both year and quarter, or neither")
    if year is None:
        year, quarter = last_completed_quarter(today)
    start, _ = quarter_bounds(year, quarter)
    pstart, _ = quarter_bounds(*previous_quarter(year, quarter))
    if start > today:
        raise HTTPException(status_code=422, detail="That quarter has not started yet")
    days = (today - pstart).days + 1
    if days > MAX_DAYS:
        raise HTTPException(status_code=422, detail="That quarter is too far back to review")
    ds = await load_brand_dataset(adapter, db, user["company_id"], days=days, today=today)
    return advisory_response(
        supplier_review(ds, year=year, quarter=quarter, supplier=supplier, brand=brand),
        source="connected_data",
    )
