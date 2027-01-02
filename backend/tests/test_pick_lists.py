"""The lists behind the search boxes: who may read them, and names only."""
from types import SimpleNamespace
from unittest.mock import create_autospec

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import pick
from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.connectors.unified_adapter import UnifiedDataAdapter

CUSTOMERS = [{"id": "1", "name": "zeta Bar", "city": "Bronx", "state": "NY", "email": "z@x.co", "street": "1 Main", "zip": "1"},
             {"id": "2", "name": "Alfa", "city": "", "state": "", "email": "", "street": "", "zip": ""}]
CATALOG = [{"id": "9", "name": "Ron", "sku": "RUM", "price": 9, "cost": 4, "active": True},
           {"id": "8", "name": "Old", "sku": "OLD", "price": 1, "active": False},
           {"id": "7", "name": "No code", "sku": "", "price": 1, "active": True}]


class DB:
    def __init__(self, tables, down=()):
        self.tables, self.down = tables, down

    def table(self, name):
        rows = [r for r in self.tables.get(name, [])]
        query = SimpleNamespace(rows=rows, span=(0, None))

        def eq(field, value):
            query.rows = [r for r in query.rows if str(r.get(field)) == str(value)]
            return query

        def cut(a, b):
            query.span = (a, b + 1)
            return query

        def execute():
            if name in self.down:
                raise RuntimeError("SECRET outage")
            return SimpleNamespace(data=query.rows[query.span[0]:query.span[1]])
        for method in ("select", "order", "limit", "is_"):
            setattr(query, method, lambda *_a, **_k: query)
        query.not_, query.eq, query.range, query.execute = query, eq, cut, execute
        return query


TABLES = {"accounts": [{"company_id": "co", "qb_customer_id": "1", "assigned_rep_id": "rep"},
                       {"company_id": "other", "qb_customer_id": "2", "assigned_rep_id": "rep"}],
          "users": [{"company_id": "co", "id": "rep", "full_name": "Elena"}],
          "stock_skus": [{"company_id": "co", "sku": "rum", "product_name": "Ron Añejo"},
                         {"company_id": "other", "sku": "SECRET", "product_name": "Theirs"}]}


@pytest.fixture
def ask():
    def go(path, role="owner", db=None, sub="boss", fail=False):
        adapter = create_autospec(UnifiedDataAdapter, instance=True)
        adapter.get_customer_addresses.return_value = CUSTOMERS
        adapter.get_order_catalog.return_value = CATALOG
        adapter.get_supplier_names.return_value = ["b Wines", "A Spirits", "b Wines"]
        if fail:
            for read in (adapter.get_customer_addresses, adapter.get_order_catalog, adapter.get_supplier_names):
                read.side_effect = RuntimeError("SECRET")
        app = FastAPI()
        app.include_router(pick.router)
        app.dependency_overrides = {get_current_user: lambda: {"role": role, "company_id": "co", "sub": sub},
                                    get_db: lambda: db or DB(TABLES), get_adapter: lambda: adapter}
        return TestClient(app).get(path)
    return go


def test_customers_come_with_what_tells_them_apart_and_nothing_else(ask):
    response = ask("/customers")
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json()["items"] == [
        {"id": "2", "name": "Alfa", "city": "", "state": "", "email": "", "rep": ""},
        {"id": "1", "name": "zeta Bar", "city": "Bronx", "state": "NY", "email": "z@x.co", "rep": "Elena"}]


def test_a_rep_gets_only_customers_assigned_in_their_own_company(ask):
    assert [c["id"] for c in ask("/customers", "sales_rep", sub="rep").json()["items"]] == ["1"]
    assert ask("/customers", "sales_rep", sub="new").json() == {"items": []}


def test_a_rep_gets_nothing_when_assignments_cannot_be_read(ask):
    down = DB(TABLES, down=("accounts",))
    assert ask("/customers", "sales_rep", db=down, sub="rep").status_code == 503
    assert ask("/customers", db=down).status_code == 200  # an owner only loses the rep's name


def test_products_use_the_lion_bi_code_once_and_never_carry_a_price(ask):
    body = ask("/products", "warehouse").json()
    assert body == {"items": [{"id": "rum", "name": "Ron Añejo"}], "without_code": 1, "complete": True}


def test_saved_products_still_work_without_quickbooks_and_say_so(ask):
    assert ask("/products", fail=True).json()["complete"] is False
    assert ask("/products", fail=True, db=DB({})).status_code == 503


@pytest.mark.parametrize("path,role", [
    ("/customers", "warehouse"), ("/customers", "compliance"), ("/customers", "pricing_billbacks"),
    ("/products", "viewer"), ("/products", "accounting"), ("/suppliers", "sales_rep"), ("/suppliers", "warehouse")])
def test_roles_without_the_permission_are_refused(ask, path, role):
    assert ask(path, role).status_code == 403


def test_suppliers_once_each_and_failures_never_leak(ask):
    assert [s["name"] for s in ask("/suppliers").json()["items"]] == ["A Spirits", "b Wines"]
    for path in ("/customers", "/suppliers"):
        response = ask(path, fail=True)
        assert response.status_code == 503 and "SECRET" not in response.text
