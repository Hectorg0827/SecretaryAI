"""Brand cannibalization: brands taking sales from each other in the same accounts.

Compares the last ``weeks`` with the equal period before, account by account,
and flags a pair only when the losing brand fell clearly more in accounts
where the other brand grew than in its other accounts. Deterministic and
analysis only.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_analyses import cannibalization_report
from app.api.insights._brand_data import load_brand_dataset
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission

router = APIRouter()
PREFIX = "/brand-cannibalization"
TAG = "insights: brand cannibalization"


@router.get("")
async def brand_cannibalization(
    weeks: int = Query(13, ge=4, le=52),
    min_shared_accounts: int = Query(3, ge=1, le=100),
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    ds = await load_brand_dataset(adapter, db, user["company_id"], days=weeks * 14, with_purchases=False)
    return advisory_response(
        cannibalization_report(ds, weeks=weeks, min_shared_accounts=min_shared_accounts),
        source="connected_data",
    )
