"""Supplier scorecards from real purchase-order and receiving history.

On-time (against the lead time the supplier promised, set with PUT
/profiles), fill rate, receiving quality (damaged + quarantined share),
lead-time speed and consistency, and unit-cost changes on QuickBooks
purchase orders. Responsiveness to emails or quotes is not recorded in any
connected system, so it is not scored. Analysis only.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_data import load_brand_dataset, num
from app.api.insights._common import advisory_response, read_source
from app.api.insights._supplier_ledger import read_supplier_histories
from app.auth.rbac import require_permission
from app.intelligence.brands.supplier_performance import supplier_performance

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/supplier-scorecards"
TAG = "insights: supplier scorecards"
EDITORS = {"owner", "manager"}


async def _ledger(db, company_id, po_lines):
    return read_supplier_histories(db, company_id, po_lines)


async def build_scorecards(adapter, db, company_id: str) -> dict:
    ds = await load_brand_dataset(adapter, db, company_id, days=730)
    histories, skipped = await read_source(_ledger(db, company_id, ds.po_lines), source_name="Purchasing records")
    cards = []
    for history in histories.values():
        result = supplier_performance(company_id, history)
        cards.append({
            "supplier": result["supplier"], "purchase_orders": result["purchase_orders"],
            "promised_lead_days": result["promised_lead_days"], "price_increases": result["price_increases"],
            "gaps": result["gaps"],
            "on_time_pct": num(result["on_time_pct"], 1), "fill_rate_pct": num(result["fill_rate_pct"], 1),
            "damage_rate_pct": num(result["damage_rate_pct"], 1),
            "composite_score": num(result["composite_score"], 1),
            "median_lead_days": num(result["median_lead_days"], 1),
            "lead_time_spread_days": num(result["lead_time_spread_days"], 1),
            "price_changes": [{**c, "first_date": c["first_date"].isoformat(),
                               "latest_date": c["latest_date"].isoformat(),
                               "first_cost": num(c["first_cost"], 4), "latest_cost": num(c["latest_cost"], 4),
                               "change_pct": num(c["change_pct"], 1)} for c in result["price_changes"][:25]],
            "brands": sorted({ds.brand_of[i] for i, s in ds.supplier_of.items()
                              if s.casefold() == history.supplier.casefold() and i in ds.brand_of}),
        })
    cards.sort(key=lambda c: (c["composite_score"] is None, -(c["composite_score"] or 0), c["supplier"]))
    basis = ds.basis()
    basis["purchasing_rows_skipped"] = skipped
    basis["not_scored"] = ["responsiveness"]
    return {"suppliers": cards, "basis": basis}


@router.get("")
async def supplier_scorecards(
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    return advisory_response(await build_scorecards(adapter, db, user["company_id"]), source="connected_data")


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier_ref: str = Field(min_length=1, max_length=120)
    promised_lead_days: Optional[int] = Field(None, ge=1, le=365)


@router.put("/profiles")
async def set_supplier_profile(
    body: ProfileUpdate,
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    """Set (or clear) the lead time a supplier promised. Owner/manager only."""
    if user.get("role") not in EDITORS:
        raise HTTPException(status_code=403, detail="Only an owner or manager can edit supplier terms")
    supplier = " ".join(body.supplier_ref.split())
    if not supplier or not supplier.isprintable():
        raise HTTPException(status_code=422, detail="Supplier name is required")
    company_id = user["company_id"]
    try:
        written = db.table("supplier_profiles").upsert({
            "company_id": company_id, "supplier_ref": supplier, "promised_lead_days": body.promised_lead_days,
            "updated_by": user.get("sub"), "updated_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="company_id,supplier_ref").execute()
    except Exception:
        log.warning("Supplier profile write unavailable")
        raise HTTPException(status_code=503, detail="Supplier terms could not be saved; nothing changed") from None
    rows = getattr(written, "data", None)
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise HTTPException(status_code=503, detail="Supplier terms save was not confirmed")
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=company_id, event_type="supplier_profile_set",
                          actor_id=user.get("sub"), metadata={"supplier_ref": supplier,
                                                              "promised_lead_days": body.promised_lead_days})
    except Exception:
        log.warning("Supplier profile audit unavailable")
    return {"supplier_ref": supplier, "promised_lead_days": body.promised_lead_days}
