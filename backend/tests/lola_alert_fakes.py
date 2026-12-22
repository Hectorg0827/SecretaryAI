"""Small in-memory stand-in for the Supabase query builder used by Lola alert tests."""
from __future__ import annotations

import uuid
from types import SimpleNamespace


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters = db, table, []
        self.op, self.payload, self._limit, self._order = "select", None, None, None
        self.on_conflict = None

    # builders
    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self.filters.append(lambda r: str(r.get(col)) == str(val))
        return self

    def in_(self, col, vals):
        vals = {str(v) for v in vals}
        self.filters.append(lambda r: str(r.get(col)) in vals)
        return self

    def gt(self, col, val):
        self.filters.append(lambda r: r.get(col) is not None and str(r.get(col)) > str(val))
        return self

    def gte(self, col, val):
        self.filters.append(lambda r: r.get(col) is not None and str(r.get(col)) >= str(val))
        return self

    def lte(self, col, val):
        self.filters.append(lambda r: r.get(col) is not None and str(r.get(col)) <= str(val))
        return self

    def is_(self, col, val):
        assert val == "null"
        self.filters.append(lambda r: r.get(col) is None)
        return self

    def or_(self, expr):
        parts = [p.split(".") for p in expr.split(",")]
        self.filters.append(lambda r: any(str(r.get(c)).lower() == v for c, _, v in parts))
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

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, row):
        self.op, self.payload = "update", row
        return self

    def upsert(self, row, on_conflict=None):
        self.op, self.payload, self.on_conflict = "upsert", row, on_conflict
        return self

    def execute(self):
        if self.table in self.db.fail_tables:
            raise RuntimeError("storage down")
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            new = [dict(r) for r in (self.payload if isinstance(self.payload, list) else [self.payload])]
            for r in new:
                r.setdefault("id", str(uuid.uuid4()))
                r.setdefault("created_at", self.db.clock)
            rows.extend(new)
            return SimpleNamespace(data=new)
        if self.op == "upsert":
            key = self.on_conflict
            existing = next((r for r in rows if r.get(key) == self.payload.get(key)), None)
            if existing:
                existing.update(self.payload)
                return SimpleNamespace(data=[existing])
            rows.append(dict(self.payload))
            return SimpleNamespace(data=[rows[-1]])
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in matched:
                r.update(self.payload)
            return SimpleNamespace(data=matched)
        if self._order:
            col, desc = self._order
            matched = sorted(matched, key=lambda r: str(r.get(col) or ""), reverse=desc)
        if self._limit is not None:
            matched = matched[: self._limit]
        if getattr(self, "_single", False):
            return SimpleNamespace(data=matched[0] if matched else None)
        return SimpleNamespace(data=[dict(r) for r in matched])


class FakeDB:
    def __init__(self, **tables):
        self.tables = {k: [dict(r) for r in v] for k, v in tables.items()}
        self.fail_tables: set[str] = set()
        self.clock = "2026-12-21T12:00:00+00:00"

    def table(self, name):
        return _Query(self, name)
