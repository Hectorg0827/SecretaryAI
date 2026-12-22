"""Portfolio health: active vs dead SKUs, range gaps and supplier dependence.

From the last 365 days of QuickBooks invoices, the merged inventory and
QuickBooks purchase orders (which supplier each product comes from and the
purchase spend per supplier). Analysis only: nothing is discontinued.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_analyses import portfolio_health
from app.api.insights._brand_data import load_brand_dataset
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission

router = APIRouter()
PREFIX = "/portfolio-health"
TAG = "insights: portfolio health"
WINDOW_DAYS = 365


@router.get("")
async def portfolio_health_view(
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    ds = await load_brand_dataset(adapter, db, user["company_id"], days=WINDOW_DAYS)
    return advisory_response(portfolio_health(ds, window_days=WINDOW_DAYS), source="connected_data")
