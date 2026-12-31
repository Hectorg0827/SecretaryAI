"""Landed cost from the FOB price alone, using only confirmed rates.

The company enters FOB; everything the law sets is looked up and calculated:

  customs duty        = rate x liters, or rate % x FOB
  extra tariff        = rate % x FOB, or a top-up so duty + tariff = rate %
  processing fee      = rate % x FOB, within the per-entry minimum and maximum
  harbor fee          = rate % x FOB
  federal excise tax  = rate x gallons / proof gallons / barrels
  state excise tax    = the same, for the state being priced (kept separate)

Freight and other commercial costs come from the product card or the company's
default. A rate that is missing, unconfirmed or overdue for re-checking makes
the result incomplete and names it. Exact Decimal; nothing is guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Mapping, Optional

from app.intelligence.compliance.department.excise import proof_gallons, wine_gallons
from app.intelligence.compliance.department.rulebook import Resolution
from app.intelligence.pricing.integrity import to_decimal
from app.intelligence.pricing.rate_library import TAX_CLASS_CATEGORY, country_label, tariff_code

ZERO = Decimal("0")
HUNDRED = Decimal("100")
Resolver = Callable[..., Resolution]

_OWN_EXCISE_KEY = {"sparkling_wine", "carbonated_wine", "cider"}


def q4(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Line:
    component: str
    label: str
    amount: Decimal
    how: str
    rule_id: Optional[str] = None
    source_url: Optional[str] = None

    def public(self) -> dict:
        return {"component": self.component, "label": self.label, "amount": str(q4(self.amount)),
                "how": self.how, "rule_id": self.rule_id, "source_url": self.source_url}


CARD_FIELDS = (("tax_class", "product type"), ("abv_pct", "alcohol %"), ("bottle_ml", "bottle size"),
               ("bottles_per_case", "bottles per case"), ("origin_country", "country of origin"),
               ("fob_per_case", "FOB price"))


def missing_card_fields(card: Mapping) -> list[str]:
    return [label for name, label in CARD_FIELDS if card.get(name) in (None, "")]


def _quantity(unit: str, liters: Decimal, wine_gal: Decimal, abv: Decimal) -> tuple[Decimal, str]:
    if unit == "USD_per_liter":
        return liters, "liters"
    if unit == "USD_per_wine_gallon":
        return wine_gal, "gallons"
    if unit == "USD_per_proof_gallon":
        return proof_gallons(wine_gal, abv), "proof gallons"
    if unit == "USD_per_barrel":
        return wine_gal / Decimal(31), "barrels"
    raise ValueError(f"Unsupported rate unit: {unit}")


def calculate_landed(card: Mapping, resolver: Resolver, *, state: Optional[str], on_date: date,
                     defaults: Optional[Mapping] = None) -> dict:
    """Full cost build-up for one product. ``resolver`` is a rulebook resolver
    already bound to the company. Never raises for missing data."""
    defaults = defaults or {}
    missing = missing_card_fields(card)
    if missing:
        return {"complete": False, "missing_details": missing, "rates_needed": [], "lines": [],
                "landed_per_case": None, "state_excise_per_case": None, "total_per_case": None, "notes": []}
    fob, abv = to_decimal(card["fob_per_case"]), to_decimal(card["abv_pct"])
    ml, pack = to_decimal(card["bottle_ml"]), int(card["bottles_per_case"])
    tax_class, country = str(card["tax_class"]), str(card["origin_country"]).upper()
    if None in (fob, abv, ml) or fob <= 0 or ml <= 0 or pack <= 0 or tax_class not in TAX_CLASS_CATEGORY:
        return {"complete": False, "missing_details": ["valid product details"], "rates_needed": [], "lines": [],
                "landed_per_case": None, "state_excise_per_case": None, "total_per_case": None, "notes": []}
    category = TAX_CLASS_CATEGORY[tax_class]
    case_ml = ml * pack
    liters, wine_gal = case_ml / Decimal(1000), wine_gallons(ml, Decimal(pack))
    lines = [Line("product", "FOB price", fob, "You entered this")]
    needed: list[dict] = []
    notes: list[str] = []

    def rate(rule_key: str, what: str, jurisdiction: str = "US"):
        found = resolver(rule_key=rule_key, jurisdiction_code=jurisdiction, product_category=category,
                         abv_pct=abv, on_date=on_date)
        rule = found.rule
        if not found.usable or rule is None or rule.value_decimal is None or (
                jurisdiction != "US" and rule.jurisdiction_code != jurisdiction):
            needed.append({"rule_key": rule_key, "jurisdiction": jurisdiction, "category": category,
                           "what": what, "reason": found.reason})
            return None
        return rule

    def pct(value: Decimal) -> str:
        return f"{value.normalize():f}%"

    imported = country != "US"
    if imported:
        duty = ZERO
        base = rate(f"duty.{tax_class}", "Customs duty")
        if base is not None:
            if base.value_unit == "percent_of_value":
                duty, how = fob * base.value_decimal / HUNDRED, f"{pct(base.value_decimal)} of FOB"
            else:
                qty, unit = _quantity(base.value_unit, liters, wine_gal, abv)
                duty, how = qty * base.value_decimal, f"${base.value_decimal.normalize():f} x {q4(qty).normalize():f} {unit}"
            if card.get("trade_agreement") and duty > 0:
                duty, how = ZERO, "Free: you marked this product as qualifying for a trade agreement"
                notes.append("Duty is free only with a valid trade-agreement claim on the customs entry.")
            lines.append(Line("duty", "Customs duty", duty, how, base.id, base.source_url))
        extra = rate(f"tariff.additional.{tariff_code(country)}", f"Tariff for {country_label(country)}")
        if extra is not None and base is not None:
            target = fob * extra.value_decimal / HUNDRED
            if (extra.value_json or {}).get("method") == "floor":
                amount = max(target - duty, ZERO)
                how = f"Tops duty up to {pct(extra.value_decimal)} of FOB"
            else:
                amount, how = target, f"{pct(extra.value_decimal)} of FOB"
            lines.append(Line("tariff", f"Tariff ({country_label(country)})", amount, how, extra.id, extra.source_url))
        mpf = rate("fee.mpf", "Customs processing fee")
        if mpf is not None:
            amount, how = fob * mpf.value_decimal / HUNDRED, f"{pct(mpf.value_decimal)} of FOB"
            cases = to_decimal(card.get("shipment_cases") or defaults.get("default_shipment_cases"))
            low, high = (to_decimal((mpf.value_json or {}).get(k)) for k in ("min_per_entry", "max_per_entry"))
            if cases and cases > 0:
                entry = amount * cases
                if low is not None and entry < low:
                    amount, how = low / cases, f"${low} minimum per shipment of {cases.normalize():f} cases"
                elif high is not None and entry > high:
                    amount, how = high / cases, f"${high} maximum per shipment of {cases.normalize():f} cases"
            else:
                notes.append("Enter the usual cases per shipment to apply the processing fee's minimum and maximum.")
            lines.append(Line("customs_fee", "Customs processing fee", amount, how, mpf.id, mpf.source_url))
        hmf = rate("fee.hmf", "Harbor fee")
        if hmf is not None:
            lines.append(Line("harbor_fee", "Harbor fee", fob * hmf.value_decimal / HUNDRED,
                              f"{pct(hmf.value_decimal)} of FOB", hmf.id, hmf.source_url))

    def excise(jurisdiction: str, label: str, component: str) -> Optional[Line]:
        if category == "non_alcoholic":
            return Line(component, label, ZERO, "Not an alcohol product")
        key = "excise_rate"
        if tax_class in _OWN_EXCISE_KEY:
            own = resolver(rule_key=f"excise_rate.{tax_class}", jurisdiction_code=jurisdiction,
                           product_category=category, abv_pct=abv, on_date=on_date)
            # A state with no special line taxes this class like other wine;
            # the federal rates always differ, so there it must be confirmed.
            if jurisdiction == "US" or (own.rule is not None and own.rule.jurisdiction_code == jurisdiction):
                key = f"excise_rate.{tax_class}"
        rule = rate(key, label, jurisdiction)
        if rule is None:
            return None
        qty, unit = _quantity(rule.value_unit, liters, wine_gal, abv)
        return Line(component, label, qty * rule.value_decimal,
                    f"${rule.value_decimal.normalize():f} x {q4(qty).normalize():f} {unit}", rule.id, rule.source_url)

    federal = excise("US", "Federal excise tax", "excise")
    if federal:
        lines.append(federal)
    for name, default, component, label in (
            ("freight_per_case", "default_freight_per_case", "international_freight", "Freight"),
            ("other_cost_per_case", "default_other_per_case", "customs_brokerage", "Broker and other costs")):
        value, how = to_decimal(card.get(name)), "From the product card"
        if value is None:
            value, how = to_decimal(defaults.get(default)), "Your company default"
        if value is None:
            if component == "international_freight" and imported:
                notes.append("No freight cost is set, so it is not included.")
            continue
        lines.append(Line(component, label, value, how))

    state_line = excise(f"US-{state}", f"{state} excise tax", "state_excise") if state else None
    # Add the amounts as shown, so the total always equals its lines.
    landed = sum((q4(line.amount) for line in lines), ZERO)
    complete = not needed
    state_amount = q4(state_line.amount) if state_line else (ZERO if not state else None)
    total = landed + state_amount if complete and state_amount is not None else None
    return {
        "complete": complete, "missing_details": [], "rates_needed": needed,
        "lines": [line.public() for line in lines] + ([state_line.public()] if state_line else []),
        "landed_per_case": str(q4(landed)) if complete or not [n for n in needed if n["jurisdiction"] == "US"] else None,
        "state_excise_per_case": str(q4(state_amount)) if state_line else None,
        "total_per_case": str(q4(total)) if total is not None else None,
        "total_per_bottle": str(q4(total / pack)) if total is not None else None,
        "notes": notes,
    }


# Several calculator lines share one accounting component in the price book.
_BOOK_COMPONENT = {"tariff": "duty", "customs_fee": "other_taxes", "harbor_fee": "other_taxes",
                   "state_excise": "excise"}


def book_cost_lines(lines: list[dict]) -> list[dict]:
    """Merge calculator lines into the price book's cost components (exact)."""
    totals: dict[str, Decimal] = {}
    for line in lines:
        name = _BOOK_COMPONENT.get(line["component"], line["component"])
        totals[name] = totals.get(name, ZERO) + Decimal(line["amount"])
    return [{"component": name, "amount": str(amount)} for name, amount in sorted(totals.items())]


def price_options(*, old_cost: Optional[Decimal], new_cost: Decimal, old_price: Optional[Decimal],
                  target_margin_pct: Optional[Decimal]) -> dict:
    """Three ways to react to a cost change, plus the margin each leaves."""
    cent = Decimal("0.01")

    def option(price: Decimal) -> dict:
        price = price.quantize(cent, rounding=ROUND_HALF_UP)
        margin = HUNDRED * (price - new_cost) / price if price > 0 else ZERO
        return {"price": str(price), "margin_pct": str(margin.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))}

    out: dict = {}
    if old_price is not None and old_price > 0:
        out["hold_price"] = option(old_price)
        if old_cost is not None:
            out["pass_through"] = option(old_price + (new_cost - old_cost))
            margin = (old_price - old_cost) / old_price
            if ZERO <= margin < 1:
                out["keep_margin"] = option(new_cost / (1 - margin))
    if target_margin_pct is not None and ZERO <= target_margin_pct < HUNDRED:
        out["target_margin"] = option(new_cost / (1 - target_margin_pct / HUNDRED))
    out["recommended"] = next((k for k in ("keep_margin", "target_margin") if k in out), None)
    return out
