"""Settings > Industry package: the owner picks the company's industry module.

Multi-tenant fake: every read and write is filtered by the ``id`` the
endpoint passes, so a write that escaped the token company would show up
as a change to the other company's row.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.industry_modules.loader import DEFAULT_MODULE, list_available_modules


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.payload, self.insert_row = db, table, {}, None, None

    def select(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def update(self, payload):
        self.payload = payload
        return self

    def insert(self, row):
        self.insert_row = row
        return self

    def execute(self):
        if self.db.fail:
            raise RuntimeError("database unavailable")
        if self.table == "audit_events":
            self.db.audit.append(self.insert_row)
            return SimpleNamespace(data=[self.insert_row])
        assert self.table == "companies"
        matched = [r for r in self.db.companies if all(r.get(k) == v for k, v in self.filters.items())]
        if self.payload is not None:
            for row in matched:
                row.update(self.payload)
            return SimpleNamespace(data=matched)
        return SimpleNamespace(data=[{"industry_module": r.get("industry_module")} for r in matched])


class _TenantDB:
    def __init__(self, fail=False):
        self.fail = fail
        self.audit: list[dict] = []
        self.companies = [
            {"id": "company-a", "industry_module": None},
            {"id": "company-b", "industry_module": "wholesale_distribution"},
        ]

    def table(self, name):
        return _Query(self, name)

    def module_of(self, company_id):
        return next(r["industry_module"] for r in self.companies if r["id"] == company_id)


@pytest.fixture
def client_for():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api.deps import get_db
    from app.auth.rbac import get_current_user

    saved = dict(app.dependency_overrides)

    def make(db, role="owner", company_id="company-a"):
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: {
            "sub": "11111111-1111-1111-1111-111111111111", "company_id": company_id, "role": role}
        return TestClient(app)

    yield make
    app.dependency_overrides.clear()
    app.dependency_overrides.update(saved)


def test_get_lists_exactly_the_registered_packages(client_for):
    body = client_for(_TenantDB()).get("/api/settings/industry-module").json()
    assert body["industry_module"] == DEFAULT_MODULE
    assert {m["slug"] for m in body["available"]} == {m["slug"] for m in list_available_modules()}
    assert {"food_import", "wholesale_distribution"} <= {m["slug"] for m in body["available"]}


def test_owner_can_set_and_the_change_is_audited(client_for):
    db = _TenantDB()
    client = client_for(db)
    response = client.put("/api/settings/industry-module", json={"industry_module": "food_import"})
    assert response.status_code == 200
    assert response.json() == {"industry_module": "food_import"}
    assert db.module_of("company-a") == "food_import"
    assert client.get("/api/settings/industry-module").json()["industry_module"] == "food_import"
    assert len(db.audit) == 1
    event = db.audit[0]
    assert event["company_id"] == "company-a"
    assert event["event_type"] == "industry_module_changed"
    assert event["before_snapshot"] == {"industry_module": None}
    assert event["after_snapshot"] == {"industry_module": "food_import"}


@pytest.mark.parametrize("role", ["manager", "back_office", "viewer"])
def test_manager_and_other_roles_are_refused(client_for, role):
    db = _TenantDB()
    response = client_for(db, role=role).put(
        "/api/settings/industry-module", json={"industry_module": "food_import"})
    assert response.status_code == 403
    assert db.module_of("company-a") is None and db.audit == []


@pytest.mark.parametrize("value", ["auto_parts", "", "FOOD_IMPORT", "food_import; drop table companies"])
def test_unknown_value_is_rejected_with_422(client_for, value):
    db = _TenantDB()
    response = client_for(db).put("/api/settings/industry-module", json={"industry_module": value})
    assert response.status_code == 422
    assert db.module_of("company-a") is None and db.audit == []


def test_company_a_owner_cannot_change_company_b(client_for):
    db = _TenantDB()
    client = client_for(db, company_id="company-a")
    response = client.put("/api/settings/industry-module",
                          json={"industry_module": "food_import", "company_id": "company-b"})
    assert response.status_code == 200
    assert db.module_of("company-a") == "food_import"
    assert db.module_of("company-b") == "wholesale_distribution"
    # Reading back from company B's own owner still shows B's choice.
    other = client_for(db, company_id="company-b").get("/api/settings/industry-module").json()
    assert other["industry_module"] == "wholesale_distribution"
    assert all(e["company_id"] == "company-a" for e in db.audit)


def test_database_failure_returns_503_without_detail(client_for):
    response = client_for(_TenantDB(fail=True)).put(
        "/api/settings/industry-module", json={"industry_module": "food_import"})
    assert response.status_code == 503
    assert "unavailable" not in response.text
