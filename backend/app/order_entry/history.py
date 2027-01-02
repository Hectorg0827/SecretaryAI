"""What one customer bought before, so a new order starts from their usual products."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable, Mapping

from app.intelligence.sales_ops.common import as_date, clean, dec, field
from app.intelligence.sales_ops.facts import EXCLUDED_STATUSES

DAYS = 365


def _whole(value: Decimal) -> str:
    return format(value.normalize(), "f")


def past_products(invoices: Iterable[Any], customer_id: str, catalog: Mapping[str, Mapping[str, Any]]) -> dict:
    """Products with the quantity and day of their latest sale, and the latest invoice as a whole.

    Quantities only: no price, amount or cost leaves here. Discounts, freight and
    products QuickBooks no longer sells are not offered.
    """
    orders: dict[str, dict] = {}
    for invoice in invoices or []:
        ref, day = clean(field(invoice, "qb_id") or field(invoice, "id"), 64), as_date(field(invoice, "date"))
        if (not ref or day is None or ref in orders or clean(field(invoice, "customer_id"), 64) != customer_id
                or str(field(invoice, "status") or "").strip().lower() in EXCLUDED_STATUSES):
            continue
        sold: dict[str, Decimal] = {}
        for line in field(invoice, "line_items") or []:
            item, qty = clean(line.get("item_id"), 64), dec(line.get("quantity"))
            if item in catalog and qty is not None and qty > 0:
                sold[item] = sold.get(item, Decimal("0")) + qty
        if sold:
            orders[ref] = {"day": day, "ref": ref, "sold": sold}
    newest = sorted(orders.values(), key=lambda o: (o["day"], len(o["ref"]), o["ref"]), reverse=True)
    seen: dict[str, dict] = {}
    for order in newest:
        for item, qty in order["sold"].items():
            row = seen.setdefault(item, {"item_id": item, "name": catalog[item]["name"], "sku": catalog[item]["sku"],
                                         "last_qty": _whole(qty), "last_day": order["day"].isoformat(), "times": 0})
            row["times"] += 1
    last = newest[0] if newest else None
    return {
        "products": sorted(seen.values(), key=lambda r: (-r["times"], r["name"].casefold())),
        "last_order": {"day": last["day"].isoformat(),
                       "lines": [{"item_id": i, "qty": _whole(q)} for i, q in last["sold"].items()]} if last else None,
    }
