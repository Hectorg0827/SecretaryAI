"""In-memory, tenant-asserting Supabase stand-in for pricing workstream tests."""
from types import SimpleNamespace

from pricing_auth_testkit import RoleQuery


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters = db, table, []
        self.start, self.end = 0, None
        self.mode, self.payload = "select", None

    def select(self, columns):
        return self

    def eq(self, field, value):
        self.filters.append((field, lambda v, value=value: str(v) == str(value)))
        return self

    def in_(self, field, values):
        self.filters.append((field, lambda v, values=values: v in values))
        return self

    def order(self, *a, **k):
        return self

    def range(self, start, end):
        self.start, self.end = start, end
        return self

    def limit(self, n):
        return self

    def insert(self, row):
        self.mode, self.payload = "insert", row
        return self

    def upsert(self, row, on_conflict=""):
        self.mode, self.payload, self.conflict = "upsert", row, on_conflict.split(",")
        return self

    def update(self, values):
        self.mode, self.payload = "update", values
        return self

    def _match(self, row):
        return all(f in row and check(row[f]) for f, check in self.filters)

    def execute(self):
        if self.table in self.db.fail_tables:
            raise RuntimeError("synthetic outage: do not leak")
        rows = self.db.tables.setdefault(self.table, [])
        self.db.calls.append((self.mode, self.table, self.filters and [f for f, _ in self.filters]))
        if self.mode == "insert":
            row = {"id": f"new-{len(rows) + 1}", **self.payload}
            rows.append(row)
            return SimpleNamespace(data=[row])
        if self.mode == "upsert":
            for existing in rows:
                if all(existing.get(k) == self.payload.get(k) for k in self.conflict):
                    existing.update(self.payload)
                    return SimpleNamespace(data=[existing])
            rows.append(dict(self.payload))
            return SimpleNamespace(data=[self.payload])
        assert any(f == "company_id" for f, _ in self.filters), f"{self.table} query lacks tenant filter"
        matched = [r for r in rows if self._match(r)]
        if self.mode == "update":
            for r in matched:
                r.update(self.payload)
            return SimpleNamespace(data=matched)
        end = len(matched) if self.end is None else self.end + 1
        return SimpleNamespace(data=[dict(r) for r in matched[self.start:end]])


class FakeDB:
    def __init__(self, tables=None, *, company="tenant-a", role="owner", fail_tables=()):
        self.tables = {k: list(v) for k, v in (tables or {}).items()}
        self.fail_tables = set(fail_tables)
        self.calls = []
        self.role_query = RoleQuery("user-1", company, role)

    def table(self, name):
        if name == "users":
            self.role_query.filters = {}
            return self.role_query
        return Query(self, name)


class FakeAdapter:
    def __init__(self, inventory=(), invoices=(), fail=False):
        self.inventory, self.invoices, self.fail = list(inventory), list(invoices), fail
        self.days = None

    async def get_inventory_merged(self):
        if self.fail:
            raise RuntimeError("qb down")
        return self.inventory

    async def get_orders_last_n_days(self, days=30):
        if self.fail:
            raise RuntimeError("qb down")
        self.days = days
        return self.invoices
