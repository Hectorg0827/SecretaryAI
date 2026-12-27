"""Lola's read-only brand, portfolio and purchasing tools.

Each tool runs the same deterministic analysis as the matching insight
endpoint over the caller's own tenant (company_id comes only from the
authenticated user) and returns compact JSON with its source basis
(source_system, as_of, currency/UoM, accounting_reconciled, gaps). Nothing is
saved, ordered or sent: evaluations here are never stored and promotions are
only read. Owners and managers only (the endpoints need view_financials).
"""
from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any, Mapping, Optional

from app.connectors.errors import NOT_CONNECTED_FOR_LOLA, quickbooks_is_missing

log = logging.getLogger(__name__)

ROLES = frozenset({"owner", "manager"})
MAX_ROWS = 15

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "inspect_brand_lifecycle_and_strategy": {
        "name": "inspect_brand_lifecycle_and_strategy",
        "description": (
            "Read-only brand strategy desk. view='lifecycle': each brand's stage (launch, growth, mature, "
            "decline, inactive) from 12 months of QuickBooks sales with the rule used and recommended actions. "
            "view='strategy': explained ranked lists of brands, states and channels to grow, keep, fix or "
            "review for dropping."
        ),
        "input_schema": {"type": "object", "properties": {
            "view": {"type": "string", "enum": ["lifecycle", "strategy"]},
            "weeks": {"type": "integer", "description": "Strategy comparison window in weeks (4-52, default 13)."},
        }, "required": ["view"]},
    },
    "inspect_supplier_brand_review": {
        "name": "inspect_supplier_brand_review",
        "description": (
            "Read-only supplier-view brand scorecard for one calendar quarter vs the quarter before: "
            "depletions, distribution points gained and lost, coverage by state. Use for 'what did we do "
            "with this supplier's brands this quarter'. Defaults to the last completed quarter. Never "
            "sends anything to the supplier."
        ),
        "input_schema": {"type": "object", "properties": {
            "supplier": {"type": "string"}, "brand": {"type": "string"},
            "year": {"type": "integer"}, "quarter": {"type": "integer", "enum": [1, 2, 3, 4]},
        }},
    },
    "inspect_brand_cannibalization": {
        "name": "inspect_brand_cannibalization",
        "description": (
            "Read-only check for brands taking sales from each other in the same accounts, comparing the "
            "last N weeks with the N weeks before against the losing brand's other accounts."
        ),
        "input_schema": {"type": "object", "properties": {
            "weeks": {"type": "integer", "description": "4-52, default 13."},
        }},
    },
    "inspect_portfolio_health": {
        "name": "inspect_portfolio_health",
        "description": (
            "Read-only portfolio health: active vs slow vs dead SKUs and dead-stock value at cost, "
            "range gaps (groups with one SKU, missing price bands) and dependence on one supplier or brand."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    "inspect_promotion_results": {
        "name": "inspect_promotion_results",
        "description": (
            "Read-only results of recorded promotions and depletion allowances: lift vs the baseline "
            "before, dip after, incremental gross profit, cost and ROI."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    "inspect_supplier_scorecards": {
        "name": "inspect_supplier_scorecards",
        "description": (
            "Read-only supplier scorecards from recorded purchase orders and receipts: on-time vs promised "
            "lead time, fill rate, receiving damage, lead-time speed and consistency, unit-cost changes."
        ),
        "input_schema": {"type": "object", "properties": {"supplier": {"type": "string"}}},
    },
    "evaluate_new_brand": {
        "name": "evaluate_new_brand",
        "description": (
            "Read-only what-if evaluation of a new brand or supplier: accept, develop or pass with an "
            "explained score for portfolio fit, margin, market readiness, competition and supplier "
            "reliability. Only use figures the user gave; never invent costs or prices. Not saved."
        ),
        "input_schema": {"type": "object", "properties": {
            "candidate_name": {"type": "string"}, "group": {"type": "string"},
            "supplier_ref": {"type": "string"},
            "landed_cost_per_case": {"type": "number"}, "planned_price_per_case": {"type": "number"},
            "competitor_count": {"type": "integer"},
            "label_approved": {"type": "boolean"}, "state_registrations_ready": {"type": "boolean"},
            "samples_available": {"type": "boolean"}, "supplier_marketing_support": {"type": "boolean"},
            "pricing_confirmed": {"type": "boolean"},
        }, "required": ["candidate_name", "group", "landed_cost_per_case", "planned_price_per_case"]},
    },
}


def authorized(role: str, adapter: Any, db: Any) -> list[str]:
    if role not in ROLES or adapter is None:
        return []
    names = ["inspect_brand_lifecycle_and_strategy", "inspect_supplier_brand_review",
             "inspect_brand_cannibalization", "inspect_portfolio_health", "evaluate_new_brand"]
    if db is not None:
        names += ["inspect_promotion_results", "inspect_supplier_scorecards"]
    return names


def _int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(low, min(high, int(value)))


def _dump(tool: str, payload: dict) -> str:
    return f"[{tool}] " + json.dumps(payload, default=str, separators=(",", ":"))


async def run(tool: str, params: Mapping[str, Any], *, user: dict, adapter: Any, db: Any) -> str:
    from app.api.insights import _brand_analyses as analyses
    from app.api.insights._brand_data import load_brand_dataset

    company_id = str(user.get("company_id") or "")
    if not company_id:
        return "[ACCESS DENIED] No tenant on this session."

    if tool == "inspect_brand_lifecycle_and_strategy":
        if params.get("view") == "strategy":
            weeks = _int(params.get("weeks"), 13, 4, 52)
            ds = await load_brand_dataset(adapter, db, company_id, days=weeks * 14, with_purchases=False)
            report = analyses.strategy_report(ds, weeks=weeks)
            keep = ("name", "action", "why", "net_sales", "growth_pct", "margin_pct")
            return _dump(tool, {
                "period": report["period"],
                "brands": [{k: r[k] for k in keep} for r in report["brands"][:MAX_ROWS]],
                "states": [{k: r[k] for k in keep} for r in report["states"][:MAX_ROWS]],
                "channels": [{k: r[k] for k in keep} for r in report["channels"][:MAX_ROWS]],
                "channels_set_up": report["channels_set_up"], "basis": report["basis"],
            })
        ds = await load_brand_dataset(adapter, db, company_id, days=(12 + 1) * 31)  # complete months plus this month
        report = analyses.lifecycle_report(ds, months=12)
        return _dump(tool, {
            "stage_counts": report["stage_counts"],
            "brands": [{k: b[k] for k in ("brand", "stage", "explanation", "recommended_actions",
                                          "change_3m_pct", "net_sales", "suppliers")}
                       for b in report["brands"][:MAX_ROWS]],
            "basis": report["basis"],
        })

    if tool == "inspect_supplier_brand_review":
        from app.api.insights._brand_data import (
            MAX_DAYS, last_completed_quarter, previous_quarter, quarter_bounds,
        )
        today = date.today()
        year, quarter = params.get("year"), params.get("quarter")
        if not (isinstance(year, int) and isinstance(quarter, int) and 1 <= quarter <= 4 and 2000 <= year <= 2100):
            year, quarter = last_completed_quarter(today)
        pstart, _ = quarter_bounds(*previous_quarter(year, quarter))
        days = (today - pstart).days + 1
        if not 1 <= days <= MAX_DAYS:
            return "[NOT AVAILABLE] That quarter is outside the sales history that can be read."
        ds = await load_brand_dataset(adapter, db, company_id, days=days, today=today)
        supplier = params.get("supplier") if isinstance(params.get("supplier"), str) else None
        brand = params.get("brand") if isinstance(params.get("brand"), str) else None
        pack = analyses.supplier_review(ds, year=year, quarter=quarter,
                                        supplier=(supplier or "")[:120] or None, brand=(brand or "")[:80] or None)
        return _dump(tool, {"quarter": pack["quarter"], "quarter_complete": pack["quarter_complete"],
                            "brands": pack["brands"][:MAX_ROWS], "basis": pack["basis"]})

    if tool == "inspect_brand_cannibalization":
        weeks = _int(params.get("weeks"), 13, 4, 52)
        ds = await load_brand_dataset(adapter, db, company_id, days=weeks * 14, with_purchases=False)
        report = analyses.cannibalization_report(ds, weeks=weeks)
        return _dump(tool, {**report, "pairs": report["pairs"][:MAX_ROWS]})

    if tool == "inspect_portfolio_health":
        ds = await load_brand_dataset(adapter, db, company_id, days=365)
        report = analyses.portfolio_health(ds, window_days=365)
        return _dump(tool, {**report, "skus": [s for s in report["skus"] if s["status"] != "active"][:MAX_ROWS],
                            "range_gaps": {**report["range_gaps"], "groups": [
                                g for g in report["range_gaps"]["groups"] if g["gaps"]][:MAX_ROWS]}})

    if tool == "inspect_promotion_results":
        from app.api.insights.brand_promotions import list_promotions
        result = await list_promotions(include_cancelled=False, user=user, adapter=adapter, db=db)
        return _dump(tool, {"promotions": result["promotions"][:MAX_ROWS], "basis": result["basis"]})

    if tool == "inspect_supplier_scorecards":
        from app.api.insights.supplier_scorecards import build_scorecards
        result = await build_scorecards(adapter, db, company_id)
        wanted = params.get("supplier")
        cards = result["suppliers"]
        if isinstance(wanted, str) and wanted.strip():
            key = wanted.strip().casefold()
            cards = [c for c in cards if key in c["supplier"].casefold()]
        return _dump(tool, {"suppliers": cards[:MAX_ROWS], "basis": result["basis"]})

    if tool == "evaluate_new_brand":
        from pydantic import ValidationError

        from app.api.insights.brand_evaluation import EvaluationIn, evaluate
        readiness = {k: bool(params.get(k)) for k in ("label_approved", "state_registrations_ready",
                                                      "samples_available", "supplier_marketing_support",
                                                      "pricing_confirmed")}
        try:
            body = EvaluationIn(
                candidate_name=params.get("candidate_name"), group=params.get("group"),
                supplier_ref=params.get("supplier_ref") or None,
                landed_cost_per_case=params.get("landed_cost_per_case"),
                planned_price_per_case=params.get("planned_price_per_case"),
                competitor_count=params.get("competitor_count") or 0, readiness=readiness, save=False,
            )
        except ValidationError:
            return ("[NEEDS INPUT] Ask the user for the candidate name, its group, landed cost per case "
                    "and planned price per case. Do not guess them.")
        result = await evaluate(adapter, db, company_id, body)
        result.pop("readiness_items", None)
        return _dump(tool, {**result, "saved": False, "inputs_source": "user_supplied"})

    return f"[UNKNOWN TOOL] '{tool}' is not recognized."


async def execute(tool: str, tool_input: Optional[Mapping[str, Any]], *, user: dict, adapter: Any, db: Any) -> str:
    from fastapi import HTTPException

    role = str(user.get("role") or "viewer")
    if tool not in authorized(role, adapter, db):
        return (f"[ACCESS DENIED] Tool '{tool}' is not authorized for role '{role}'. "
                "Do not infer or guess restricted records.")
    try:
        return await run(tool, dict(tool_input or {}), user=user, adapter=adapter, db=db)
    except HTTPException as exc:
        if exc.status_code == 422:
            return f"[NEEDS INPUT] {exc.detail}"
        log.warning("Brand portfolio tool source unavailable")
        if quickbooks_is_missing(exc):
            return NOT_CONNECTED_FOR_LOLA
    except Exception as exc:
        log.warning("Brand portfolio tool failed")
        if quickbooks_is_missing(exc):
            return NOT_CONNECTED_FOR_LOLA
    return (f"[SOURCE UNAVAILABLE] Verified records for '{tool}' could not be retrieved. "
            "Say the source is temporarily unavailable and do not invent figures.")
