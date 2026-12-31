"""Brand P&L: true profit per brand after allocated operating costs.

Gross margin per brand comes from ``margins.build_margin_report`` (dimension
"brand"). The company enters cost pools for the same period (rep time,
warehouse space, delivery, samples, back office ...), each with a driver that
says how it is split between brands. Every split is exact: amounts are
quantized to cents and the rounding remainder goes to the largest shares so a
pool always adds back to exactly what was entered. Each pool carries a
plain-language explanation.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Any, Mapping

from app.intelligence.finance._money import CENT, ZERO, clean_text, money, pct, to_decimal

DRIVERS = {
    "revenue": "split by each brand's share of net revenue",
    "cases": "split by each brand's share of units/cases sold",
    "orders": "split by each brand's share of invoices it appears on",
    "equal": "split equally between brands that sold in the period",
    "manual": "split by the percentages the company entered",
}
DEFAULT_POOLS_HINT = ("rep_time", "warehouse_space", "delivery", "samples", "back_office")
MAX_POOLS = 30


def validate_allocation_model(model: Any) -> dict:
    """Normalize a company allocation model; raise ValueError if it is unusable."""
    if model in (None, {}):
        return {"cost_pools": []}
    if not isinstance(model, Mapping) or not isinstance(model.get("cost_pools", []), list):
        raise ValueError("Allocation model must have a cost_pools list")
    pools = []
    keys: set[str] = set()
    if len(model["cost_pools"]) > MAX_POOLS:
        raise ValueError("Too many cost pools")
    for raw in model["cost_pools"]:
        if not isinstance(raw, Mapping):
            raise ValueError("Each cost pool must be an object")
        key = clean_text(raw.get("key"), 40)
        if not key or key in keys:
            raise ValueError("Each cost pool needs a unique key")
        keys.add(key)
        driver = raw.get("driver")
        if driver not in DRIVERS:
            raise ValueError(f"Cost pool {key} has an unknown driver")
        amount = to_decimal(raw.get("amount"), f"cost pool {key} amount")
        shares: dict[str, str] = {}
        if driver == "manual":
            raw_shares = raw.get("manual_shares")
            if not isinstance(raw_shares, Mapping) or not raw_shares:
                raise ValueError(f"Cost pool {key} needs manual_shares")
            total = ZERO
            for brand, share in raw_shares.items():
                value = to_decimal(share, f"share for {brand}")
                total += value
                shares[clean_text(brand)] = str(value)
            if total != Decimal("100"):
                raise ValueError(f"Manual shares for {key} must add up to 100")
        pools.append({
            "key": key, "label": clean_text(raw.get("label")) or key,
            "amount": str(amount.quantize(CENT)), "driver": driver,
            **({"manual_shares": shares} if shares else {}),
        })
    return {"cost_pools": pools}


def split_exact(amount: Decimal, weights: Mapping[str, Decimal]) -> dict[str, Decimal]:
    """Split ``amount`` by weights into cents that sum exactly to ``amount``."""
    amount = amount.quantize(CENT)
    total_weight = sum(weights.values(), ZERO)
    if total_weight <= 0 or not weights:
        return {}
    raw = {k: amount * w / total_weight for k, w in weights.items()}
    floored = {k: v.quantize(CENT, rounding=ROUND_DOWN) for k, v in raw.items()}
    remainder = int(((amount - sum(floored.values(), ZERO)) / CENT).to_integral_value())
    order = sorted(raw, key=lambda k: (-(raw[k] - floored[k]), -weights[k], k))
    for k in order[:remainder]:
        floored[k] += CENT
    return floored


def build_brand_pnl(margin_report: Mapping[str, Any], allocation_model: Any) -> dict:
    if margin_report.get("dimension") != "brand":
        raise ValueError("Brand P&L needs a margin report grouped by brand")
    model = validate_allocation_model(allocation_model)
    rows = margin_report["_rows_exact"]
    brands = {r["label"]: r for r in rows}
    allocations: dict[str, dict[str, Decimal]] = {b: {} for b in brands}
    explanations = []
    unallocated: list[dict] = []
    for pool in model["cost_pools"]:
        amount = Decimal(pool["amount"])
        driver = pool["driver"]
        if driver == "revenue":
            weights = {b: max(r["_net"], ZERO) for b, r in brands.items()}
        elif driver == "cases":
            weights = {b: max(r["_qty"], ZERO) for b, r in brands.items()}
        elif driver == "orders":
            weights = {b: Decimal(r["invoice_count"]) for b, r in brands.items()}
        elif driver == "equal":
            weights = {b: Decimal(1) for b, r in brands.items() if r["_net"] > 0}
        else:
            weights = {b: Decimal(s) for b, s in pool["manual_shares"].items() if b in brands}
            missing = sorted(set(pool["manual_shares"]) - set(brands))
            if missing:
                unallocated.append({"pool": pool["key"], "reason": "brands with no sales in period",
                                    "brands": missing})
                # Shares for brands with no sales are kept off the sold brands.
                share_sum = sum((Decimal(pool["manual_shares"][b]) for b in missing), ZERO)
                amount = (amount * (Decimal(100) - share_sum) / Decimal(100)).quantize(CENT)
        split = split_exact(amount, {k: v for k, v in weights.items() if v > 0})
        if not split and amount:
            unallocated.append({"pool": pool["key"], "reason": "no driver data in period",
                                "amount": money(amount)})
        for b, v in split.items():
            allocations[b][pool["key"]] = v
        explanations.append({
            "pool": pool["key"], "label": pool["label"], "amount": pool["amount"],
            "driver": driver, "explanation": f"{pool['label']}: {DRIVERS[driver]}.",
        })

    out_rows, unknown = [], []
    totals = {"net_revenue": ZERO, "gross_margin": ZERO, "allocated_costs": ZERO, "brand_profit": ZERO}
    for b, r in brands.items():
        allocated = sum(allocations[b].values(), ZERO)
        profit = r["_margin"] - allocated
        # No product of this brand has a cost in QuickBooks: the profit is
        # unknown. Showing minus the shared costs would call it a loss.
        known = bool(r["_costed"]) or not r["_net"]
        totals["net_revenue"] += r["_net"]
        totals["gross_margin"] += r["_margin"]
        totals["allocated_costs"] += allocated
        totals["brand_profit"] += profit
        unknown += [] if known else [b]
        out_rows.append({
            "brand": b, "net_revenue": money(r["_net"]), "cost_of_goods": money(r["_cogs"]),
            "gross_margin": money(r["_margin"]), "gross_margin_pct": r["gross_margin_pct"],
            "cost_coverage_pct": r["cost_coverage_pct"],
            "allocations": {k: money(v) for k, v in allocations[b].items()},
            "allocated_costs": money(allocated),
            "brand_profit": money(profit) if known else None,
            "brand_profit_pct": pct(profit, r["_costed"]) if r["_costed"] else None,
            "_profit": profit if known else ZERO,
        })
    out_rows.sort(key=lambda r: (-r["_profit"], r["brand"].casefold()))
    for r in out_rows:
        r.pop("_profit")
    return {
        "start": margin_report["start"], "end": margin_report["end"],
        "currency": margin_report["currency"], "source_system": margin_report["source_system"],
        "source_observed_at": margin_report["source_observed_at"], "accounting_reconciled": False,
        "allocation_model": model,
        "allocation_model_set": bool(model["cost_pools"]),
        "explanations": explanations,
        "unallocated": unallocated,
        "rows": out_rows,
        "totals": {k: money(v) for k, v in totals.items()},
        "brands_without_cost": sorted(unknown),
        "cost_basis": margin_report.get("cost_basis"),
        "exceptions": list(margin_report.get("exceptions") or []) + (["brand_costs_missing"] if unknown else []),
        "notes": [
            "Brand profit = gross margin minus the cost pools your company entered for this period.",
            "Cost pools are your own estimates; Lion BI does not read payroll or rent.",
            *( ["No allocation model is set yet, so brand profit equals gross margin."]
               if not model["cost_pools"] else []),
        ],
    }
