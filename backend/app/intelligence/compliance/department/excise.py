"""Excise gallon calculator and excise report drafts (fixed formulas, no AI).

Formulas (exact Decimal):
  wine gallons  = total volume in ml / 3785.411784  (1 US gallon = 231 in^3
                  = 3.785411784 L exactly)
  proof gallons = wine gallons x (ABV x 2) / 100   (proof = 2 x ABV)
  barrels       = wine gallons / 31                (US beer barrel)

Tax amounts use ONLY rates from rulebook entries a person verified. A missing,
unverified or stale rate becomes a blocker; we never guess a rate. Drafts are
for a person to review and file themselves: nothing here files anything.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Iterable, Optional

from .rulebook import Resolution, RulebookError, parse_decimal

ML_PER_US_GALLON = Decimal("3785.411784")
ML_PER_US_FL_OZ = Decimal("29.5735295625")
GALLONS_PER_BARREL = Decimal("31")

CONTAINER_PRESETS_ML: dict[str, Decimal] = {
    "50ml": Decimal("50"),
    "187ml": Decimal("187"),
    "200ml": Decimal("200"),
    "375ml": Decimal("375"),
    "500ml": Decimal("500"),
    "700ml": Decimal("700"),
    "750ml": Decimal("750"),
    "1L": Decimal("1000"),
    "1.5L": Decimal("1500"),
    "1.75L": Decimal("1750"),
    "3L": Decimal("3000"),
    "12oz": Decimal("12") * ML_PER_US_FL_OZ,
    "16oz": Decimal("16") * ML_PER_US_FL_OZ,
}

GALLON_PLACES = Decimal("0.0001")
CENT = Decimal("0.01")
SUPPORTED_STATE_DRAFTS = ("NY", "NJ", "FL")
RATE_UNITS = ("USD_per_wine_gallon", "USD_per_proof_gallon", "USD_per_barrel", "USD_per_liter")
ML_PER_LITER = Decimal("1000")
# Wine kinds some governments tax at their own rate.
_PLACE_NAMES = {"US": "federal", "US-NY": "New York", "US-NJ": "New Jersey", "US-FL": "Florida"}
OWN_RATE_CLASSES = ("sparkling_wine", "carbonated_wine", "cider")


class ExciseError(ValueError):
    pass


def container_ml(value) -> Decimal:
    """Accept a preset name ('750ml', '1.75L', '12oz') or a decimal ml amount."""
    if isinstance(value, str) and value in CONTAINER_PRESETS_ML:
        return CONTAINER_PRESETS_ML[value]
    try:
        ml = parse_decimal(value)
    except RulebookError as exc:
        raise ExciseError(str(exc)) from exc
    if ml is None or ml <= 0:
        raise ExciseError("Container size must be a positive number of ml or a preset")
    return ml


def total_units(*, units=None, cases=None, units_per_case=None) -> Decimal:
    u = parse_decimal(units) if units is not None else None
    c = parse_decimal(cases) if cases is not None else None
    upc = parse_decimal(units_per_case) if units_per_case is not None else None
    count = Decimal("0")
    if c is not None:
        if upc is None or upc <= 0:
            raise ExciseError("units_per_case is required when cases are given")
        count += c * upc
    if u is not None:
        count += u
    if c is None and u is None:
        raise ExciseError("Give units (bottles/cans) and/or cases")
    if count < 0:
        raise ExciseError("Quantity cannot be negative")
    return count


def wine_gallons(container: Decimal, units: Decimal) -> Decimal:
    return (container * units) / ML_PER_US_GALLON


def proof_gallons(wine_gal: Decimal, abv_pct: Decimal) -> Decimal:
    if abv_pct < 0 or abv_pct > 100:
        raise ExciseError("ABV must be between 0 and 100")
    return wine_gal * (abv_pct * 2) / Decimal("100")


def barrels(wine_gal: Decimal) -> Decimal:
    return wine_gal / GALLONS_PER_BARREL


def q_gal(value: Decimal) -> str:
    return str(value.quantize(GALLON_PLACES, rounding=ROUND_HALF_UP))


def q_cent(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def calculate_line(line: dict) -> dict:
    """Pure gallon math for one line; no rates involved."""
    container = container_ml(line.get("container_ml") or line.get("container"))
    units = total_units(units=line.get("units"), cases=line.get("cases"),
                        units_per_case=line.get("units_per_case"))
    abv = parse_decimal(line.get("abv_pct"))
    if abv is None:
        raise ExciseError("abv_pct is required")
    wg = wine_gallons(container, units)
    pg = proof_gallons(wg, abv)
    return {
        "container_ml": str(container),
        "units": str(units),
        "abv_pct": str(abv),
        "wine_gallons": wg,
        "proof_gallons": pg,
        "barrels": barrels(wg),
        "liters": container * units / ML_PER_LITER,
    }


def taxable_quantity(calc: dict, unit: Optional[str]) -> Decimal:
    if unit == "USD_per_wine_gallon":
        return calc["wine_gallons"]
    if unit == "USD_per_proof_gallon":
        return calc["proof_gallons"]
    if unit == "USD_per_barrel":
        return calc["barrels"]
    if unit == "USD_per_liter":
        return calc["liters"]
    raise ExciseError(f"Unsupported rate unit: {unit}")


Resolver = Callable[..., Resolution]


def rate_key(tax_class: Optional[str], jurisdiction: str) -> str:
    """The rate that applies to a kind of product in one place.

    A place with its own published rate for sparkling wine or cider must use
    that rate, so an unconfirmed special rate blocks the line instead of
    quietly taxing it like still wine.
    """
    from app.intelligence.pricing.rate_library import SUGGESTED
    if tax_class in OWN_RATE_CLASSES:
        key = f"excise_rate.{tax_class}"
        if any(r.rule_key == key and r.jurisdiction == jurisdiction for r in SUGGESTED):
            return key
    return "excise_rate"


def _rule_used(rule) -> dict:
    return {
        "rule_id": rule.id, "version": rule.version, "jurisdiction_code": rule.jurisdiction_code,
        "product_category": rule.product_category, "rate": str(rule.value_decimal),
        "rate_unit": rule.value_unit, "source_url": rule.source_url,
        "last_checked_at": rule.last_checked_at.isoformat() if rule.last_checked_at else None,
        "checked_by": rule.checked_by,
    }


def _nyc_tax(calc: dict, category: str, abv: Decimal, resolver: Resolver, on_date: date):
    """New York City's extra tax: ((rule, tax) or None, blocker or None)."""
    if category == "wine" or (category == "spirits" and abv <= 24):
        return None, None  # the city taxes only beer and liquor over 24%
    found = resolver(rule_key="excise_rate_nyc", jurisdiction_code="US-NY", product_category=category,
                     abv_pct=abv, on_date=on_date)
    if not found.usable or found.rule is None or found.rule.value_decimal is None:
        return None, {"reason": "rate_not_verified", "detail": found.reason, "rule_id": None,
                      "source_url": found.rule.source_url if found.rule else None,
                      "message": "Confirm the New York City extra tax before this line can be computed."}
    return (found.rule, taxable_quantity(calc, found.rule.value_unit) * found.rule.value_decimal), None


@dataclass
class DraftRequest:
    scope: str  # federal | state
    state_code: Optional[str]
    period_start: date
    period_end: date
    lines: list[dict]
    source_label: str


def build_excise_draft(req: DraftRequest, resolver: Resolver, *,
                       now: Optional[datetime] = None, blockers_first: Iterable[dict] = ()) -> dict:
    """Build a ready-to-review excise draft. ``resolver(rule_key=..., jurisdiction_code=...,
    product_category=..., abv_pct=..., on_date=...)`` returns a rulebook Resolution."""
    now = now or datetime.now(timezone.utc)
    if req.scope not in ("federal", "state"):
        raise ExciseError("scope must be federal or state")
    if req.scope == "state":
        if req.state_code not in SUPPORTED_STATE_DRAFTS:
            raise ExciseError("State drafts are available for NY, NJ and FL")
        jurisdiction = f"US-{req.state_code}"
    else:
        jurisdiction = "US"
    if req.period_end < req.period_start:
        raise ExciseError("period_end is before period_start")
    first = [dict(b) for b in blockers_first]
    if not req.lines and not first:
        raise ExciseError("No sales/removal lines were given; nothing to report")
    if len(req.lines) > 5000:
        raise ExciseError("Too many lines for one draft (max 5000)")

    out_lines: list[dict] = []
    blockers: list[dict] = first
    rules_used: dict[str, dict] = {}
    totals: dict[str, dict[str, Decimal]] = {}
    grand_tax = Decimal("0")
    for index, raw in enumerate(req.lines, start=1):
        category = raw.get("product_category")
        if category not in ("wine", "spirits", "beer"):
            blockers.append({"line": index, "reason": "unsupported_or_missing_product_category"})
            continue
        if raw.get("line_jurisdiction") and req.scope == "state" \
                and raw["line_jurisdiction"] != req.state_code:
            continue  # sale belongs to another state's report
        try:
            calc = calculate_line(raw)
        except (ExciseError, RulebookError) as exc:
            blockers.append({"line": index, "reason": "invalid_quantity", "detail": str(exc)})
            continue
        abv = Decimal(calc["abv_pct"])
        resolution = resolver(rule_key=rate_key(raw.get("tax_class"), jurisdiction), jurisdiction_code=jurisdiction,
                              product_category=category, abv_pct=abv, on_date=req.period_end)
        entry = {
            "line": index,
            "sku": str(raw.get("sku") or "")[:80],
            "description": str(raw.get("description") or "")[:200],
            "product_category": category,
            "container_ml": calc["container_ml"],
            "units": calc["units"],
            "abv_pct": calc["abv_pct"],
            "wine_gallons": q_gal(calc["wine_gallons"]),
            "proof_gallons": q_gal(calc["proof_gallons"]),
            "liters": q_gal(calc["liters"]),
            "area": str(raw.get("area") or "")[:20],
            "rate": None, "rate_unit": None, "rate_rule_id": None, "city_tax": None, "tax_due": None,
        }
        bucket = totals.setdefault(category, {"wine_gallons": Decimal("0"),
                                              "proof_gallons": Decimal("0"),
                                              "tax_due": Decimal("0")})
        bucket["wine_gallons"] += calc["wine_gallons"]
        bucket["proof_gallons"] += calc["proof_gallons"]
        rule = resolution.rule
        if not resolution.usable or rule is None or rule.value_decimal is None:
            blockers.append({
                "line": index, "reason": "rate_not_verified",
                "detail": resolution.reason,
                "rule_id": rule.id if rule else None,
                "source_url": rule.source_url if rule else None,
                "message": f"Confirm the {_PLACE_NAMES.get(jurisdiction, jurisdiction)} tax rate for "
                           f"{str(raw.get('tax_class') or category).replace('_', ' ')} at {abv.normalize():f}% alcohol, under Rules to confirm.",
            })
            out_lines.append(entry)
            continue
        try:
            qty = taxable_quantity(calc, rule.value_unit)
        except ExciseError as exc:
            blockers.append({"line": index, "reason": "unsupported_rate_unit", "detail": str(exc)})
            out_lines.append(entry)
            continue
        tax = qty * rule.value_decimal
        if raw.get("area") == "NYC" and jurisdiction == "US-NY":
            city, problem = _nyc_tax(calc, category, abv, resolver, req.period_end)
            if problem is not None:
                blockers.append({"line": index, **problem})
                out_lines.append(entry)
                continue
            if city is not None:
                city_rule, city_tax = city
                tax += city_tax
                entry["city_tax"] = str(q_cent(city_tax))
                rules_used[city_rule.id] = _rule_used(city_rule)
        entry.update({"rate": str(rule.value_decimal), "rate_unit": rule.value_unit,
                      "rate_rule_id": rule.id, "tax_due": str(q_cent(tax))})
        bucket["tax_due"] += tax
        grand_tax += tax
        rules_used[rule.id] = _rule_used(rule)
        out_lines.append(entry)

    return {
        "scope": req.scope,
        "jurisdiction_code": jurisdiction,
        "period_start": req.period_start.isoformat(),
        "period_end": req.period_end.isoformat(),
        "source_label": req.source_label[:120],
        "status": "draft",
        "can_mark_ready_for_review": not blockers,
        "lines": out_lines,
        "blockers": blockers,
        "rules_used": sorted(rules_used.values(), key=lambda r: r["rule_id"]),
        "totals": {
            cat: {"wine_gallons": q_gal(v["wine_gallons"]),
                  "proof_gallons": q_gal(v["proof_gallons"]),
                  "tax_due": str(q_cent(v["tax_due"]))}
            for cat, v in sorted(totals.items())
        },
        "grand_total_tax_due": None if blockers else str(q_cent(grand_tax)),
        "generated_at": now.isoformat(),
        "notice": ("DRAFT for review only. Not filed. A person must check every line, the "
                   "rates and the rounding method against the official return before filing "
                   "it themselves. Take out sales the state does not tax, such as sales to other "
                   "licensed wholesalers."),
    }


CSV_COLUMNS = ("line", "sku", "description", "product_category", "container_ml", "units",
               "abv_pct", "wine_gallons", "proof_gallons", "liters", "area", "rate", "rate_unit", "city_tax", "tax_due")


def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    # Neutralize spreadsheet formula injection from imported SKU text.
    if text[:1] in ("=", "+", "-", "@", "\t", "\r") and not _is_number(text):
        return "'" + text
    return text


def _is_number(text: str) -> bool:
    try:
        Decimal(text)
        return True
    except Exception:
        return False


def draft_to_csv(draft: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([f"# {draft.get('notice', '')}"])
    writer.writerow([f"# jurisdiction={draft.get('jurisdiction_code')} period="
                     f"{draft.get('period_start')}..{draft.get('period_end')} "
                     f"status={draft.get('status')}"])
    writer.writerow(CSV_COLUMNS)
    for line in draft.get("lines") or []:
        writer.writerow([_csv_safe(line.get(col)) for col in CSV_COLUMNS])
    for category, total in sorted((draft.get("totals") or {}).items()):
        writer.writerow(["TOTAL", "", "", category, "", "", "", total.get("wine_gallons"),
                         total.get("proof_gallons"), "", "", "", "", "", total.get("tax_due")])
    writer.writerow(["GRAND_TOTAL_TAX_DUE", draft.get("grand_total_tax_due") or "BLOCKED"])
    for blocker in draft.get("blockers") or []:
        writer.writerow(["BLOCKER", blocker.get("line"), _csv_safe(blocker.get("reason")),
                         _csv_safe(blocker.get("source_url")),
                         _csv_safe(blocker.get("message"))])
    return buf.getvalue()


def lines_from_iterable(rows: Iterable[dict]) -> list[dict]:
    return [dict(r) for r in rows]
