"""New supplier / new brand evaluation: accept, develop or pass, explained.

POST /evaluate scores a candidate on portfolio fit and margin (against your
current active range from QuickBooks), market readiness and competition
(what you enter) and supplier reliability (your recorded purchasing history
with that supplier, if any). ``save`` keeps the evaluation as an append-only
record (owner/manager); GET lists saved evaluations. Nothing is ordered,
listed or sent to the supplier.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_data import BrandDataset, load_brand_dataset, num
from app.api.insights._common import advisory_response, read_source
from app.api.insights._product_sales import from_input
from app.api.insights._supplier_ledger import read_supplier_histories
from app.auth.rbac import require_permission
from app.intelligence.brands.evaluation import (
    READINESS_ITEMS, Candidate, PortfolioContext, evaluate_candidate,
)
from app.intelligence.brands.supplier_performance import supplier_performance
from app.intelligence.portfolio.health import SkuActivity, range_gaps

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/brand-evaluation"
TAG = "insights: brand evaluation"
EDITORS = {"owner", "manager"}
_Money = Annotated[float, Field(ge=0, le=1_000_000, allow_inf_nan=False)]


class Readiness(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label_approved: bool = False
    state_registrations_ready: bool = False
    samples_available: bool = False
    supplier_marketing_support: bool = False
    pricing_confirmed: bool = False


class EvaluationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_name: str = Field(min_length=1, max_length=120)
    group: str = Field(min_length=1, max_length=80)
    supplier_ref: Optional[str] = Field(None, max_length=120)
    landed_cost_per_case: _Money
    planned_price_per_case: Annotated[float, Field(gt=0, le=1_000_000, allow_inf_nan=False)]
    competitor_count: int = Field(0, ge=0, le=100)
    min_margin_pct: float = Field(15, ge=0, le=90, allow_inf_nan=False)
    readiness: Readiness = Field(default_factory=Readiness)
    save: bool = False


def _median(values: list[Decimal]) -> Optional[Decimal]:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def portfolio_context(ds: BrandDataset, min_margin_pct: Decimal, supplier_score) -> PortfolioContext:
    cutoff = ds.today - timedelta(days=90)
    active = {f.item_id for f in ds.facts if f.cases > 0 and f.day >= cutoff}
    skus = [SkuActivity(i, p.name, ds.brand_of[i], None, p.stock, p.unit_cost, p.list_price)
            for i, p in ds.catalog.items()]
    gaps = range_gaps(skus, active)
    edges = gaps["price_band_edges"]
    margins = [100 * (p.list_price - p.unit_cost) / p.list_price for i, p in ds.catalog.items()
               if i in active and p.list_price and p.unit_cost is not None]
    return PortfolioContext(
        groups={g["group"]: g["price_bands"] for g in gaps["groups"]},
        price_band_edges=(edges["value_below"], edges["premium_from"]) if edges else None,
        median_margin_pct=_median(margins), min_margin_pct=min_margin_pct, supplier_score=supplier_score,
    )


async def evaluate(adapter, db, company_id: str, body: EvaluationIn) -> dict:
    ds = await load_brand_dataset(adapter, db, company_id, days=120)
    supplier_score = None
    supplier_note = "No supplier named: reliability scored neutral."
    if body.supplier_ref and body.supplier_ref.strip():
        async def _read():
            return read_supplier_histories(db, company_id, ds.po_lines)
        histories, _ = await read_source(_read(), source_name="Purchasing records")
        key = " ".join(body.supplier_ref.split()).casefold()
        history = next((h for name, h in histories.items() if name.casefold() == key), None)
        if history is not None:
            supplier_score = supplier_performance(company_id, history)["composite_score"]
            supplier_note = ("Recorded history found." if supplier_score is not None
                             else "History found but not enough to score (set a promised lead time).")
        else:
            supplier_note = "No purchasing history with this supplier."
    ctx = portfolio_context(ds, from_input(body.min_margin_pct), supplier_score)
    candidate = Candidate(
        name=body.candidate_name.strip(), group=" ".join(body.group.split()),
        landed_cost_per_case=from_input(body.landed_cost_per_case),
        planned_price_per_case=from_input(body.planned_price_per_case),
        competitor_count=body.competitor_count, readiness=body.readiness.model_dump(),
    )
    try:
        result = evaluate_candidate(candidate, ctx)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {
        "candidate": result["candidate"], "decision": result["decision"],
        "decision_reason": result["decision_reason"], "total_score": num(result["total_score"], 1),
        "price_band": result["price_band"], "blockers": result["blockers"], "to_finish": result["to_finish"],
        "factors": {k: {"score": num(v["score"], 1), "why": v["why"],
                        "weight": num(result["weights"][k], 2),
                        **({"margin_pct": num(v["margin_pct"], 1)} if "margin_pct" in v else {})}
                    for k, v in result["factors"].items()},
        "supplier_history": supplier_note,
        "portfolio_median_margin_pct": num(ctx.median_margin_pct, 1),
        "readiness_items": READINESS_ITEMS,
        "basis": ds.basis(),
    }


@router.post("/evaluate")
async def evaluate_brand(
    body: EvaluationIn,
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    if body.save and user.get("role") not in EDITORS:
        raise HTTPException(status_code=403, detail="Only an owner or manager can save evaluations")
    company_id = user["company_id"]
    result = await evaluate(adapter, db, company_id, body)
    result["saved"] = False
    if body.save:
        record = {
            "company_id": company_id, "candidate_name": result["candidate"],
            "supplier_ref": body.supplier_ref, "decision": result["decision"],
            "total_score": str(result["total_score"]),
            "inputs": json.loads(body.model_dump_json(exclude={"save"})),
            "result": {k: v for k, v in result.items() if k not in ("basis", "saved", "readiness_items")},
            "created_by": user.get("sub"),
        }
        try:
            rows = getattr(db.table("brand_evaluations").insert(record).execute(), "data", None)
        except Exception:
            log.warning("Brand evaluation write unavailable")
            raise HTTPException(status_code=503, detail="Evaluation could not be saved") from None
        if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("company_id") != company_id:
            raise HTTPException(status_code=503, detail="Evaluation save was not confirmed")
        result["saved"] = True
        result["id"] = rows[0].get("id")
    return advisory_response(result, source="user_supplied")


@router.get("")
async def list_evaluations(
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    company_id = user["company_id"]
    try:
        rows = getattr(db.table("brand_evaluations")
                       .select("id,company_id,candidate_name,supplier_ref,decision,total_score,created_at")
                       .eq("company_id", company_id).order("created_at", desc=True).limit(50).execute(),
                       "data", None)
    except Exception:
        log.warning("Brand evaluations unavailable")
        raise HTTPException(status_code=503, detail="Saved evaluations are unavailable") from None
    if not isinstance(rows, list):
        raise HTTPException(status_code=503, detail="Saved evaluations are unavailable")
    return {"evaluations": [{k: r.get(k) for k in ("id", "candidate_name", "supplier_ref", "decision",
                                                   "total_score", "created_at")}
                            for r in rows if isinstance(r, dict) and r.get("company_id") == company_id]}
