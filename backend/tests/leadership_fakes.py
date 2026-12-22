"""Tiny in-memory stand-in for the supabase-py query builder (tests only)."""
from __future__ import annotations

import copy
import uuid
from types import SimpleNamespace


class _Query:
    def __init__(self, db: "FakeDB", table: str):
        self.db, self.table = db, table
        self.filters: list = []
        self.op = "select"
        self.payload = None
        self._limit = None
        self._order = None
        self._single = False

    def select(self, *_a, **_k):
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

    def eq(self, col, val):
        self.filters.append(lambda r: r.get(col) == val)
        return self

    def neq(self, col, val):
        self.filters.append(lambda r: r.get(col) != val)
        return self

    def in_(self, col, vals):
        vals = list(vals)
        self.filters.append(lambda r: r.get(col) in vals)
        return self

    def lt(self, col, val):
        self.filters.append(lambda r: r.get(col) is not None and str(r.get(col)) < str(val))
        return self

    def gte(self, col, val):
        self.filters.append(lambda r: r.get(col) is not None and str(r.get(col)) >= str(val))
        return self

    def is_(self, col, val):
        target = None if val in (None, "null") else val
        self.filters.append(lambda r: r.get(col) is target)
        return self

    def order(self, col, desc=False):
        self._order = (col, desc)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def maybe_single(self):
        self._single = True
        return self

    def _match(self, row):
        return all(f(row) for f in self.filters)

    def execute(self):
        if self.db.fail_tables and self.table in self.db.fail_tables:
            raise RuntimeError("store down")
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            items = self.payload if isinstance(self.payload, list) else [self.payload]
            out = []
            for item in items:
                row = copy.deepcopy(item)
                row.setdefault("id", str(uuid.uuid4()))
                for key, cols in self.db.unique.get(self.table, {}).items():
                    if any(all(r.get(c) == row.get(c) for c in cols) for r in rows):
                        raise RuntimeError(f"duplicate key {key}")
                rows.append(row)
                out.append(copy.deepcopy(row))
            return SimpleNamespace(data=out)
        if self.op == "upsert":
            keys = (self.on_conflict or "id").split(",")
            row = copy.deepcopy(self.payload)
            for existing in rows:
                if all(existing.get(k) == row.get(k) for k in keys):
                    existing.update(row)
                    return SimpleNamespace(data=[copy.deepcopy(existing)])
            row.setdefault("id", str(uuid.uuid4()))
            rows.append(row)
            return SimpleNamespace(data=[copy.deepcopy(row)])
        matched = [r for r in rows if self._match(r)]
        if self.op == "update":
            for r in matched:
                r.update(copy.deepcopy(self.payload))
            return SimpleNamespace(data=copy.deepcopy(matched))
        if self._order:
            col, desc = self._order
            matched = sorted(matched, key=lambda r: str(r.get(col) or ""), reverse=desc)
        if self._limit is not None:
            matched = matched[: self._limit]
        if self._single:
            return SimpleNamespace(data=copy.deepcopy(matched[0])) if matched else None
        return SimpleNamespace(data=copy.deepcopy(matched))


class FakeDB:
    def __init__(self, **tables):
        self.tables = {k: list(v) for k, v in tables.items()}
        self.fail_tables: set[str] = set()
        self.unique: dict[str, dict[str, tuple]] = {
            "research_findings": {"fp": ("company_id", "fingerprint")},
        }

    def table(self, name):
        return _Query(self, name)
