"""Promotions and depletion allowances, tracked against QuickBooks results.

POST records a promotion (owner/manager; an internal, reversible record that
sends nothing). GET lists recorded promotions with their measured results:
lift against an equal-length baseline before the promotion, any dip after
it, incremental gross profit, the distributor's cost and ROI. POST
/{id}/cancel marks one cancelled; records are never deleted.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_analyses import promotion_report
from app.api.insights._brand_data import MAX_DAYS, load_brand_dataset
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/brand-promotions"
TAG = "insights: brand promotions"
EDITORS = {"owner", "manager"}
COLUMNS = ("id,company_id,name,brand,item_ids,kind,start_date,end_date,allowance_per_case,fixed_cost,"
           "supplier_funded,supplier_ref,notes,status,created_at")
_Money = Annotated[float, Field(ge=0, le=10_000_000, allow_inf_nan=False)]


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    return cleaned or None


class PromotionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    brand: Optional[str] = Field(None, max_length=80)
    item_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=200)
    kind: Literal["price_discount", "depletion_allowance", "display", "sampling", "advertising", "other"]
    start_date: date
    end_date: date
    allowance_per_case: _Money = 0.0
    fixed_cost: _Money = 0.0
    supplier_funded: bool = False
    supplier_ref: Optional[str] = Field(None, max_length=120)
    notes: Optional[str] = Field(None, max_length=1000)

    _names = field_validator("name", "brand", "supplier_ref")(lambda cls, v: _clean(v))

    @model_validator(mode="after")
    def _check(self):
        if not self.name:
            raise ValueError("Name is required")
        if self.end_date < self.start_date or (self.end_date - self.start_date).days > 366:
            raise ValueError("End date must be on or after the start, within a year")
        if not self.brand and not self.item_ids:
            raise ValueError("Choose a brand or at least one product")
        return self


def _rows(result) -> list[dict]:
    data = getattr(result, "data", None)
    if not isinstance(data, list):
        raise ValueError("Promotion query returned no rows")
    return [row for row in data if isinstance(row, dict)]


@router.get("")
async def list_promotions(
    include_cancelled: bool = Query(False),
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    company_id = user["company_id"]
    try:
        promos = _rows(db.table("brand_promotions").select(COLUMNS).eq("company_id", company_id)
                       .order("start_date", desc=True).limit(100).execute())
    except Exception:
        log.warning("Promotion records unavailable")
        raise HTTPException(status_code=503, detail="Promotion records are unavailable; no analysis was produced") from None
    promos = [p for p in promos if p.get("company_id") == company_id
              and (include_cancelled or p.get("status") != "cancelled")]
    today = date.today()
    results = []
    if promos:
        earliest = min(date.fromisoformat(str(p["start_date"])) - (
            date.fromisoformat(str(p["end_date"])) - date.fromisoformat(str(p["start_date"])) + timedelta(days=1))
            for p in promos)
        days = min(max((today - earliest).days + 1, 1), MAX_DAYS)
        ds = await load_brand_dataset(adapter, db, company_id, days=days, today=today, with_purchases=False)
        for promo in promos:
            try:
                report = promotion_report(ds, promo)
            except (ValueError, TypeError, KeyError):
                log.warning("Promotion result skipped")
                continue
            report.update({"status": promo.get("status"), "supplier_funded": bool(promo.get("supplier_funded")),
                           "supplier_ref": promo.get("supplier_ref"), "notes": promo.get("notes")})
            results.append(report)
        basis = ds.basis()
    else:
        basis = None
    return advisory_response({"promotions": results, "basis": basis}, source="connected_data")


@router.post("")
async def create_promotion(
    body: PromotionIn,
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    if user.get("role") not in EDITORS:
        raise HTTPException(status_code=403, detail="Only an owner or manager can record promotions")
    company_id = user["company_id"]
    record = {
        "company_id": company_id, "name": body.name, "brand": body.brand,
        "item_ids": sorted({i.strip() for i in body.item_ids if i.strip()}), "kind": body.kind,
        "start_date": body.start_date.isoformat(), "end_date": body.end_date.isoformat(),
        "allowance_per_case": str(body.allowance_per_case), "fixed_cost": str(body.fixed_cost),
        "supplier_funded": body.supplier_funded, "supplier_ref": body.supplier_ref,
        "notes": body.notes, "created_by": user.get("sub"),
    }
    try:
        rows = _rows(db.table("brand_promotions").insert(record).execute())
    except Exception:
        log.warning("Promotion write unavailable")
        raise HTTPException(status_code=503, detail="Promotion could not be saved; nothing changed") from None
    if len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise HTTPException(status_code=503, detail="Promotion save was not confirmed")
    _audit(db, company_id, user, "brand_promotion_created", rows[0].get("id"))
    return {"id": rows[0].get("id"), "saved": True}


@router.post("/{promotion_id}/cancel")
async def cancel_promotion(
    promotion_id: UUID,
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    if user.get("role") not in EDITORS:
        raise HTTPException(status_code=403, detail="Only an owner or manager can cancel promotions")
    company_id = user["company_id"]
    try:
        rows = _rows(db.table("brand_promotions")
                     .update({"status": "cancelled", "updated_at": datetime.now(timezone.utc).isoformat()})
                     .eq("company_id", company_id).eq("id", str(promotion_id)).execute())
    except Exception:
        log.warning("Promotion cancel unavailable")
        raise HTTPException(status_code=503, detail="Promotion could not be cancelled; nothing changed") from None
    if not rows:
        raise HTTPException(status_code=404, detail="Promotion not found")
    if len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise HTTPException(status_code=503, detail="Cancellation was not confirmed")
    _audit(db, company_id, user, "brand_promotion_cancelled", str(promotion_id))
    return {"id": str(promotion_id), "status": "cancelled"}


def _audit(db, company_id: str, user: dict, event: str, record_id) -> None:
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=company_id, event_type=event, actor_id=user.get("sub"),
                          metadata={"promotion_id": str(record_id)})
    except Exception:
        log.warning("Promotion audit unavailable")
