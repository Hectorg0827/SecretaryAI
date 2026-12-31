"""In-memory database for pricing desk tests.

Behaves like the Supabase client for the calls the desk makes, refuses any
read or update without a company filter, and repeats the database's own rules
for approving a price (the real function is tested in
scripts/test_pricing_autopilot.sql).
"""
from __future__ import annotations

import itertools
from copy import deepcopy
from types import SimpleNamespace

DEFAULTS = {
    "pricing_product_cards": {"brand": "", "supplier_ref": "", "trade_agreement": False, "qb_unit": "case", "qb_sync_state": "not_linked",
                              "qb_sync_note": "", **dict.fromkeys(("tax_class", "abv_pct", "bottle_ml", "bottles_per_case", "origin_country",
                              "fob_per_case", "freight_per_case", "other_cost_per_case", "shipment_cases", "sell_price_per_case", "qb_item_id",
                              "qb_last_synced", "qb_synced_at", "archived_at"))},
    "regulatory_department_steps": {"last_notified_on": None, "escalated_on": None, "done_at": None, "note": ""},
    "price_change_proposals": {"posting_state": "not_required", "posted_price": None, "approved_price": None, "last_notified_on": None},
}


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.tests, self.mode = db, table, [], "select"
        self.sort, self.start, self.stop, self.fields = None, 0, None, set()

    def select(self, *_):
        return self

    def _where(self, field, test):
        self.tests.append(lambda row: test(row.get(field)))
        self.fields.add(field)
        return self

    def eq(self, field, value):
        return self._where(field, lambda v: str(v) == str(value))

    def in_(self, field, values):
        return self._where(field, lambda v: str(v) in {str(x) for x in values})

    def lte(self, field, value):
        return self._where(field, lambda v: v is not None and str(v)[:10] <= str(value)[:10])

    def order(self, field, desc=False):
        self.sort = (field, desc)
        return self

    def limit(self, count):
        self.stop = self.start + count
        return self

    def range(self, first, last):
        self.start, self.stop = first, last + 1
        return self

    def insert(self, rows):
        self.mode, self.payload = "insert", rows if isinstance(rows, list) else [rows]
        return self

    def upsert(self, rows, on_conflict=""):
        self.insert(rows)
        self.mode, self.keys = "upsert", on_conflict.split(",")
        return self

    def update(self, values):
        self.mode, self.payload = "update", values
        return self

    def execute(self):
        if self.table in self.db.down:
            raise RuntimeError("synthetic outage: do not leak")
        rows = self.db.tables.setdefault(self.table, [])
        if self.mode in ("insert", "upsert"):
            out = []
            for new in deepcopy(self.payload):
                assert new.get("company_id"), f"{self.table}: write without a company"
                old = next((r for r in rows if all(r.get(k) == new.get(k) for k in self.keys)), None) if self.mode == "upsert" else None
                if old is None:
                    old = {"id": self.db.next_id(), "created_at": f"2026-12-24T00:00:{len(rows):06d}", **deepcopy(DEFAULTS.get(self.table, {}))}
                    rows.append(old)
                old.update(new)
                out.append(deepcopy(old))
            return SimpleNamespace(data=out)
        assert "company_id" in self.fields, f"{self.table}: {self.mode} without a company filter"
        found = [r for r in rows if all(test(r) for test in self.tests)]
        if self.mode == "update":
            for row in found:
                if self.table == "compliance_rulebook_rules" and row["status"] == "verified":
                    assert self.payload == {"status": "retired"}, "a confirmed rate can only be retired"
                row.update(deepcopy(self.payload))
            return SimpleNamespace(data=deepcopy(found))
        if self.sort:
            found.sort(key=lambda r: str(r.get(self.sort[0]) or ""), reverse=self.sort[1])
        return SimpleNamespace(data=deepcopy(found[self.start:self.stop]))


class DeskDB:
    def __init__(self, company, users, other_users=()):
        self._ids = itertools.count(1)
        self.down: set[str] = set()
        self.tables: dict[str, list[dict]] = {"users": [
            {"id": uid, "company_id": company, "role": role, "is_active": True, "email": f"{role}@example.invalid"} for role, uid in users.items()
        ] + list(other_users)}

    def next_id(self):
        return f"00000000-0000-4000-8000-{next(self._ids):012d}"

    def table(self, name):
        return Query(self, name)

    def rows(self, name):
        return self.tables.get(name, [])

    def rpc(self, name, args):
        assert name == "approve_price_change"

        def run():
            proposal = next(p for p in self.rows("price_change_proposals") if p["id"] == args["p_proposal_id"] and p["company_id"] == args["p_company_id"])
            if proposal["status"] != "proposed" or proposal["proposed_by"] in (None, args["p_actor"]):
                raise RuntimeError("refused by the database")
            keys = ("sku", "package_label", "market_code", "channel", "customer_ref")
            from datetime import date, timedelta
            for row in self.rows("pricing_price_book"):
                if all(row[k] == proposal[k] for k in keys) and row["status"] == "approved":
                    if row["effective_from"] == proposal["effective_from"]:
                        row["status"] = "retired"
                    elif row["effective_from"] < proposal["effective_from"]:
                        row["effective_to"] = (date.fromisoformat(proposal["effective_from"]) - timedelta(days=1)).isoformat()
            later = [r["effective_from"] for r in self.rows("pricing_price_book") if all(r[k] == proposal[k] for k in keys) and r["status"] == "approved"
                     and r["effective_from"] > proposal["effective_from"]]
            book = {"id": self.next_id(), "company_id": args["p_company_id"], **{k: proposal[k] for k in keys}, "currency": "USD", "revision": 1,
                    "list_price_per_case": args["p_price"], "effective_from": proposal["effective_from"], "effective_to": (date.fromisoformat(min(later)) - timedelta(days=1)).isoformat() if later else None, "status": "approved"}
            self.tables.setdefault("pricing_price_book", []).append(book)
            proposal.update(status="approved", approved_price=args["p_price"], decided_by=args["p_actor"], new_book_id=book["id"])
            return SimpleNamespace(data={"price_book_id": book["id"], "cost_snapshot_id": "s", "price": args["p_price"]})
        return SimpleNamespace(execute=run)
