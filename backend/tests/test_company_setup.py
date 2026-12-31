"""Company setup: who may change it, tenant limits, and no silent overwrites."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import company_setup as api
from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user

A, B = "company-a", "company-b"


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.tests, self.scoped, self.mode, self.span = db, table, [], False, "select", (0, None)

    def select(self, *_): return self
    def order(self, *_): return self
    def limit(self, n): self.span = (0, n); return self
    def range(self, a, b): self.span = (a, b + 1); return self
    def eq(self, f, v): self.scoped |= f == "company_id"; self.tests.append(lambda r: str(r.get(f)) == str(v)); return self
    def insert(self, row): self.mode, self.rows = "insert", [row]; return self
    def upsert(self, rows, on_conflict=""): self.mode, self.rows, self.keys = "upsert", rows, on_conflict.split(","); return self
    def update(self, values): self.mode, self.values = "update", values; return self

    def execute(self):
        if self.db.down:
            raise RuntimeError("synthetic outage: do not leak")
        table = self.db.tables.setdefault(self.table, [])
        if self.mode == "insert":
            if any(r["company_id"] == self.rows[0]["company_id"] and r["code"] == self.rows[0]["code"] for r in table):
                raise RuntimeError("duplicate key value (23505)")
            table.append({"id": f"00000000-0000-4000-8000-{len(table):012d}", **self.rows[0]})
            return SimpleNamespace(data=[dict(table[-1])])
        if self.mode == "upsert":
            for new in self.rows:
                old = next((r for r in table if all(r.get(k) == new.get(k) for k in self.keys)), None)
                old.update(new) if old else table.append(dict(new))
            return SimpleNamespace(data=[dict(r) for r in self.rows])
        assert self.scoped, "query without a company filter"
        found = [r for r in table if all(t(r) for t in self.tests)]
        if self.mode == "update":
            [r.update(self.values) for r in found]
        return SimpleNamespace(data=[dict(r) for r in found][self.span[0]:self.span[1]])


def _adapter(inventory, customers):
    """Only methods the real adapter has, so a wrong name fails here too."""
    from unittest.mock import create_autospec

    from app.connectors.unified_adapter import UnifiedDataAdapter
    adapter = create_autospec(UnifiedDataAdapter, instance=True)
    adapter.get_inventory_qb.side_effect, adapter.get_all_customers.side_effect = inventory, customers
    return adapter


@pytest.fixture
def world():
    db = SimpleNamespace(down=False, tables={"users": [{"id": r, "company_id": A, "role": r, "is_active": True} for r in ("owner", "manager", "sales_rep", "warehouse")]})
    db.table = lambda name: Query(db, name)
    who = {"role": "owner"}
    item = lambda i, sku, name: SimpleNamespace(qb_id=i, sku=sku, name=name)  # noqa: E731

    async def inventory():
        return [item("1", "RUM", "Rum"), item("2", "", "No code"), item("3", "WINE", "Wine"), item("4", "wine", "Copy")]

    async def customers():
        return [{"qb_id": str(i), "name": f"Bar {i:03}", "state": "NY", "balance": 9} for i in range(450)]
    app = FastAPI()
    app.include_router(api.router, prefix="/s")
    app.dependency_overrides.update({get_db: lambda: db, get_adapter: lambda: _adapter(inventory, customers),
                                     get_current_user: lambda: {"sub": who["role"], "company_id": A, "role": who["role"]}})
    return SimpleNamespace(db=db, who=who, web=TestClient(app))


def test_warehouse_add_rename_and_repeat(world):
    made = world.web.post("/s/warehouses", json={"code": " bx1 ", "name": "Bronx"})
    assert made.status_code == 201 and made.json()["code"] == "BX1"
    assert world.web.post("/s/warehouses", json={"code": "BX1", "name": "Again"}).status_code == 409
    assert world.web.put(f"/s/warehouses/{made.json()['id']}", json={"name": "Bronx Main"}).status_code == 200
    assert world.web.get("/s/stock").json()["warehouses"][0]["name"] == "Bronx Main"
    world.db.tables["stock_warehouses"][0]["company_id"] = B
    assert world.web.put(f"/s/warehouses/{made.json()['id']}", json={"name": "Not mine"}).status_code == 404


def test_products_keep_their_counting_unit(world):
    assert world.web.post("/s/products", json={"products": [{"sku": "RUM", "product_name": "Rum", "qb_item_id": "1"}]}).json() == {"saved": 1}
    changed = world.web.post("/s/products", json={"products": [{"sku": "rum", "product_name": "Rum", "base_unit": "unit"}]})
    assert changed.status_code == 409 and "counted by the case" in changed.json()["detail"]
    assert world.web.post("/s/products", json={"products": [{"sku": "rum", "product_name": "Rum Añejo"}]}).status_code == 201
    rows = world.db.tables["stock_skus"]
    assert len(rows) == 1 and rows[0] == {"company_id": A, "sku": "RUM", "product_name": "Rum Añejo", "base_unit": "case", "qb_item_id": "1"}
    twice = {"products": [{"sku": "A", "product_name": "a"}, {"sku": "a", "product_name": "b"}]}
    assert world.web.post("/s/products", json=twice).status_code == 422


def test_quickbooks_preview_saves_nothing(world):
    world.web.post("/s/products", json={"products": [{"sku": "RUM", "product_name": "Rum"}]})
    seen = world.web.get("/s/products/quickbooks").json()
    assert [p["sku"] for p in seen["products"]] == ["WINE"] and seen["left_out"] == 2
    assert len(world.db.tables["stock_skus"]) == 1


def test_every_customer_is_listed_without_money(world):
    rows = world.web.get("/s/customers").json()["customers"]
    assert len(rows) == 450 and rows[0] == {"id": "0", "name": "Bar 000", "state": "NY"}


@pytest.mark.parametrize("role,code", [("manager", 200), ("sales_rep", 403), ("warehouse", 403)])
def test_roles(world, role, code):
    world.who["role"] = role
    assert world.web.get("/s/stock").status_code == code


def test_outage_does_not_look_empty(world):
    world.db.down = True
    down = world.web.get("/s/stock")
    assert down.status_code == 503 and "synthetic" not in down.text
