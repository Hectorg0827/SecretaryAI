"""Supplier histories from the purchasing ledger plus QuickBooks PO costs.

Reads the tenant's own approved purchase orders, posted receipts and
inspected receipt lines (``purchasing_*`` / ``warehouse_receipt_*``), the
promised lead times in ``supplier_profiles`` and the unit costs on
QuickBooks purchase orders. Every query filters by the caller's company_id.
A failed ledger read raises (the endpoint answers 503); bad rows are skipped
and counted.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.api.insights._brand_data import POLine
from app.api.insights._product_sales import to_decimal
from app.api.insights._supply_chain_sources import as_datetime
from app.intelligence.brands.supplier_performance import (
    POHistory, PriceObservation, ReceiptQuality, SupplierHistory,
)

MAX_ORDERS = 500
CHUNK = 100
MAX_CHILD_ROWS = 10000
ZERO = Decimal("0")


def _rows(query) -> list:
    data = getattr(query.execute(), "data", None)
    if not isinstance(data, list):
        raise ValueError("Purchasing query returned no row list")
    return data


def _chunked(make, ids: list[str]) -> list:
    rows: list = []
    for start in range(0, len(ids), CHUNK):
        rows.extend(_rows(make(ids[start:start + CHUNK])))
        if len(rows) > MAX_CHILD_ROWS:
            raise ValueError("Purchasing records exceed the supported page")
    return rows


def read_supplier_histories(db, company_id: str, po_lines: list[POLine]) -> tuple[dict[str, SupplierHistory], int]:
    skipped = 0
    histories: dict[str, SupplierHistory] = {}

    def history(name: str) -> SupplierHistory:
        key = " ".join(name.split())
        found = next((h for k, h in histories.items() if k.casefold() == key.casefold()), None)
        if found is None:
            found = histories[key] = SupplierHistory(supplier=key)
        return found

    orders = _rows(db.table("purchasing_orders").select("id,company_id,supplier_ref,status,approved_at")
                   .eq("company_id", company_id).neq("status", "draft")
                   .order("created_at", desc=True).limit(MAX_ORDERS))
    by_id: dict[str, dict] = {}
    for order in orders:
        if (not isinstance(order, dict) or not order.get("id") or not str(order.get("supplier_ref") or "").strip()
                or order.get("company_id", company_id) != company_id):
            skipped += 1
            continue
        by_id[str(order["id"])] = order
    ids = list(by_id)
    lines = _chunked(lambda c: db.table("purchasing_order_lines").select("po_id,qty_ordered,qty_received")
                     .eq("company_id", company_id).in_("po_id", c).limit(MAX_CHILD_ROWS + 1), ids) if ids else []
    receipts = _chunked(lambda c: db.table("warehouse_receipt_documents").select("id,po_id,posted_at")
                        .eq("company_id", company_id).in_("po_id", c).limit(MAX_CHILD_ROWS + 1), ids) if ids else []
    receipt_po: dict[str, str] = {}
    first_receipt: dict[str, datetime] = {}
    for receipt in receipts:
        posted = as_datetime(receipt.get("posted_at")) if isinstance(receipt, dict) else None
        po_id = str(receipt.get("po_id")) if isinstance(receipt, dict) else ""
        if posted is None or po_id not in by_id or not receipt.get("id"):
            skipped += 1
            continue
        receipt_po[str(receipt["id"])] = po_id
        if po_id not in first_receipt or posted < first_receipt[po_id]:
            first_receipt[po_id] = posted
    receipt_ids = list(receipt_po)
    receipt_lines = _chunked(
        lambda c: db.table("warehouse_receipt_lines").select("receipt_id,accepted_qty,damaged_qty,quarantined_qty")
        .eq("company_id", company_id).in_("receipt_id", c).limit(MAX_CHILD_ROWS + 1), receipt_ids,
    ) if receipt_ids else []

    qty: dict[str, list[Decimal]] = {}
    for line in lines:
        ordered = to_decimal(line.get("qty_ordered")) if isinstance(line, dict) else None
        received = to_decimal(line.get("qty_received")) if isinstance(line, dict) else None
        po_id = str(line.get("po_id")) if isinstance(line, dict) else ""
        if po_id not in by_id or ordered is None or received is None or ordered <= 0 or not ZERO <= received <= ordered:
            skipped += 1
            continue
        totals = qty.setdefault(po_id, [ZERO, ZERO])
        totals[0] += ordered
        totals[1] += received
    for po_id, order in by_id.items():
        ordered, received = qty.get(po_id, [ZERO, ZERO])
        history(str(order["supplier_ref"])).orders.append(POHistory(
            po_id=po_id, approved_at=as_datetime(order.get("approved_at")),
            first_receipt_at=first_receipt.get(po_id), qty_ordered=ordered, qty_received=received,
            closed=order.get("status") == "received",
        ))
    for line in receipt_lines:
        if not isinstance(line, dict) or str(line.get("receipt_id")) not in receipt_po:
            skipped += 1
            continue
        values = [to_decimal(line.get(k)) for k in ("accepted_qty", "damaged_qty", "quarantined_qty")]
        if any(v is None or v < 0 for v in values):
            skipped += 1
            continue
        order = by_id[receipt_po[str(line["receipt_id"])]]
        history(str(order["supplier_ref"])).receipts.append(ReceiptQuality(*values))

    for line in po_lines:
        if line.unit_cost is not None and line.unit_cost > 0:
            history(line.vendor).prices.append(PriceObservation(line.item_name or line.item_id, line.day, line.unit_cost))

    profiles = _rows(db.table("supplier_profiles").select("company_id,supplier_ref,promised_lead_days")
                     .eq("company_id", company_id).limit(5000))
    for profile in profiles:
        if not isinstance(profile, dict) or profile.get("company_id", company_id) != company_id:
            continue
        days = profile.get("promised_lead_days")
        name = str(profile.get("supplier_ref") or "").strip()
        if name and isinstance(days, int) and not isinstance(days, bool) and days > 0:
            history(name).promised_lead_days = days
    return histories, skipped
