"""Year-over-year sales report facts.

Turns billed QuickBooks invoices for a period and the same period one year
earlier into compact *facts* (one per invoice line) that the UI can group by
customer, brand, rep or product and filter instantly without re-reading
QuickBooks. Every amount stays a Decimal until it is converted to cents.

What counts as a sale here: product lines on non-void, non-draft invoices.
Invoice-level discounts, credit memos and refunds are not netted out; the
response says so in ``basis`` so no one mistakes this for net revenue.
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable

EXCLUDED_STATUSES = frozenset({
    "void", "voided", "cancelled", "canceled", "deleted", "draft", "refunded",
})
UNASSIGNED_REP = ""          # rep index 0 is always "no rep on the invoice"
MAX_RANGE_DAYS = 366
CENT = Decimal("0.01")


def same_day_last_year(day: date) -> date:
    """The same calendar day one year earlier (Feb 29 -> Feb 28)."""
    year = day.year - 1
    return day.replace(year=year, day=min(day.day, monthrange(year, day.month)[1]))


def prior_period(start: date, end: date) -> tuple[date, date]:
    return same_day_last_year(start), same_day_last_year(end)


def validate_period(start: date, end: date, *, today: date) -> None:
    if end < start:
        raise ValueError("Period end is before its start")
    if end > today:
        raise ValueError("Period cannot end in the future")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ValueError("Period is longer than one year")


def _field(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, (bool, float)):
        # Floats may already be rounded; connectors hand us Decimal or str.
        if isinstance(value, float):
            try:
                value = Decimal(str(value))
            except InvalidOperation:
                return None
            return value if value.is_finite() else None
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _cents(amount: Decimal) -> int:
    return int((amount / CENT).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _clean(text: Any, limit: int) -> str:
    raw = "" if text is None else str(text)
    return " ".join("".join(ch if ch.isprintable() else " " for ch in raw).split())[:limit]


@dataclass
class _Index:
    """Stable small-integer ids so facts stay compact on the wire."""
    keys: list[str]
    lookup: dict[str, int]

    @classmethod
    def new(cls, *seed: str) -> "_Index":
        index = cls([], {})
        for key in seed:
            index.add(key)
        return index

    def add(self, key: str) -> int:
        if key not in self.lookup:
            self.lookup[key] = len(self.keys)
            self.keys.append(key)
        return self.lookup[key]


def build_sales_facts(
    *,
    current_invoices: Iterable[Any],
    prior_invoices: Iterable[Any],
    current: tuple[date, date],
    prior: tuple[date, date],
    items: dict[str, dict],
    brand_overrides: dict[str, str | None],
) -> dict:
    """Return compact facts plus lookup tables for customers, products and reps.

    Fact layout: [period, invoice, customer, product, rep, sales_cents, qty, day]
    where period is 0 = current, 1 = same period last year, and day counts from
    0 at the first day of that fact's own period.
    """
    customers = _Index.new()
    customer_names: dict[str, str] = {}
    products = _Index.new()
    reps = _Index.new(UNASSIGNED_REP)
    invoices = _Index.new()
    facts: list[list] = []
    quality = {
        "invoices_used": 0, "invoices_excluded_status": 0, "invoices_outside_period": 0,
        "invoices_duplicate": 0, "lines_skipped": 0, "lines_without_rep": 0,
    }
    seen: set[tuple[int, str]] = set()
    items = dict(items)  # local copy; unknown invoice items are added below

    for period_flag, rows, (start, end) in (
        (0, current_invoices, current), (1, prior_invoices, prior),
    ):
        for invoice in rows:
            invoice_id = _clean(_field(invoice, "id") or _field(invoice, "qb_id"), 64)
            day = _field(invoice, "date")
            status = str(_field(invoice, "status") or "").strip().lower()
            if status in EXCLUDED_STATUSES:
                quality["invoices_excluded_status"] += 1
                continue
            if not invoice_id or not isinstance(day, date) or not start <= day <= end:
                quality["invoices_outside_period"] += 1
                continue
            if (period_flag, invoice_id) in seen:
                quality["invoices_duplicate"] += 1
                continue
            seen.add((period_flag, invoice_id))
            customer_id = _clean(_field(invoice, "customer_id"), 64)
            if not customer_id:
                quality["lines_skipped"] += len(_field(invoice, "line_items") or [])
                continue
            customer_names.setdefault(customer_id, _clean(_field(invoice, "customer_name"), 120) or customer_id)
            rep_name = _clean(_field(invoice, "sales_rep"), 80)
            quality["invoices_used"] += 1
            inv_index = invoices.add(f"{period_flag}:{invoice_id}")
            cust_index = customers.add(customer_id)
            rep_index = reps.add(rep_name) if rep_name else 0
            for line in _field(invoice, "line_items") or []:
                if not isinstance(line, dict):
                    quality["lines_skipped"] += 1
                    continue
                item_id = _clean(line.get("item_id"), 64)
                amount = _decimal(line.get("amount"))
                qty = _decimal(line.get("quantity"))
                if not item_id or amount is None:
                    quality["lines_skipped"] += 1
                    continue
                if not rep_name:
                    quality["lines_without_rep"] += 1
                if item_id not in items:
                    items[item_id] = {
                        "name": _clean(line.get("name"), 120) or item_id, "sku": "", "brand": None,
                    }
                facts.append([
                    period_flag, inv_index, cust_index, products.add(item_id), rep_index,
                    _cents(amount), float(qty) if qty is not None else 0.0,
                    (day - start).days,
                ])

    product_rows = []
    brand_from = {"override": 0, "quickbooks": 0, "none": 0}
    for item_id in products.keys:
        info = items.get(item_id) or {}
        override = brand_overrides.get(item_id)
        auto = info.get("brand")
        if override:
            brand, source = override, "override"
        elif auto:
            brand, source = auto, "quickbooks"
        else:
            brand, source = "", "none"
        brand_from[source] += 1
        product_rows.append({
            "id": item_id, "name": _clean(info.get("name"), 120) or item_id,
            "sku": _clean(info.get("sku"), 60), "brand": _clean(brand, 80),
            "brand_source": source, "auto_brand": _clean(auto, 80) or None,
        })

    return {
        "period": {"start": current[0].isoformat(), "end": current[1].isoformat()},
        "prior_period": {"start": prior[0].isoformat(), "end": prior[1].isoformat()},
        "fact_columns": ["period", "invoice", "customer", "product", "rep", "sales_cents", "qty", "day"],
        "facts": facts,
        "customers": [{"id": cid, "name": customer_names.get(cid, cid)} for cid in customers.keys],
        "products": product_rows,
        "reps": reps.keys,
        "invoice_count": len(invoices.keys),
        "quality": {**quality, "products_brand_source": brand_from},
        "basis": (
            "Invoiced product lines on non-void invoices, before invoice-level discounts, "
            "credit memos and refunds."
        ),
    }
