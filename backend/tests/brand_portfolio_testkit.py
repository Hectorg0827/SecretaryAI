"""Shared fakes for the brand/portfolio/purchasing insight tests."""
from __future__ import annotations

import itertools
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.connectors.base import Customer, Invoice, PurchaseOrder

TODAY = date.today()
_ids = itertools.count(1)


class Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.rows = list(db.tables.setdefault(name, []))
        self.op, self.payload = "select", None
        self.filters = []

    def select(self, *_):
        return self

    def eq(self, field, value):
        self.filters.append(lambda r: r.get(field) == value)
        return self

    def neq(self, field, value):
        self.filters.append(lambda r: r.get(field) != value)
        return self

    def in_(self, field, values):
        values = set(values)
        self.filters.append(lambda r: r.get(field) in values)
        return self

    def order(self, field, desc=False):
        self.order_by = (field, desc)
        return self

    def limit(self, n):
        self.max = n
        return self

    def insert(self, record):
        self.op, self.payload = "insert", record
        return self

    def upsert(self, record, on_conflict=""):
        self.op, self.payload, self.keys = "upsert", record, [k for k in on_conflict.split(",") if k]
        return self

    def update(self, values):
        self.op, self.payload = "update", values
        return self

    def execute(self):
        if self.db.fail.get(self.name):
            raise RuntimeError("table down")
        table = self.db.tables[self.name]
        if self.op == "insert":
            row = {"id": f"00000000-0000-4000-8000-{next(_ids):012d}", **self.payload}
            table.append(row)
            return SimpleNamespace(data=[row])
        if self.op == "upsert":
            for row in table:
                if all(row.get(k) == self.payload.get(k) for k in self.keys):
                    row.update(self.payload)
                    return SimpleNamespace(data=[row])
            table.append(dict(self.payload))
            return SimpleNamespace(data=[dict(self.payload)])
        rows = [r for r in table if all(f(r) for f in self.filters)]
        if self.op == "update":
            for row in rows:
                row.update(self.payload)
            return SimpleNamespace(data=rows)
        if hasattr(self, "order_by"):
            field, desc = self.order_by
            rows.sort(key=lambda r: str(r.get(field) or ""), reverse=desc)
        return SimpleNamespace(data=rows[:getattr(self, "max", len(rows))])


class FakeDB:
    def __init__(self, **tables):
        self.tables = {k: list(v) for k, v in tables.items()}
        self.fail: dict[str, bool] = {}

    def table(self, name):
        return Query(self, name)


def inventory():
    def row(qb_id, name, sku, qty, cost, price):
        return {"qb_id": qb_id, "product_name": name, "sku": sku, "total_qty": qty,
                "purchase_cost": cost, "unit_price": price, "source_quality": "partial"}
    return [
        row("1", "Valley Red", "VR", 50.0, 10.0, 20.0),
        row("2", "Valley White", "VW", 20.0, 9.0, 18.0),
        row("3", "Coast Rose", "CR", 30.0, 12.0, 30.0),
        row("4", "Old Port", "OP", 40.0, 15.0, 40.0),
    ]


def customers():
    def c(cid, name, state):
        return Customer(id=cid, qb_id=cid, name=name, email=None, phone=None, state=state, balance=0)
    return [c("A1", "Bistro One", "CA"), c("A2", "Wine Shop", "CA"), c("A3", "Bar Three", "NV"),
            c("A4", "Market Four", "NV"), c("A5", "Cafe Five", "CA")]


def invoice(inv_id, customer, days_ago, lines, status="paid"):
    return Invoice(id=inv_id, qb_id=inv_id, customer_id=customer, customer_name=customer,
                   date=TODAY - timedelta(days=days_ago), due_date=None, total=0, balance=0,
                   status=status, line_items=lines)


def line(item_id, qty, price):
    return {"item_id": item_id, "name": "", "quantity": qty, "amount": qty * price}


def invoices():
    rows = []
    n = itertools.count(1)
    # Valley Red: steady monthly sales for a year, growing lately.
    for month in range(12):
        qty = 10 if month >= 3 else 20
        rows.append(invoice(f"I{next(n)}", "A1", month * 30 + 5, [line("1", qty, 20)]))
    # Coast Rose replaces Valley White in A1-A3 recently; A4/A5 keep Valley White.
    for acct in ("A1", "A2", "A3"):
        rows.append(invoice(f"I{next(n)}", acct, 120, [line("2", 10, 18)]))
        rows.append(invoice(f"I{next(n)}", acct, 20, [line("2", 2, 18), line("3", 8, 30)]))
    for acct in ("A4", "A5"):
        rows.append(invoice(f"I{next(n)}", acct, 120, [line("2", 10, 18)]))
        rows.append(invoice(f"I{next(n)}", acct, 20, [line("2", 10, 18)]))
    rows.append(invoice("VOID", "A2", 10, [line("1", 500, 20)], status="voided"))
    rows.append({"id": "BAD", "customer_id": "A1", "date": "nope", "line_items": []})
    return rows


def purchase_orders():
    def po(pid, vendor, days_ago, item, name, qty, cost):
        return PurchaseOrder(id=pid, qb_id=pid, vendor_id=vendor, vendor_name=vendor,
                             date=TODAY - timedelta(days=days_ago), expected_date=None,
                             total=qty * cost, status="open",
                             line_items=[{"Amount": qty * cost, "DetailType": "ItemBasedExpenseLineDetail",
                                          "ItemBasedExpenseLineDetail": {"ItemRef": {"value": item, "name": name},
                                                                         "Qty": qty, "UnitPrice": cost}}])
    return [po("P1", "Bodega Sur", 300, "1", "Valley Red", 100, 9.5),
            po("P2", "Bodega Sur", 60, "1", "Valley Red", 100, 10.0),
            po("P3", "Bodega Sur", 60, "2", "Valley White", 100, 9.0),
            po("P4", "Coastal Imports", 50, "3", "Coast Rose", 50, 12.0),
            {"bad": "row"}]


def brand_hints():
    return {"1": {"name": "Valley Red", "sku": "VR", "brand": "Valley"},
            "2": {"name": "Valley White", "sku": "VW", "brand": "Valley Blanc"},
            "3": {"name": "Coast Rose", "sku": "CR", "brand": "Coast"},
            "4": {"name": "Old Port", "sku": "OP", "brand": None}}


def adapter(**overrides):
    a = AsyncMock()
    a.get_inventory_merged.return_value = inventory()
    a.get_orders_last_n_days.return_value = invoices()
    a.get_all_customers.return_value = customers()
    a.get_item_brand_hints.return_value = brand_hints()
    a.get_purchase_orders.return_value = purchase_orders()
    for name, value in overrides.items():
        getattr(a, name).side_effect = value if isinstance(value, Exception) else None
        if not isinstance(value, Exception):
            getattr(a, name).return_value = value
    return a


def ledger_db(company_id="tenant-a"):
    now = datetime.now(timezone.utc)
    return FakeDB(
        product_brand_overrides=[{"company_id": company_id, "item_id": "4", "brand": "Porto House"},
                                 {"company_id": "tenant-b", "item_id": "1", "brand": "LEAK"}],
        customer_channel_assignments=[{"company_id": company_id, "customer_id": "A1", "channel": "on_premise"},
                                      {"company_id": company_id, "customer_id": "A2", "channel": "off_premise"}],
        purchasing_orders=[
            {"id": "po1", "company_id": company_id, "supplier_ref": "Bodega Sur", "status": "received",
             "approved_at": (now - timedelta(days=100)).isoformat(), "created_at": "1"},
            {"id": "po2", "company_id": company_id, "supplier_ref": "Bodega Sur", "status": "received",
             "approved_at": (now - timedelta(days=80)).isoformat(), "created_at": "2"},
            {"id": "poX", "company_id": "tenant-b", "supplier_ref": "Other Co", "status": "received",
             "approved_at": (now - timedelta(days=80)).isoformat(), "created_at": "3"},
        ],
        purchasing_order_lines=[
            {"company_id": company_id, "po_id": "po1", "qty_ordered": 100, "qty_received": 100},
            {"company_id": company_id, "po_id": "po2", "qty_ordered": 100, "qty_received": 80},
        ],
        warehouse_receipt_documents=[
            {"id": "r1", "company_id": company_id, "po_id": "po1", "posted_at": (now - timedelta(days=70)).isoformat()},
            {"id": "r2", "company_id": company_id, "po_id": "po2", "posted_at": (now - timedelta(days=20)).isoformat()},
        ],
        warehouse_receipt_lines=[
            {"company_id": company_id, "receipt_id": "r1", "accepted_qty": 98, "damaged_qty": 2, "quarantined_qty": 0},
            {"company_id": company_id, "receipt_id": "r2", "accepted_qty": 80, "damaged_qty": 0, "quarantined_qty": 0},
        ],
        supplier_profiles=[{"company_id": company_id, "supplier_ref": "Bodega Sur", "promised_lead_days": 45}],
        brand_promotions=[], brand_evaluations=[],
    )
