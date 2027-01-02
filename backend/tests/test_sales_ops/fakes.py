"""In-memory fakes for the sales-ops API tests. Nothing touches a network."""
from __future__ import annotations

import copy
import uuid
from types import SimpleNamespace


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload = db, table, [], "select", None
        self.kw = {}
        self._limit = None
        self._range = None

    def select(self, *_a, **_k):
        self.op = "select"; return self

    def eq(self, col, val):
        self.filters.append(lambda r, c=col, v=val: str(r.get(c)) == str(v)); return self

    def in_(self, col, vals):
        self.filters.append(lambda r, c=col, v=tuple(vals): r.get(c) in v); return self

    def gte(self, col, val):
        self.filters.append(lambda r, c=col, v=val: str(r.get(c) or "") >= str(v)); return self

    def lt(self, col, val):
        self.filters.append(lambda r, c=col, v=val: str(r.get(c) or "") < str(v)); return self

    @property
    def not_(self):                             # only .not_.is_(column, "null") is used
        def is_(col, _null):
            self.filters.append(lambda r, c=col: r.get(c) is not None); return self
        return SimpleNamespace(is_=is_)

    def order(self, *_a, **_k):
        return self

    def range(self, start, end):
        self._range = (start, end); return self

    def limit(self, n):
        self._limit = n; return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload; return self

    def upsert(self, payload, **kw):
        self.op, self.payload, self.kw = "upsert", payload, kw; return self

    def delete(self):
        self.op = "delete"; return self

    def update(self, payload):
        self.op, self.payload = "update", payload; return self

    def execute(self):
        if self.table in self.db.fail:
            raise ConnectionError("db down")
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "select":
            out = [copy.deepcopy(r) for r in rows if all(f(r) for f in self.filters)]
            if self._range:
                out = out[self._range[0]: self._range[1] + 1]
            return SimpleNamespace(data=out[: self._limit] if self._limit else out)
        if self.op == "delete":
            gone = [r for r in rows if all(f(r) for f in self.filters)]
            self.db.tables[self.table] = [r for r in rows if r not in gone]
            return SimpleNamespace(data=copy.deepcopy(gone))
        if self.op == "update":
            hit = [r for r in rows if all(f(r) for f in self.filters)]
            for r in hit:
                r.update(copy.deepcopy(self.payload))
            return SimpleNamespace(data=copy.deepcopy(hit))
        items = self.payload if isinstance(self.payload, list) else [self.payload]
        written = []
        keys = [k.strip() for k in self.kw.get("on_conflict", "").split(",") if k.strip()]
        for item in items:
            item = copy.deepcopy(item)
            existing = None
            if keys:
                existing = next((r for r in rows if all(str(r.get(k)) == str(item.get(k)) for k in keys)), None)
            if existing is not None:
                if self.kw.get("ignore_duplicates"):
                    continue
                existing.update(item)
                written.append(copy.deepcopy(existing))
            else:
                item.setdefault("id", str(uuid.uuid4()))
                if self.table == "order_queue":     # the database's own defaults
                    item = {"entry_state": "none", "check_back": "none", "match_choices": {}, "po_number": "", **item}
                if self.table == "bill_back_requests":
                    item = {"choices": {}, "status": "review", "sender_email": "", "sender_name": "", "thread_id": "", "raw_excerpt": "", "warnings": [], **item}
                if self.table == "bill_back_claims":
                    item = {"status": "draft", "received_amount": "0", "approved_amount": None, "sent_on": None, "qb_state": "none", "qb_files": {},
                            "reminders": 0, "status_note": "", **item}
                if self.table == "supplier_orders":
                    item = {"reminders": 0, "qb_note": "", **item}
                item.setdefault("created_at", "2026-12-01T00:00:00Z")
                rows.append(item)
                written.append(copy.deepcopy(item))
        return SimpleNamespace(data=written)


class FakeDB:
    def __init__(self, tables=None, fail=()):
        self.tables = copy.deepcopy(tables or {})
        self.fail = set(fail)

    def table(self, name):
        return _Query(self, name)


class FakeAdapter:
    def __init__(self, invoices=(), items=None, inventory=(), emails=(), shopify=(), fail=()):
        self.invoices, self.items, self.inventory = list(invoices), items or {}, list(inventory)
        self.emails, self.shopify, self.fail = list(emails), list(shopify), set(fail)

    async def get_sales_report_inputs(self, *, current, prior):
        if "sales" in self.fail:
            raise ConnectionError("qb down")
        return {"current_invoices": [i for i in self.invoices if current[0] <= i["date"] <= current[1]],
                "current_receipts": self.receipts, "current_credits": self.sales_credits,
                "prior_invoices": [], "items": self.items, "rep_field": "configured"}

    credits: list = []          # credit memos with product lines, for contests
    receipts: list = []
    sales_credits: list = []    # credit memos and refunds, for net sales

    async def get_credit_memos_read_only(self, start, end):
        if "credits" in self.fail:
            raise ConnectionError("qb down")
        return self.credits

    async def get_inventory_merged(self):
        if "inventory" in self.fail:
            raise ConnectionError("qb down")
        return self.inventory

    async def get_emails(self, query="", max_results=20):
        if "email" in self.fail:
            raise RuntimeError("No email connector configured")
        return self.emails

    products: list = []
    customers: list = []

    async def get_order_catalog(self):
        if "quickbooks" in self.fail:
            raise ConnectionError("qb down")
        return self.products

    async def get_customer_addresses(self):
        if "quickbooks" in self.fail:
            raise ConnectionError("qb down")
        return self.customers

    async def get_customer_invoices(self, customer_id, date_from, date_to):
        if "sales" in self.fail:
            raise ConnectionError("qb down")
        return [i for i in self.invoices if i["customer_id"] == customer_id and date_from <= i["date"] <= date_to]

    def email_provider(self):
        return "gmail" if self.emails or "email" in self.fail else None

    async def get_shopify_orders_for_queue(self, days=7):
        if "shopify" in self.fail:
            raise RuntimeError("Shopify is not connected")
        return self.shopify
