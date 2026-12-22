"""Landed cost per case/bottle from stored records and a price builder by state.

GET /api/insights/landed-price-builder                     landed cost for every SKU
GET /api/insights/landed-price-builder/ladder?sku=&state=  FOB -> shelf ladder
GET /api/insights/landed-price-builder/state-inputs
PUT /api/insights/landed-price-builder/state-inputs/{state}   owner/manager
PUT /api/insights/landed-price-builder/sku-profiles/{sku}     owner/manager

State markups and taxes are whatever the company enters, with a source note.
Lion BI does not supply legal rates; a missing one shows as "rate needed".
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.api.insights._common import advisory_response
from app.api.insights._pricing_access import get_pricing_user
from app.api.insights._pricing_sources import (
    PricingSourceUnavailable, read_cost_records, read_sku_profiles, read_state_inputs,
)
from app.api.insights.pricing_integrity import require_editor
from app.intelligence.pricing.price_builder import FORMULAS, build_price_ladder, landed_costs, public_landed

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/landed-price-builder"
TAG = "Insights: landed cost and state price builder"

PCT = r"^[0-9]{1,3}(?:\.[0-9]{1,4})?$"
MONEY = r"^[0-9]{1,12}(?:\.[0-9]{1,6})?$"


def _landed(db, company_id: str) -> dict:
    try:
        snapshots, lines = read_cost_records(db, company_id)
        packs, _volumes, _rows = read_sku_profiles(db, company_id)
    except PricingSourceUnavailable as exc:
        raise HTTPException(status_code=503, detail="Cost records unavailable; no landed cost was produced") from exc
    return landed_costs(snapshots, lines, packs)


@router.get("")
async def landed_cost_overview(user: dict = Depends(get_pricing_user), db=Depends(get_db)):
    data = _landed(db, user["company_id"])
    items = [public_landed(v) for v in data.values()]
    return advisory_response({
        "company_id": user["company_id"], "items": items, "count": len(items),
        "cost_state": "no_recorded_cost_snapshots" if not items else "records_present",
        "accounting_reconciled": False, "price_changes_applied": False,
    }, source="connected_data")


@router.get("/ladder")
async def price_ladder(
    sku: str = Query(min_length=1, max_length=120),
    state: str = Query(pattern=r"^[A-Za-z]{2}$"),
    user: dict = Depends(get_pricing_user),
    db=Depends(get_db),
):
    data = _landed(db, user["company_id"])
    entry = data.get(sku.strip())
    if entry is None:
        raise HTTPException(status_code=404, detail="No recorded cost snapshot for this SKU")
    try:
        inputs, _rows = read_state_inputs(db, user["company_id"])
    except PricingSourceUnavailable as exc:
        raise HTTPException(status_code=503, detail="State inputs unavailable") from exc
    code = state.upper()
    ladder = build_price_ladder(entry, inputs.get(code), code)
    return advisory_response({**ladder, "landed": public_landed(entry), "formulas": FORMULAS},
                             source="connected_data")


@router.get("/state-inputs")
async def list_state_inputs(user: dict = Depends(get_pricing_user), db=Depends(get_db)):
    try:
        _parsed, rows = read_state_inputs(db, user["company_id"])
        _packs, _volumes, profiles = read_sku_profiles(db, user["company_id"])
    except PricingSourceUnavailable as exc:
        raise HTTPException(status_code=503, detail="Pricing inputs unavailable") from exc
    strip = lambda r: {k: v for k, v in r.items() if k != "company_id"}  # noqa: E731
    return {"states": [strip(r) for r in rows], "sku_profiles": [strip(r) for r in profiles],
            "rates_are_company_supplied": True}


class StateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    importer_margin_pct: str | None = Field(None, pattern=r"^[0-9]{1,2}(?:\.[0-9]{1,4})?$")
    state_excise_per_case: str | None = Field(None, pattern=MONEY)
    wholesaler_markup_pct: str | None = Field(None, pattern=PCT)
    retailer_markup_pct: str | None = Field(None, pattern=PCT)
    sales_tax_pct: str | None = Field(None, pattern=r"^[0-9]{1,2}(?:\.[0-9]{1,4})?$")
    source_note: str = Field("", max_length=300)


@router.put("/state-inputs/{state}")
async def put_state_inputs(
    body: StateInput,
    state: str = Path(pattern=r"^[A-Za-z]{2}$"),
    user: dict = Depends(require_editor),
    db=Depends(get_db),
):
    row = {**body.model_dump(), "company_id": user["company_id"], "state_code": state.upper(),
           "updated_by": user["sub"], "updated_at": datetime.now(timezone.utc).isoformat()}
    try:
        db.table("pricing_state_inputs").upsert(row, on_conflict="company_id,state_code").execute()
    except Exception as exc:
        log.warning("State inputs write failed")
        raise HTTPException(status_code=503, detail="State inputs could not be saved") from exc
    return {"saved": True, "state_code": state.upper()}


class SkuProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    bottles_per_case: int | None = Field(None, ge=1, le=1000)
    bottle_size_ml: int | None = Field(None, ge=1, le=100000)
    annual_volume_cases: str | None = Field(None, pattern=r"^[0-9]{1,12}(?:\.[0-9]{1,3})?$")


@router.put("/sku-profiles/{sku}")
async def put_sku_profile(
    body: SkuProfileInput,
    sku: str = Path(min_length=1, max_length=120),
    user: dict = Depends(require_editor),
    db=Depends(get_db),
):
    row = {**body.model_dump(), "company_id": user["company_id"], "sku": sku.strip(),
           "updated_by": user["sub"], "updated_at": datetime.now(timezone.utc).isoformat()}
    try:
        db.table("pricing_sku_profiles").upsert(row, on_conflict="company_id,sku").execute()
    except Exception as exc:
        log.warning("SKU profile write failed")
        raise HTTPException(status_code=503, detail="SKU profile could not be saved") from exc
    return {"saved": True, "sku": sku.strip()}
