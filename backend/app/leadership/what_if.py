"""Deterministic "what if" scenarios: freight, cost or price changes -> margin.

The engine is pure Decimal arithmetic over per-case price and cost data that
already exists for the tenant. It never estimates a missing number: a product
without the needed cost or price is listed as skipped with the reason.
Every answer states its assumptions and the data sources it used.

Data sources, in order of preference per SKU:
  * landed cost: the latest ``pricing_cost_snapshots`` + ``pricing_cost_lines``
    (component breakdown, provisional unless reconciled);
  * price: the single current approved ``pricing_price_book`` price per case;
  * fallback: QuickBooks item list price and purchase cost (no freight split).
Volume = cases invoiced in QuickBooks over the last 90 days, when readable.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger(__name__)

CENT = Decimal("0.01")
PCT = Decimal("0.1")
HUNDRED = Decimal("100")
FREIGHT_COMPONENTS = ("international_freight", "domestic_freight", "fuel_surcharge")
COST_COMPONENTS = (
    "product", "international_freight", "insurance", "duty", "customs_brokerage", "port_fees",
    "domestic_freight", "excise", "other_taxes", "fuel_surcharge", "origin_charges", "demurrage",
    "exam_fees", "warehouse_receiving", "warehouse_storage", "warehouse_handling",
    "warehouse_outbound", "warehouse_shrink", "inventory_carrying",
)
VOLUME_DAYS = 90


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["freight_change", "cost_component_change", "product_cost_change", "price_change"]
    percent_change: Decimal = Field(ge=Decimal("-90"), le=Decimal("500"), max_digits=6, decimal_places=2)
    component: Optional[str] = Field(default=None, description="Only for cost_component_change")
    brands: list[str] = Field(default_factory=list, max_length=20)

    def target_components(self) -> tuple[str, ...]:
        if self.kind == "freight_change":
            return FREIGHT_COMPONENTS
        if self.kind == "product_cost_change":
            return ("product",)
        if self.kind == "cost_component_change":
            if self.component not in COST_COMPONENTS:
                raise ValueError("Unknown cost component")
            return (self.component,)
        return ()


@dataclass
class ProductEconomics:
    sku: str
    name: str
    brand: str
    price_per_case: Optional[Decimal]
    cost_components: dict[str, Decimal]
    price_source: str
    cost_source: str
    cases_sold: Optional[Decimal] = None
    notes: list[str] = field(default_factory=list)


def _q(value: Decimal, places: Decimal = CENT) -> str:
    return str(value.quantize(places, rounding=ROUND_HALF_UP))


def _margin_pct(price: Decimal, cost: Decimal) -> Decimal:
    return (price - cost) / price * HUNDRED


def run_scenario(products: list[ProductEconomics], scenario: Scenario) -> dict:
    """Per-product and per-brand margin impact of one scenario."""
    targets = scenario.target_components()
    factor = Decimal("1") + scenario.percent_change / HUNDRED
    wanted = {b.casefold() for b in scenario.brands}
    rows, skipped = [], []
    brands: dict[str, dict[str, Decimal | int]] = {}
    for p in products:
        if wanted and p.brand.casefold() not in wanted:
            continue
        if p.price_per_case is None or p.price_per_case <= 0:
            skipped.append({"sku": p.sku, "name": p.name, "reason": "no selling price per case on record"})
            continue
        if not p.cost_components:
            skipped.append({"sku": p.sku, "name": p.name, "reason": "no cost per case on record"})
            continue
        if targets and not any(c in p.cost_components for c in targets):
            skipped.append({"sku": p.sku, "name": p.name,
                            "reason": f"no {'/'.join(targets)} cost recorded for this product"})
            continue
        cost = sum(p.cost_components.values(), Decimal("0"))
        price = p.price_per_case
        if scenario.kind == "price_change":
            new_price, new_cost = price * factor, cost
        else:
            changed = sum((p.cost_components[c] for c in targets if c in p.cost_components), Decimal("0"))
            new_price, new_cost = price, cost + changed * (factor - Decimal("1"))
        base_margin, new_margin = price - cost, new_price - new_cost
        delta = new_margin - base_margin
        row = {
            "sku": p.sku, "name": p.name, "brand": p.brand or "(no brand set)",
            "price_per_case": _q(price), "new_price_per_case": _q(new_price),
            "cost_per_case": _q(cost), "new_cost_per_case": _q(new_cost),
            "margin_per_case": _q(base_margin), "new_margin_per_case": _q(new_margin),
            "margin_pct": _q(_margin_pct(price, cost), PCT),
            "new_margin_pct": _q(_margin_pct(new_price, new_cost), PCT),
            "change_per_case": _q(delta),
            "cases_sold_90d": str(p.cases_sold) if p.cases_sold is not None else None,
            "profit_change_90d": _q(delta * p.cases_sold) if p.cases_sold is not None else None,
            "price_source": p.price_source, "cost_source": p.cost_source, "notes": p.notes,
        }
        rows.append(row)
        if p.cases_sold is not None and p.cases_sold > 0:
            agg = brands.setdefault(row["brand"], {"revenue": Decimal("0"), "new_revenue": Decimal("0"),
                                                    "profit": Decimal("0"), "new_profit": Decimal("0"),
                                                    "products": 0})
            agg["revenue"] += price * p.cases_sold
            agg["new_revenue"] += new_price * p.cases_sold
            agg["profit"] += base_margin * p.cases_sold
            agg["new_profit"] += new_margin * p.cases_sold
            agg["products"] += 1
    by_brand = []
    for name, agg in sorted(brands.items()):
        rev, new_rev = agg["revenue"], agg["new_revenue"]
        by_brand.append({
            "brand": name, "products_with_volume": agg["products"],
            "gross_profit_90d": _q(agg["profit"]), "new_gross_profit_90d": _q(agg["new_profit"]),
            "profit_change_90d": _q(agg["new_profit"] - agg["profit"]),
            "margin_pct": _q(agg["profit"] / rev * HUNDRED, PCT) if rev else None,
            "new_margin_pct": _q(agg["new_profit"] / new_rev * HUNDRED, PCT) if new_rev else None,
        })
    rows.sort(key=lambda r: Decimal(r["change_per_case"]))
    label = {"freight_change": "Freight cost (ocean, domestic and fuel surcharge)",
             "cost_component_change": f"Cost component '{scenario.component}'",
             "product_cost_change": "Product (supplier) cost",
             "price_change": "Selling price"}[scenario.kind]
    return {
        "scenario": {"kind": scenario.kind, "percent_change": str(scenario.percent_change),
                     "component": scenario.component, "brands": scenario.brands},
        "headline": f"{label} {'+' if scenario.percent_change >= 0 else ''}{scenario.percent_change}%",
        "products": rows,
        "by_brand": by_brand,
        "skipped": skipped,
        "assumptions": [
            "Only the named cost or price changes; volumes, other costs and prices stay the same.",
            "Margins are per case: selling price minus recorded cost per case.",
            "Profit change uses cases invoiced in the last 90 days; future volume is not predicted.",
            "Products without the needed price or cost are skipped, never estimated.",
            "Recorded landed costs may be provisional (not reconciled to accounting).",
        ],
        "data_sources": sorted({r["price_source"] for r in rows} | {r["cost_source"] for r in rows}),
        "math": "exact decimal; amounts rounded half-up to cents only for display",
    }


# ─── Loading the tenant's economics ───────────────────────────────────────────

def _dec(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _field(row: Any, name: str, default: Any = None) -> Any:
    return row.get(name, default) if isinstance(row, dict) else getattr(row, name, default)


def _landed_costs(db, company_id: str, warnings: Optional[list[str]] = None,
                  ) -> dict[str, tuple[dict[str, Decimal], str]]:
    """Latest USD landed cost per SKU. Prices are USD and no exchange rate is
    on record, so a SKU whose latest snapshot is in another currency gets no
    landed cost (it falls back to QuickBooks cost) and a warning is added."""
    snaps = (db.table("pricing_cost_snapshots").select("id,company_id,sku,cost_as_of,evidence_status,currency")
             .eq("company_id", company_id).execute().data) or []
    latest: dict[str, dict] = {}
    for s in snaps:
        if not isinstance(s, dict) or s.get("company_id") != company_id or not s.get("sku"):
            continue
        cur = latest.get(s["sku"])
        if cur is None or str(s.get("cost_as_of")) > str(cur.get("cost_as_of")):
            latest[s["sku"]] = s
    foreign = sorted(sku for sku, snap in latest.items() if snap.get("currency") != "USD")
    if foreign and warnings is not None:
        warnings.append(
            f"{len(foreign)} product(s) have their latest landed cost in a currency other than USD "
            f"({', '.join(foreign[:5])}); no exchange rate is on record, so QuickBooks cost was used instead.")
    latest = {sku: snap for sku, snap in latest.items() if sku not in foreign}
    if not latest:
        return {}
    ids = [s["id"] for s in latest.values()]
    lines = (db.table("pricing_cost_lines").select("company_id,cost_snapshot_id,component,cost_per_case")
             .eq("company_id", company_id).in_("cost_snapshot_id", ids).execute().data) or []
    by_snap: dict[str, dict[str, Decimal]] = {}
    for line in lines:
        value = _dec(line.get("cost_per_case")) if isinstance(line, dict) else None
        if value is None or line.get("company_id") != company_id:
            continue
        comp = by_snap.setdefault(line["cost_snapshot_id"], {})
        comp[line["component"]] = comp.get(line["component"], Decimal("0")) + value
    out = {}
    for sku, snap in latest.items():
        comps = by_snap.get(snap["id"])
        if comps:
            out[sku] = (comps, f"landed cost snapshot {snap.get('cost_as_of')} ({snap.get('evidence_status')})")
    return out


def _price_book(db, company_id: str, today: date) -> dict[str, tuple[Optional[Decimal], str]]:
    rows = (db.table("pricing_price_book").select(
        "company_id,sku,list_price_per_case,effective_from,effective_to,status,currency")
        .eq("company_id", company_id).eq("status", "approved").execute().data) or []
    prices: dict[str, set[Decimal]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("company_id") != company_id or row.get("currency") != "USD":
            continue
        start, end = str(row.get("effective_from") or ""), row.get("effective_to")
        if start > today.isoformat() or (end and str(end) < today.isoformat()):
            continue
        value = _dec(row.get("list_price_per_case"))
        if value is not None and value > 0:
            prices.setdefault(row["sku"], set()).add(value)
    out = {}
    for sku, values in prices.items():
        if len(values) == 1:
            out[sku] = (next(iter(values)), "approved price book (USD)")
        else:
            out[sku] = (None, "price book has several current prices; choose one market/channel")
    return out


async def load_economics(adapter, db, company_id: str, *, today: date) -> tuple[list[ProductEconomics], list[str]]:
    """Merge price book, landed cost and QuickBooks data per SKU (read-only)."""
    warnings: list[str] = []
    inventory = list(await adapter.get_inventory_merged() or [])
    try:
        landed = _landed_costs(db, company_id, warnings)
    except Exception:
        landed = {}
        warnings.append("Landed cost records unavailable; using QuickBooks purchase cost.")
    try:
        book = _price_book(db, company_id, today)
    except Exception:
        book = {}
        warnings.append("Price book unavailable; using QuickBooks list prices.")
    overrides: dict[str, str] = {}
    try:
        for r in (db.table("product_brand_overrides").select("item_id,brand")
                  .eq("company_id", company_id).execute().data) or []:
            if isinstance(r, dict) and r.get("brand"):
                overrides[str(r["item_id"])] = str(r["brand"])
    except Exception:
        warnings.append("Brand settings unavailable; brands may show as not set.")
    volume: dict[str, Decimal] = {}
    try:
        for inv in await adapter.get_orders_last_n_days(VOLUME_DAYS) or []:
            if str(_field(inv, "status") or "").lower() in ("void", "voided", "draft", "deleted"):
                continue
            for line in _field(inv, "line_items") or []:
                if not isinstance(line, dict):
                    continue
                key = str(line.get("item_id") or line.get("sku") or line.get("name") or "")
                qty = _dec(line.get("quantity"))
                if key and qty is not None:
                    volume[key] = volume.get(key, Decimal("0")) + qty
    except Exception:
        volume = {}
        warnings.append("Sales history unavailable; profit change in dollars cannot be shown.")
    products = []
    for row in inventory:
        item_id = str(_field(row, "qb_id") or "")
        sku = str(_field(row, "sku") or "").strip()
        name = str(_field(row, "product_name") or sku or item_id)
        key = sku or item_id
        if not key:
            continue
        notes: list[str] = []
        if sku and sku in landed:
            components, cost_source = landed[sku]
        else:
            qb_cost = _dec(_field(row, "purchase_cost"))
            components = {"product": qb_cost} if qb_cost is not None and qb_cost > 0 else {}
            cost_source = "QuickBooks purchase cost (no freight or duty split)"
        price, price_source = book.get(sku, (None, "")) if sku in book else (None, "")
        if sku in book and price is None:
            notes.append(price_source)
        if price is None:
            qb_price = _dec(_field(row, "unit_price"))
            if qb_price is not None and qb_price > 0:
                price, price_source = qb_price, "QuickBooks item list price"
        cases = None
        if volume:
            cases = volume.get(item_id) or volume.get(sku) or volume.get(name) or Decimal("0")
        products.append(ProductEconomics(
            sku=key, name=name, brand=overrides.get(item_id, ""), price_per_case=price,
            cost_components=components, price_source=price_source or "none",
            cost_source=cost_source, cases_sold=cases, notes=notes,
        ))
    return products, warnings


def scenario_summary_text(result: dict) -> str:
    """Short, figure-only text for Lola's chat tool."""
    lines = [f"What-if: {result['headline']}. Assumptions: " + " ".join(result["assumptions"])]
    for b in result["by_brand"][:10]:
        lines.append(f"- Brand {b['brand']}: 90-day gross profit {b['gross_profit_90d']} -> "
                     f"{b['new_gross_profit_90d']} (change {b['profit_change_90d']}); margin "
                     f"{b['margin_pct']}% -> {b['new_margin_pct']}%")
    for p in result["products"][:10]:
        lines.append(f"- {p['name']}: margin/case {p['margin_per_case']} -> {p['new_margin_per_case']} "
                     f"({p['margin_pct']}% -> {p['new_margin_pct']}%); cost from {p['cost_source']}")
    if result["skipped"]:
        lines.append(f"{len(result['skipped'])} product(s) skipped for missing data, e.g. "
                     + "; ".join(f"{s['name']}: {s['reason']}" for s in result["skipped"][:5]))
    lines.append("Sources: " + ", ".join(result["data_sources"] or ["none"]))
    return "\n".join(lines)
