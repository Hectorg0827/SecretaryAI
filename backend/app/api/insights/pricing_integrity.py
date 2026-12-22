"""Pricing integrity: invoice line prices vs. the approved price book and deals.

GET  /api/insights/pricing-integrity             analysis (read-only)
GET  /api/insights/pricing-integrity/settings    company interpretation rules
PUT  /api/insights/pricing-integrity/settings    owner/manager only
GET  /api/insights/pricing-integrity/special-prices
POST /api/insights/pricing-integrity/special-prices            record a deal
POST /api/insights/pricing-integrity/special-prices/{id}/end   end a deal

Special-price records and settings are internal Lion BI records. Nothing is
written to QuickBooks or sent to a customer, and no price changes.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.api.insights._common import advisory_response
from app.api.insights._pricing_access import get_pricing_user
from app.api.insights._pricing_sources import (
    SPECIAL_FIELDS, PricingSourceUnavailable, can_edit_pricing_inputs, read_settings,
    read_special_rows, run_integrity, utc_today,
)
from app.intelligence.pricing.integrity import summarize

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/pricing-integrity"
TAG = "Insights: pricing integrity"

MONEY = r"^[0-9]{1,12}(?:\.[0-9]{1,6})?$"
PERCENT = r"^[0-9]{1,2}(?:\.[0-9]{1,4})?$"


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(status_code=503, detail="Pricing sources unavailable; no pricing check was produced")


def require_editor(user: dict = Depends(get_pricing_user)) -> dict:
    if not can_edit_pricing_inputs(user):
        raise HTTPException(status_code=403, detail="Only owners and managers can change pricing inputs")
    return user


@router.get("")
async def pricing_integrity(
    days: int = Query(90, ge=1, le=400),
    user: dict = Depends(get_pricing_user),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    company_id = user["company_id"]
    try:
        result = await run_integrity(adapter, db, company_id, days=days, today=utc_today())
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Pricing integrity sources unavailable")
        raise _unavailable(exc) from exc
    summary = summarize(result)
    return advisory_response({
        "company_id": company_id, "days": days, **summary,
        "source_system": "quickbooks_invoices_and_lion_bi_price_book",
        "accounting_reconciled": False, "price_changes_applied": False,
    }, source="connected_data")


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    invoice_quantity_unit: str = Field(pattern=r"^(case|bottle)$")
    invoice_currency: str = Field(pattern=r"^[A-Z]{3}$")
    under_price_tolerance_pct: str = Field("0.5", pattern=PERCENT)
    stale_deal_days: int = Field(180, ge=1, le=3660)
    default_market_code: str = Field("", max_length=60)
    default_channel: str = Field("", pattern=r"^(|distributor|retail|on_premise|direct|other)$")


@router.get("/settings")
async def get_settings_view(user: dict = Depends(get_pricing_user), db=Depends(get_db)):
    try:
        settings, row = read_settings(db, user["company_id"])
    except PricingSourceUnavailable as exc:
        raise _unavailable(exc) from exc
    return {
        "configured": row is not None and not settings.missing(),
        "missing": settings.missing(),
        "settings": {
            "invoice_quantity_unit": settings.invoice_quantity_unit,
            "invoice_currency": settings.invoice_currency,
            "under_price_tolerance_pct": str(settings.under_price_tolerance_pct),
            "stale_deal_days": settings.stale_deal_days,
            "default_market_code": settings.default_market_code,
            "default_channel": settings.default_channel,
        },
        "can_edit": can_edit_pricing_inputs(user),
    }


@router.put("/settings")
async def put_settings(body: SettingsInput, user: dict = Depends(require_editor), db=Depends(get_db)):
    row = {**body.model_dump(), "company_id": user["company_id"], "updated_by": user["sub"],
           "updated_at": datetime.now(timezone.utc).isoformat()}
    try:
        db.table("pricing_integrity_settings").upsert(row, on_conflict="company_id").execute()
    except Exception as exc:
        log.warning("Pricing settings write failed")
        raise HTTPException(status_code=503, detail="Pricing settings could not be saved") from exc
    return {"saved": True, "settings": body.model_dump()}


class SpecialInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    customer_ref: str = Field(min_length=1, max_length=120)
    customer_name: str = Field("", max_length=200)
    sku: str = Field(min_length=1, max_length=120)
    currency: str = Field("USD", pattern=r"^[A-Z]{3}$")
    special_price_per_case: str = Field(pattern=MONEY)
    starts_on: date = Field(strict=False)
    ends_on: date | None = Field(None, strict=False)
    sales_rep: str = Field("", max_length=80)
    reason: str = Field("", max_length=500)
    evidence_ref: str = Field("", max_length=160)


@router.get("/special-prices")
async def list_special_prices(user: dict = Depends(get_pricing_user), db=Depends(get_db)):
    try:
        rows = read_special_rows(db, user["company_id"])
    except PricingSourceUnavailable as exc:
        raise _unavailable(exc) from exc
    columns = set(SPECIAL_FIELDS.split(",")) - {"company_id"}
    items = [{k: v for k, v in r.items() if k in columns} for r in rows]
    items.sort(key=lambda r: (str(r.get("status")), str(r.get("starts_on"))), reverse=False)
    return {"items": items, "count": len(items), "can_edit": can_edit_pricing_inputs(user)}


@router.post("/special-prices", status_code=201)
async def create_special_price(body: SpecialInput, user: dict = Depends(require_editor), db=Depends(get_db)):
    if body.ends_on is not None and body.ends_on < body.starts_on:
        raise HTTPException(status_code=422, detail="End date is before the start date")
    row = {
        **body.model_dump(mode="json"), "company_id": user["company_id"], "status": "active",
        "created_by": user["sub"],
    }
    try:
        created = db.table("pricing_special_prices").insert(row).execute().data
    except Exception as exc:
        log.warning("Special price write failed")
        raise HTTPException(status_code=503, detail="Special price could not be saved") from exc
    if not isinstance(created, list) or len(created) != 1 or str(created[0].get("company_id")) != str(user["company_id"]):
        raise HTTPException(status_code=503, detail="Special price save was not confirmed")
    return {"saved": True, "id": created[0].get("id")}


@router.post("/special-prices/{special_id}/end")
async def end_special_price(special_id: UUID, user: dict = Depends(require_editor), db=Depends(get_db)):
    now = datetime.now(timezone.utc).isoformat()
    try:
        updated = (
            db.table("pricing_special_prices")
            .update({"status": "ended", "ended_at": now, "ended_by": user["sub"]})
            .eq("company_id", user["company_id"]).eq("id", str(special_id)).eq("status", "active")
            .execute().data
        )
    except Exception as exc:
        log.warning("Special price end failed")
        raise HTTPException(status_code=503, detail="Special price could not be ended") from exc
    if not isinstance(updated, list) or len(updated) != 1:
        raise HTTPException(status_code=404, detail="Active special price not found")
    return {"ended": True, "id": str(special_id), "ended_at": now}
