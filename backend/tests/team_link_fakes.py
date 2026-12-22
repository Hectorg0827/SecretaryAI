"""Minimal in-memory stand-in for the Supabase query builder used by Team Link tests."""
from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

COMPANY_A = "00000000-0000-0000-0000-0000000000a1"
COMPANY_B = "00000000-0000-0000-0000-0000000000b1"
OWNER = "00000000-0000-0000-0000-00000000a000"
REP = "00000000-0000-0000-0000-00000000a001"
LOGISTICS = "00000000-0000-0000-0000-00000000a002"
REP2 = "00000000-0000-0000-0000-00000000a003"
AR = "00000000-0000-0000-0000-00000000a004"
MANAGER = "00000000-0000-0000-0000-00000000a005"
OTHER_CO_OWNER = "00000000-0000-0000-0000-00000000b000"


def _cmp(value):
    return "" if value is None else str(value)


class _Query:
    def __init__(self, db: "FakeDB", table: str):
        self.db, self.table = db, table
        self.filters: list = []
        self.op = "select"
        self.payload = None
        self._order = None
        self._limit = None
        self.on_conflict = None

    def select(self, *_cols):
        self.op = "select"
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def upsert(self, payload, on_conflict=None):
        self.op, self.payload, self.on_conflict = "upsert", payload, on_conflict
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, col, value):
        self.filters.append(lambda r: _cmp(r.get(col)) == _cmp(value))
        return self

    def in_(self, col, values):
        vals = {_cmp(v) for v in values}
        self.filters.append(lambda r: _cmp(r.get(col)) in vals)
        return self

    def is_(self, col, value):
        assert value == "null"
        self.filters.append(lambda r: r.get(col) is None)
        return self

    def gte(self, col, value):
        self.filters.append(lambda r: r.get(col) is not None and str(r.get(col)) >= str(value))
        return self

    def order(self, col, desc=False):
        self._order = (col, desc)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def _match(self, rows):
        return [r for r in rows if all(f(r) for f in self.filters)]

    def execute(self):
        if self.db.fail_tables and self.table in self.db.fail_tables:
            raise RuntimeError("db down")
        rows = self.db.tables.setdefault(self.table, [])
        now = datetime.now(timezone.utc).isoformat()
        if self.op == "select":
            out = self._match(rows)
            if self._order:
                col, desc = self._order
                out = sorted(out, key=lambda r: _cmp(r.get(col)), reverse=desc)
            if self._limit is not None:
                out = out[: self._limit]
            return SimpleNamespace(data=copy.deepcopy(out))
        if self.op == "insert":
            items = self.payload if isinstance(self.payload, list) else [self.payload]
            created = []
            for item in items:
                row = dict(item)
                row.setdefault("id", str(uuid.uuid4()))
                row.setdefault("created_at", now)
                if self.table == "team_link_requests":
                    for key, default in (("updated_at", now), ("draft_sources", []), ("record_ref", {}),
                                         ("urgency", "normal"), ("status", "pending")):
                        row.setdefault(key, default)
                if self.table == "team_link_suggestions":
                    row.setdefault("status", "open")
                rows.append(row)
                created.append(copy.deepcopy(row))
            return SimpleNamespace(data=created)
        if self.op == "update":
            hit = self._match(rows)
            for r in hit:
                r.update(copy.deepcopy(self.payload))
            return SimpleNamespace(data=copy.deepcopy(hit))
        if self.op == "upsert":
            keys = (self.on_conflict or "id").split(",")
            row = dict(self.payload)
            for existing in rows:
                if all(_cmp(existing.get(k)) == _cmp(row.get(k)) for k in keys):
                    existing.update(row)
                    return SimpleNamespace(data=[copy.deepcopy(existing)])
            rows.append(row)
            return SimpleNamespace(data=[copy.deepcopy(row)])
        if self.op == "delete":
            hit = self._match(rows)
            self.db.tables[self.table] = [r for r in rows if r not in hit]
            return SimpleNamespace(data=hit)
        raise AssertionError(self.op)


class FakeDB:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {}
        self.fail_tables: set[str] = set()

    def table(self, name):
        return _Query(self, name)


def seeded_db() -> FakeDB:
    db = FakeDB()
    db.tables["users"] = [
        {"id": OWNER, "company_id": COMPANY_A, "role": "owner", "full_name": "Olivia Owner", "is_active": True},
        {"id": REP, "company_id": COMPANY_A, "role": "sales_rep", "full_name": "Carlos Rep", "is_active": True},
        {"id": LOGISTICS, "company_id": COMPANY_A, "role": "back_office", "full_name": "Maria Lopez", "is_active": True},
        {"id": REP2, "company_id": COMPANY_A, "role": "sales_rep", "full_name": "Rita Rep", "is_active": True},
        {"id": AR, "company_id": COMPANY_A, "role": "ar_specialist", "full_name": "Andy Ledger", "is_active": True},
        {"id": MANAGER, "company_id": COMPANY_A, "role": "manager", "full_name": "Mona Manager", "is_active": True},
        {"id": OTHER_CO_OWNER, "company_id": COMPANY_B, "role": "owner", "full_name": "Other Owner", "is_active": True},
    ]
    return db


def actor(db: FakeDB, user_id: str) -> dict:
    return next(dict(u) for u in db.tables["users"] if u["id"] == user_id)


def jwt_user(db: FakeDB, user_id: str, **override) -> dict:
    row = actor(db, user_id)
    return {"sub": row["id"], "company_id": row["company_id"], "role": row["role"], **override}
