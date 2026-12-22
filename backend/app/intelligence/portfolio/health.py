"""Portfolio health: active vs dead SKUs, range gaps and supplier concentration.

Pure and deterministic over values the caller has read from connected data.
Exact Decimal arithmetic. Recommendations are for review only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ZERO = Decimal("0")
HUNDRED = Decimal("100")
TEN_THOUSAND = Decimal("10000")


@dataclass(frozen=True)
class SkuActivity:
    item_id: str
    name: str
    group: str                    # brand or QuickBooks parent/category; "" if unknown
    last_sale: date | None        # last positive sale in the observed window
    stock: Decimal | None         # None: no usable reading
    unit_cost: Decimal | None
    list_price: Decimal | None


@dataclass(frozen=True)
class HealthPolicy:
    active_days: int = 90
    dead_days: int = 180


def classify_skus(skus: list[SkuActivity], *, today: date, window_days: int,
                  policy: HealthPolicy = HealthPolicy()) -> dict:
    """active: sold in ``active_days``; slow: sold before that; dead: no sale in
    ``dead_days`` (only claimed when the observed window covers it)."""
    if not 0 < policy.active_days < policy.dead_days:
        raise ValueError("Invalid health policy")
    rows, counts = [], {"active": 0, "slow": 0, "dead": 0, "dormant_no_stock": 0, "not_determined": 0}
    dead_capital = ZERO
    for sku in skus:
        age = (today - sku.last_sale).days if sku.last_sale else None
        if age is not None and age <= policy.active_days:
            status = "active"
        elif age is not None and age <= policy.dead_days:
            status = "slow"
        elif window_days < policy.dead_days:
            status = "not_determined"
        elif sku.stock is not None and sku.stock > 0:
            status = "dead"
        else:
            status = "dormant_no_stock"
        capital = sku.stock * sku.unit_cost if sku.stock is not None and sku.unit_cost is not None else None
        if status == "dead" and capital is not None:
            dead_capital += capital
        counts[status] += 1
        rows.append({
            "item_id": sku.item_id, "name": sku.name, "group": sku.group, "status": status,
            "days_since_last_sale": age, "stock": sku.stock, "stock_value_at_cost": capital,
        })
    order = {"dead": 0, "slow": 1, "dormant_no_stock": 2, "not_determined": 3, "active": 4}
    rows.sort(key=lambda r: (order[r["status"]], -(r["stock_value_at_cost"] or ZERO), r["name"]))
    return {"counts": counts, "dead_stock_value_at_cost": dead_capital, "skus": rows}


def _band_edges(prices: list[Decimal]) -> tuple[Decimal, Decimal] | None:
    if len(prices) < 3:
        return None
    ordered = sorted(prices)
    n = len(ordered)
    return ordered[n // 3], ordered[(2 * n) // 3]


def price_band(price: Decimal, edges: tuple[Decimal, Decimal]) -> str:
    low, high = edges
    return "value" if price < low else "premium" if price >= high else "mid"


def range_gaps(skus: list[SkuActivity], active_ids: set[str]) -> dict:
    """Groups carried by a single active SKU and price bands missing per group.

    Bands come from the portfolio's own active list prices (lower/upper third),
    so "missing premium" means no active SKU in that group sells in the
    portfolio's top third by price.
    """
    active = [s for s in skus if s.item_id in active_ids]
    edges = _band_edges([s.list_price for s in active if s.list_price is not None])
    groups: dict[str, list[SkuActivity]] = {}
    for sku in active:
        groups.setdefault(sku.group or "unassigned", []).append(sku)
    result = []
    for group, members in sorted(groups.items()):
        bands = sorted({price_band(s.list_price, edges) for s in members if s.list_price is not None}) if edges else []
        missing = [b for b in ("value", "mid", "premium") if edges and b not in bands]
        gaps = []
        if len(members) == 1:
            gaps.append("single_active_sku")
        if missing:
            gaps.append("missing_price_bands")
        result.append({"group": group, "active_skus": len(members), "price_bands": bands,
                       "missing_price_bands": missing, "gaps": gaps})
    return {
        "price_band_edges": {"value_below": edges[0], "premium_from": edges[1]} if edges else None,
        "groups": result,
    }


def concentration(amounts: dict[str, Decimal]) -> dict:
    """Shares, top share and Herfindahl-Hirschman index (0-10000)."""
    clean = {key: value for key, value in amounts.items() if value > 0}
    total = sum(clean.values(), ZERO)
    if total == 0:
        return {"total": ZERO, "shares": [], "top_share_pct": None, "hhi": None, "level": "not_determined"}
    shares = sorted(
        ({"name": key, "amount": value, "share_pct": HUNDRED * value / total} for key, value in clean.items()),
        key=lambda row: (-row["amount"], row["name"]),
    )
    hhi = sum(((row["amount"] / total) ** 2 for row in shares), ZERO) * TEN_THOUSAND
    top = shares[0]["share_pct"]
    level = "high" if hhi >= 2500 or top >= 40 else "moderate" if hhi >= 1500 or top >= 25 else "low"
    return {"total": total, "shares": shares, "top_share_pct": top, "hhi": hhi, "level": level}
