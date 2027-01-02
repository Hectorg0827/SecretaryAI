"""Year-over-year sales report: by customer, brand, rep or product.

The UI receives compact per-line facts for the chosen period and the same
period last year, then groups and filters them in the browser so changing a
filter never re-reads QuickBooks. Brand = owner/manager override, else the
QuickBooks parent item / category. Rep = see app.intelligence.rep_credit. Analysis only: nothing is written to QuickBooks.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.deps import get_adapter, get_db
from app.api.insights._common import advisory_response, read_source
from app.auth.rbac import require_permission
from app.config import get_settings
from app.intelligence.rep_credit import RepCredit, load_rep_credit
from app.intelligence.sales_report import (
    build_sales_facts, prior_period, validate_period,
)

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/sales-report"
TAG = "insights: sales report"

CACHE_SECONDS = 300
_BRAND_EDITORS = frozenset({"owner", "manager"})


# ── small Redis cache (fail-open: a cache outage only costs speed) ─────────────

def _cache_key(company_id: str, start: date, end: date, credit: RepCredit) -> str:
    tenant = hashlib.sha256(company_id.encode("utf-8")).hexdigest()
    reps = hashlib.sha256(credit.stamp().encode("utf-8")).hexdigest()[:16]
    return f"lionbi:sales-report:v4:{tenant}:{start.isoformat()}:{end.isoformat()}:{reps}"


def _redis():
    import redis
    return redis.from_url(
        get_settings().redis_url, decode_responses=True,
        socket_connect_timeout=1, socket_timeout=1,
    )


def _cache_get(key: str) -> Optional[dict]:
    try:
        raw = _redis().get(key)
        return json.loads(raw) if raw else None
    except Exception:
        log.warning("Sales report cache read unavailable")
        return None


def _cache_set(key: str, value: dict) -> None:
    try:
        _redis().setex(key, CACHE_SECONDS, json.dumps(value, separators=(",", ":")))
    except Exception:
        log.warning("Sales report cache write unavailable")


# ── brand overrides ────────────────────────────────────────────────────────────

def _load_brand_overrides(db, company_id: str) -> tuple[dict[str, str | None], bool]:
    """(item_id -> brand, available). Unavailable storage never blocks the report."""
    try:
        rows = (
            db.table("product_brand_overrides")
            .select("item_id,brand")
            .eq("company_id", company_id)
            .execute()
            .data
        )
    except Exception:
        log.warning("Brand overrides unavailable")
        return {}, False
    if not isinstance(rows, list):
        return {}, False
    return {
        str(r["item_id"]): r.get("brand")
        for r in rows if isinstance(r, dict) and r.get("item_id")
    }, True


def _apply_brands(result: dict, overrides: dict[str, str | None]) -> dict:
    counts = {"override": 0, "quickbooks": 0, "none": 0}
    products = []
    for product in result["products"]:
        if product["brand_source"] == "other":
            products.append(product)
            continue
        override = overrides.get(product["id"])
        auto = product.get("auto_brand")
        if override:
            brand, source = override, "override"
        elif auto:
            brand, source = auto, "quickbooks"
        else:
            brand, source = "", "none"
        counts[source] += 1
        products.append({**product, "brand": brand, "brand_source": source})
    quality = {**result["quality"], "products_brand_source": counts}
    return {**result, "products": products, "quality": quality}


# ── endpoints ──────────────────────────────────────────────────────────────────

@router.get("")
async def sales_report(
    start: date = Query(...),
    end: date = Query(...),
    refresh: bool = Query(False),
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    """Facts for [start, end] and the same dates one year earlier."""
    try:
        validate_period(start, end, today=date.today())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    company_id = user["company_id"]
    try:
        credit = await run_in_threadpool(load_rep_credit, db, company_id)
    except Exception:
        log.warning("Rep assignments unavailable")
        raise HTTPException(503, "Sales rep assignments could not be read; no report was produced") from None
    key = _cache_key(company_id, start, end, credit)
    cached = None if refresh else _cache_get(key)
    if cached is None:
        prior = prior_period(start, end)
        inputs = await read_source(
            adapter.get_sales_report_inputs(current=(start, end), prior=prior),
            source_name="QuickBooks sales history",
        )
        try:
            cached = build_sales_facts(
                **{key: inputs[key] for key in (
                    "current_invoices", "current_receipts", "current_credits",
                    "prior_invoices", "prior_receipts", "prior_credits")},
                current=(start, end), prior=prior,
                items=inputs["items"], brand_overrides={}, credit=credit,
            )
        except ValueError as exc:  # an unreadable total: no report beats a wrong one
            log.warning("Sales report source document invalid")
            raise HTTPException(503, "A QuickBooks document could not be read; no report was produced") from exc
        cached["rep_field"] = inputs.get("rep_field", "unknown")
        _cache_set(key, cached)
    overrides, brand_edits_available = _load_brand_overrides(db, company_id)
    result = _apply_brands(cached, overrides)
    result["brand_edits_available"] = brand_edits_available
    result["can_edit_brands"] = brand_edits_available and user.get("role") in _BRAND_EDITORS
    return advisory_response(result, source="connected_data")


class BrandUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=64)
    brand: Optional[str] = Field(default=None, max_length=80)

    @field_validator("item_id")
    @classmethod
    def _item(cls, value: str) -> str:
        value = value.strip()
        if not value or not value.isprintable():
            raise ValueError("Invalid product id")
        return value

    @field_validator("brand")
    @classmethod
    def _brand(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
        return cleaned or None


@router.put("/brands")
async def set_product_brand(
    body: BrandUpdate,
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    """Set (or clear, with brand=null) a product's brand. Owner/manager only."""
    if user.get("role") not in _BRAND_EDITORS:
        raise HTTPException(status_code=403, detail="Only an owner or manager can edit brands")
    company_id = user["company_id"]
    try:
        written = (
            db.table("product_brand_overrides")
            .upsert({
                "company_id": company_id, "item_id": body.item_id,
                "brand": body.brand, "updated_by": user.get("sub"),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }, on_conflict="company_id,item_id")
            .execute()
        )
    except Exception:
        log.warning("Brand override write unavailable")
        raise HTTPException(status_code=503, detail="Brand could not be saved; nothing changed") from None
    rows = getattr(written, "data", None)
    if (not isinstance(rows, list) or len(rows) != 1
            or rows[0].get("company_id") != company_id
            or rows[0].get("item_id") != body.item_id):
        raise HTTPException(status_code=503, detail="Brand save was not confirmed")
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(
            db, company_id=company_id, event_type="product_brand_set",
            actor_id=user.get("sub"), metadata={"item_id": body.item_id, "cleared": body.brand is None},
        )
    except Exception:
        log.warning("Brand override audit unavailable")
    return {"item_id": body.item_id, "brand": body.brand}
