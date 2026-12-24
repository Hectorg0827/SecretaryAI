"""Connected-data reader shared by the brand, portfolio and purchasing insights.

Reads the tenant's QuickBooks inventory and invoices (required: a failed read
is HTTP 503, never an empty analysis) plus optional enrichments: customers
(state/territory), item brand hints, purchase orders (supplier and cost
history), the owner's brand overrides and customer channels. An optional
source that fails is named in ``gaps`` and its dimension is shown as unknown
instead of guessed.

QuickBooks has no brand field: a product's brand is the owner's override,
else its QuickBooks parent item/category, else the product itself
(``brand_source`` says which). A product's supplier is the vendor on its
latest QuickBooks purchase order. Quantities are QuickBooks units as sold
(normally cases); money is the QuickBooks home currency, not reconciled.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from app.api.insights._common import read_source, row_value
from app.api.insights._product_sales import (
    _EXCLUDED_STATUSES, Product, _invoice_date, _matcher, load_catalog, to_decimal,
)

log = logging.getLogger(__name__)
ZERO = Decimal("0")
MAX_DAYS = 800


@dataclass(frozen=True)
class Fact:
    invoice_id: str
    day: date
    account_id: str
    item_id: str
    brand: str
    cases: Decimal        # signed: credit lines are negative
    net_sales: Decimal    # signed
    state: str
    invoice_number: str = ""  # the number printed on the invoice, when QuickBooks has one


@dataclass(frozen=True)
class POLine:
    po_id: str
    vendor: str
    day: date
    item_id: str
    item_name: str
    quantity: Decimal | None
    unit_cost: Decimal | None
    amount: Decimal | None


@dataclass
class BrandDataset:
    company_id: str
    today: date
    window_start: date
    read_at: datetime
    catalog: dict[str, Product]
    brand_of: dict[str, str]
    brand_source: dict[str, str]
    supplier_of: dict[str, str]
    facts: list[Fact]
    customers: dict[str, dict]           # id -> {"name", "state", "channel"}
    po_lines: list[POLine]
    gaps: list[str] = field(default_factory=list)
    rows_skipped: int = 0
    lines_not_in_catalog: int = 0

    def facts_between(self, start: date, end: date) -> list[Fact]:
        return [f for f in self.facts if start <= f.day <= end]

    def unit_cost(self, item_id: str) -> Decimal | None:
        product = self.catalog.get(item_id)
        return product.unit_cost if product else None

    def basis(self) -> dict:
        counts: dict[str, int] = {}
        for source in self.brand_source.values():
            counts[source] = counts.get(source, 0) + 1
        return {
            "source_system": "quickbooks",
            "as_of": self.read_at.isoformat(),
            "window": {"start": self.window_start.isoformat(), "end": self.today.isoformat()},
            "currency": "QuickBooks home currency",
            "unit_of_measure": "QuickBooks quantity as sold (normally cases)",
            "accounting_reconciled": False,
            "brand_source_counts": counts,
            "gaps": sorted(set(self.gaps)),
            "rows_skipped": self.rows_skipped,
            "lines_not_in_catalog": self.lines_not_in_catalog,
        }


async def _optional(call, gap: str, gaps: list[str]) -> Any:
    try:
        return await call
    except Exception:
        log.warning("Optional brand data source unavailable")
        gaps.append(gap)
        return None


def _db_rows(db, table: str, columns: str, company_id: str, gap: str, gaps: list[str]) -> list[dict]:
    if db is None:
        gaps.append(gap)
        return []
    try:
        rows = db.table(table).select(columns).eq("company_id", company_id).limit(20000).execute().data
    except Exception:
        log.warning("Optional brand data table unavailable")
        gaps.append(gap)
        return []
    if not isinstance(rows, list):
        gaps.append(gap)
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("company_id", company_id) == company_id]


def _clean_text(value: Any, limit: int = 80) -> str:
    return " ".join(str(value or "").split())[:limit]


def parse_po_lines(purchase_orders: Any, catalog: dict[str, Product]) -> tuple[list[POLine], int]:
    """QuickBooks purchase-order item lines; unreadable lines are counted."""
    lines: list[POLine] = []
    skipped = 0
    if not isinstance(purchase_orders, list):
        return lines, skipped
    by_name = {p.name.strip().casefold(): p.item_id for p in catalog.values() if p.name.strip()}
    for po in purchase_orders:
        vendor = _clean_text(row_value(po, "vendor_name") or row_value(po, "vendor_id"), 120)
        day = _invoice_date(row_value(po, "date"))
        raw_lines = row_value(po, "line_items")
        po_id = str(row_value(po, "qb_id") or row_value(po, "id") or "")
        if not vendor or day is None or not isinstance(raw_lines, list) or not po_id:
            skipped += 1
            continue
        for raw in raw_lines:
            if not isinstance(raw, dict):
                skipped += 1
                continue
            detail = raw.get("ItemBasedExpenseLineDetail")
            if not isinstance(detail, dict):
                continue  # account-based expense lines carry no item
            ref = detail.get("ItemRef") if isinstance(detail.get("ItemRef"), dict) else {}
            item_id = str(ref.get("value") or "").strip()
            name = _clean_text(ref.get("name"), 120)
            if item_id not in catalog:
                item_id = by_name.get(name.casefold(), item_id)
            if not item_id:
                skipped += 1
                continue
            lines.append(POLine(
                po_id=po_id, vendor=vendor, day=day, item_id=item_id, item_name=name,
                quantity=to_decimal(detail.get("Qty")), unit_cost=to_decimal(detail.get("UnitPrice")),
                amount=to_decimal(raw.get("Amount")),
            ))
    return lines, skipped


async def load_brand_dataset(adapter, db, company_id: str, *, days: int,
                             today: date | None = None, with_purchases: bool = True) -> BrandDataset:
    if not 1 <= days <= MAX_DAYS:
        raise ValueError("Unsupported window")
    today = today or date.today()
    gaps: list[str] = []
    inventory = await read_source(adapter.get_inventory_merged(), source_name="Inventory data")
    invoices = await read_source(adapter.get_orders_last_n_days(days), source_name="Sales history")
    if not isinstance(inventory, list) or not isinstance(invoices, list):
        raise HTTPException(status_code=503, detail="Connected data is unavailable; no analysis was produced")
    read_at = datetime.now(timezone.utc)
    catalog, skipped = load_catalog(inventory)

    customers: dict[str, dict] = {}
    raw_customers = await _optional(adapter.get_all_customers(), "customer_states_unavailable", gaps)
    if isinstance(raw_customers, list):
        for customer in raw_customers:
            cid = row_value(customer, "qb_id") or row_value(customer, "id")
            if isinstance(cid, str) and cid.strip():
                customers[cid.strip()] = {
                    "name": _clean_text(row_value(customer, "name"), 120),
                    "state": _clean_text(row_value(customer, "state"), 40).upper(),
                    "channel": "",
                }
    elif "customer_states_unavailable" not in gaps:
        gaps.append("customer_states_unavailable")

    hints = await _optional(adapter.get_item_brand_hints(), "brand_hints_unavailable", gaps) \
        if hasattr(adapter, "get_item_brand_hints") else None
    if not isinstance(hints, dict):
        hints = {}
        if "brand_hints_unavailable" not in gaps:
            gaps.append("brand_hints_unavailable")
    overrides = {
        str(row["item_id"]): _clean_text(row.get("brand"))
        for row in _db_rows(db, "product_brand_overrides", "company_id,item_id,brand", company_id,
                            "brand_overrides_unavailable", gaps)
        if row.get("item_id") and row.get("brand")
    }
    brand_of: dict[str, str] = {}
    brand_source: dict[str, str] = {}
    for item_id, product in catalog.items():
        hint = hints.get(item_id) if isinstance(hints.get(item_id), dict) else {}
        auto = _clean_text(hint.get("brand"))
        if overrides.get(item_id):
            brand_of[item_id], brand_source[item_id] = overrides[item_id], "override"
        elif auto:
            brand_of[item_id], brand_source[item_id] = auto, "quickbooks"
        else:
            brand_of[item_id] = _clean_text(product.name, 80) or item_id
            brand_source[item_id] = "product"

    for row in _db_rows(db, "customer_channel_assignments", "company_id,customer_id,channel", company_id,
                        "customer_channels_unavailable", gaps):
        cid = str(row.get("customer_id") or "")
        if cid in customers and row.get("channel"):
            customers[cid]["channel"] = str(row["channel"])

    po_lines: list[POLine] = []
    supplier_of: dict[str, str] = {}
    if with_purchases:
        pos = await _optional(adapter.get_purchase_orders(), "purchase_orders_unavailable", gaps)
        if isinstance(pos, list):
            po_lines, po_skipped = parse_po_lines(pos, catalog)
            skipped += po_skipped
            for line in sorted(po_lines, key=lambda l: (l.day, l.po_id)):
                supplier_of[line.item_id] = line.vendor
        elif "purchase_orders_unavailable" not in gaps:
            gaps.append("purchase_orders_unavailable")

    match = _matcher(catalog)
    facts: list[Fact] = []
    seen: set[str] = set()
    not_in_catalog = 0
    window_start = date.fromordinal(today.toordinal() - days + 1)
    for invoice in invoices:
        source_id = row_value(invoice, "qb_id") or row_value(invoice, "id")
        customer = row_value(invoice, "customer_id")
        day = _invoice_date(row_value(invoice, "date"))
        lines = row_value(invoice, "line_items")
        if (not isinstance(source_id, str) or not source_id.strip() or not isinstance(customer, str)
                or not customer.strip() or day is None or not isinstance(lines, list) or source_id in seen):
            skipped += 1
            continue
        seen.add(source_id)
        if str(row_value(invoice, "status") or "").strip().casefold() in _EXCLUDED_STATUSES:
            continue
        if not window_start <= day <= today:
            continue
        state = customers.get(customer, {}).get("state", "")
        for line in lines:
            if not isinstance(line, dict):
                skipped += 1
                continue
            item_id = match(line)
            if item_id is None:
                not_in_catalog += 1
                continue
            quantity, amount = to_decimal(line.get("quantity")), to_decimal(line.get("amount"))
            if quantity is None or amount is None:
                skipped += 1
                continue
            facts.append(Fact(source_id, day, customer, item_id, brand_of[item_id], quantity, amount, state,
                              _clean_text(row_value(invoice, "number"), 40)))

    return BrandDataset(
        company_id=company_id, today=today, window_start=window_start, read_at=read_at,
        catalog=catalog, brand_of=brand_of, brand_source=brand_source, supplier_of=supplier_of,
        facts=facts, customers=customers, po_lines=po_lines, gaps=gaps,
        rows_skipped=skipped, lines_not_in_catalog=not_in_catalog,
    )


def month_starts(today: date, months: int) -> list[date]:
    """First day of each of the last ``months`` calendar months, oldest first."""
    result = []
    year, month = today.year, today.month
    for _ in range(months):
        result.append(date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(result))


def quarter_bounds(year: int, quarter: int) -> tuple[date, date]:
    if not 1 <= quarter <= 4:
        raise ValueError("Quarter must be 1-4")
    start = date(year, 3 * quarter - 2, 1)
    end_month = 3 * quarter
    end = date(year + (end_month // 12), end_month % 12 + 1, 1)
    return start, date.fromordinal(end.toordinal() - 1)


def previous_quarter(year: int, quarter: int) -> tuple[int, int]:
    return (year, quarter - 1) if quarter > 1 else (year - 1, 4)


def last_completed_quarter(today: date) -> tuple[int, int]:
    return previous_quarter(today.year, (today.month - 1) // 3 + 1)


def num(value: Decimal | None, places: int = 2) -> float | None:
    """JSON number for a Decimal (rounded for display only)."""
    return None if value is None else float(round(value, places))
