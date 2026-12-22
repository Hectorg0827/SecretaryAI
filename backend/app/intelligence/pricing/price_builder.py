"""Landed cost per case / per bottle from stored cost records, and a state price ladder.

Landed cost comes from the latest ``pricing_cost_snapshots`` revision for a
SKU and its ``pricing_cost_lines`` (PO/FOB cost, freight, duty, excise,
broker, insurance and port allocations, all per case). It is "final" only
when every required component is present and the snapshot is reconciled.

The ladder FOB -> landed -> importer price -> wholesale -> retail shelf uses
ONLY markups, margins and tax amounts the company entered for that state.
Lion BI never supplies a legal tax rate or a mandated markup: a missing input
is shown as ``rate_needed`` and every later step stops there.

Formulas (shown to the user with every result):
  importer price  = landed / (1 - importer margin %)
  wholesale price = (importer price + state excise per case) x (1 + wholesaler markup %)
  shelf price     = wholesale price x (1 + retailer markup %)
  shelf with tax  = shelf price x (1 + sales tax %)
Exact Decimal; drafts only, nothing is published or applied.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Mapping, Optional

from app.intelligence.pricing.integrity import money, parse_day, to_decimal
from app.intelligence.pricing.waterfall import (
    INBOUND_COMPONENTS, REQUIRED_COMPONENTS, WAREHOUSE_COMPONENTS,
)

ZERO = Decimal("0")
HUNDRED = Decimal("100")
FORMULAS = {
    "importer_price": "landed / (1 - importer margin %)",
    "wholesale_price": "(importer price + state excise per case) x (1 + wholesaler markup %)",
    "retail_shelf_price": "wholesale price x (1 + retailer markup %)",
    "retail_shelf_price_with_tax": "shelf price x (1 + sales tax %)",
}


def _q4(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class StateInputs:
    """Company-entered figures for one state. None means not supplied."""
    state_code: str
    importer_margin_pct: Optional[Decimal] = None
    state_excise_per_case: Optional[Decimal] = None
    wholesaler_markup_pct: Optional[Decimal] = None
    retailer_markup_pct: Optional[Decimal] = None
    sales_tax_pct: Optional[Decimal] = None
    source_note: str = ""


def state_inputs_from_row(row: Mapping) -> Optional[StateInputs]:
    code = str(row.get("state_code") or "").strip().upper()
    if len(code) != 2 or not code.isalpha():
        return None

    def opt(name: str) -> Optional[Decimal]:
        value = row.get(name)
        return None if value is None or value == "" else to_decimal(value)

    return StateInputs(
        state_code=code, importer_margin_pct=opt("importer_margin_pct"),
        state_excise_per_case=opt("state_excise_per_case"),
        wholesaler_markup_pct=opt("wholesaler_markup_pct"),
        retailer_markup_pct=opt("retailer_markup_pct"), sales_tax_pct=opt("sales_tax_pct"),
        source_note=str(row.get("source_note") or "")[:300],
    )


def landed_costs(
    snapshots: Iterable[Mapping], lines: Iterable[Mapping], bottles_per_case: Mapping[str, int],
) -> dict[str, dict]:
    """Latest landed cost per SKU (by cost date, then creation time)."""
    latest: dict[str, Mapping] = {}
    for snap in snapshots:
        sku = str(snap.get("sku") or "").strip()
        day = parse_day(snap.get("cost_as_of"))
        if not sku or day is None or not snap.get("id"):
            continue
        key = (day, str(snap.get("created_at") or ""))
        prior = latest.get(sku)
        if prior is None or key > (parse_day(prior.get("cost_as_of")), str(prior.get("created_at") or "")):
            latest[sku] = snap
    wanted = {str(s["id"]): sku for sku, s in latest.items()}
    components: dict[str, dict[str, Decimal]] = {sku: {} for sku in latest}
    bad_lines: dict[str, int] = {sku: 0 for sku in latest}
    for line in lines:
        sku = wanted.get(str(line.get("cost_snapshot_id") or ""))
        if sku is None:
            continue
        amount = to_decimal(line.get("cost_per_case"))
        component = str(line.get("component") or "")
        if amount is None or amount < 0 or not component:
            bad_lines[sku] += 1
            continue
        components[sku][component] = components[sku].get(component, ZERO) + amount
    out = {}
    for sku, snap in sorted(latest.items()):
        parts = components[sku]
        inbound = {k: v for k, v in parts.items() if k in INBOUND_COMPONENTS}
        warehouse = {k: v for k, v in parts.items() if k in WAREHOUSE_COMPONENTS}
        landed = sum(inbound.values(), ZERO)
        loaded = landed + sum(warehouse.values(), ZERO)
        missing = sorted(REQUIRED_COMPONENTS - set(inbound))
        pack = bottles_per_case.get(sku)
        reconciled = snap.get("evidence_status") == "reconciled"
        out[sku] = {
            "sku": sku, "shipment_ref": snap.get("shipment_ref"), "cost_as_of": str(snap.get("cost_as_of")),
            "currency": snap.get("currency") or "USD", "cost_snapshot_id": str(snap["id"]),
            "fob_per_case": _q4(inbound["product"]) if "product" in inbound else None,
            "components_per_case": {k: _q4(v) for k, v in sorted(inbound.items())},
            "warehouse_components_per_case": {k: _q4(v) for k, v in sorted(warehouse.items())},
            "landed_per_case": _q4(landed) if inbound else None,
            "fully_loaded_per_case": _q4(loaded) if inbound else None,
            "bottles_per_case": pack,
            "landed_per_bottle": _q4(landed / Decimal(pack)) if inbound and pack else None,
            "missing_components": missing, "unreadable_cost_lines": bad_lines[sku],
            "status": "final" if inbound and not missing and reconciled and not bad_lines[sku] else "estimated",
            "evidence_status": snap.get("evidence_status"),
            "_landed": landed if inbound else None, "_fob": inbound.get("product"),
        }
    return out


def build_price_ladder(landed: dict, inputs: Optional[StateInputs], state_code: str) -> dict:
    """FOB -> landed -> importer -> wholesale -> retail shelf for one SKU and state."""
    pack = landed.get("bottles_per_case")
    steps: list[dict] = []
    blocked = False

    def add(step: str, value: Optional[Decimal], missing: list[str], formula: str = "") -> Optional[Decimal]:
        nonlocal blocked
        if blocked or value is None:
            blocked = True
            steps.append({"step": step, "status": "rate_needed" if missing else "not_available",
                          "missing_inputs": missing, "per_case": None, "per_bottle": None, "formula": formula})
            return None
        steps.append({"step": step, "status": "calculated", "missing_inputs": [],
                      "per_case": money(value), "per_bottle": money(value / Decimal(pack)) if pack else None,
                      "formula": formula})
        return value

    fob = landed.get("_fob")
    steps.append({"step": "fob", "status": "calculated" if fob is not None else "not_available",
                  "missing_inputs": [], "per_case": money(fob),
                  "per_bottle": money(fob / Decimal(pack)) if fob is not None and pack else None, "formula": ""})
    cost = add("landed", landed.get("_landed"), [])
    s = inputs or StateInputs(state_code=state_code)

    margin = s.importer_margin_pct
    importer = None
    if cost is not None and margin is not None and ZERO <= margin < HUNDRED:
        importer = cost / (Decimal(1) - margin / HUNDRED)
    importer = add("importer_price", importer, [] if margin is not None else ["importer_margin_pct"],
                   FORMULAS["importer_price"])

    need = [n for n, v in (("state_excise_per_case", s.state_excise_per_case),
                           ("wholesaler_markup_pct", s.wholesaler_markup_pct)) if v is None]
    wholesale = None
    if importer is not None and not need:
        wholesale = (importer + s.state_excise_per_case) * (Decimal(1) + s.wholesaler_markup_pct / HUNDRED)
    wholesale = add("wholesale_price", wholesale, need, FORMULAS["wholesale_price"])

    shelf = None
    if wholesale is not None and s.retailer_markup_pct is not None:
        shelf = wholesale * (Decimal(1) + s.retailer_markup_pct / HUNDRED)
    shelf = add("retail_shelf_price", shelf, [] if s.retailer_markup_pct is not None else ["retailer_markup_pct"],
                FORMULAS["retail_shelf_price"])

    taxed = None
    if shelf is not None and s.sales_tax_pct is not None:
        taxed = shelf * (Decimal(1) + s.sales_tax_pct / HUNDRED)
    if shelf is not None and taxed is None:
        steps.append({"step": "retail_shelf_price_with_tax", "status": "rate_needed",
                      "missing_inputs": ["sales_tax_pct"], "per_case": None, "per_bottle": None,
                      "formula": FORMULAS["retail_shelf_price_with_tax"]})
    else:
        add("retail_shelf_price_with_tax", taxed, ["sales_tax_pct"] if s.sales_tax_pct is None else [],
            FORMULAS["retail_shelf_price_with_tax"])

    missing_all = sorted({m for step in steps for m in step["missing_inputs"]})
    return {
        "sku": landed["sku"], "state_code": state_code, "currency": landed.get("currency"),
        "cost_status": landed.get("status"), "bottles_per_case": pack,
        "steps": steps, "inputs_missing": missing_all, "complete": not missing_all and not blocked,
        "inputs_source_note": s.source_note or None,
        "rates_supplied_by": "company" if inputs else None,
        "legal_rates_supplied_by_lion_bi": False, "draft_only": True, "price_changes_applied": False,
    }


def public_landed(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if not k.startswith("_")}
