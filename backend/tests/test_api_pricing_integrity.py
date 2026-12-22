"""Pricing integrity endpoints: tenant isolation, RBAC, fail-closed, no external writes."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.connectors.base import Invoice
from app.main import app
from pricing_ws_fakedb import FakeAdapter, FakeDB

TODAY = datetime.now(timezone.utc).date()


def _invoice(inv_id, customer, amount, rep="Ana"):
    return Invoice(id=inv_id, qb_id=inv_id, customer_id=customer, customer_name=f"Cust {customer}",
                   date=TODAY - timedelta(days=3), due_date=None, total=Decimal(amount), balance=Decimal("0"),
                   status="Paid", sales_rep=rep,
                   line_items=[{"item_id": "1", "quantity": Decimal("10"), "amount": Decimal(amount)}])


def tables():
    book = {"sku": "RUM", "package_label": "12x750", "market_code": "FL", "channel": "distributor",
            "customer_ref": "", "currency": "USD", "list_price_per_case": "100", "effective_from": "2020-01-01",
            "effective_to": None, "revision": 1, "status": "approved"}
    return {
        "pricing_integrity_settings": [
            {"company_id": "tenant-a", "invoice_quantity_unit": "case", "invoice_currency": "USD",
             "under_price_tolerance_pct": "0.5", "stale_deal_days": 180},
            {"company_id": "tenant-b", "invoice_quantity_unit": "bottle", "invoice_currency": "EUR"},
        ],
        "pricing_price_book": [
            {"id": "a1", "company_id": "tenant-a", **book},
            {"id": "b1", "company_id": "tenant-b", **book, "list_price_per_case": "500"},
        ],
        "pricing_special_prices": [
            {"id": "d-b", "company_id": "tenant-b", "customer_ref": "c1", "sku": "RUM",
             "currency": "USD", "special_price_per_case": "1", "starts_on": "2020-01-01", "status": "active"},
        ],
        "pricing_sku_profiles": [],
        "product_brand_overrides": [{"company_id": "tenant-a", "item_id": "1", "brand": "Isla"}],
    }


@pytest.fixture
def client():
    def build(*, role="owner", db=None, adapter=None):
        db = db or FakeDB(tables(), role=role)
        adapter = adapter or FakeAdapter(
            inventory=[{"qb_id": "1", "sku": "RUM", "product_name": "Rum"}],
            invoices=[_invoice("I1", "c1", "900"), _invoice("I2", "c2", "1000", rep="Ben")],
        )
        app.dependency_overrides[get_current_user] = lambda: {"sub": "user-1", "company_id": "tenant-a", "role": role}
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_adapter] = lambda: adapter
        return TestClient(app), db
    yield build
    for dep in (get_current_user, get_db, get_adapter):
        app.dependency_overrides.pop(dep, None)


def test_check_uses_only_own_tenant_records(client):
    web, db = client()
    response = web.get("/api/insights/pricing-integrity?days=30")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "analysis_only" and body["price_changes_applied"] is False
    # Tenant B's $500 book price and $1 deal would change this if they leaked.
    assert body["giveaway_needing_action"] == "100.00"
    assert body["line_counts"]["at_or_above_list"] == 1
    assert body["by_rep"][0] == {"name": "Ana", "giveaway": "100.00", "lines": 1,
                                 "by_class": {"under_price": "100.00"}}
    assert body["by_brand"][0]["name"] == "Isla"
    assert all(mode == "select" for mode, _t, _f in db.calls)


def test_source_outage_is_503_never_empty(client):
    web, _ = client(db=FakeDB(tables(), fail_tables={"pricing_price_book"}))
    response = web.get("/api/insights/pricing-integrity")
    assert response.status_code == 503 and "do not leak" not in response.text
    web, _ = client(adapter=FakeAdapter(fail=True))
    assert web.get("/api/insights/pricing-integrity").status_code == 503


def test_sales_rep_has_no_pricing_access(client):
    web, _ = client(role="sales_rep")
    assert web.get("/api/insights/pricing-integrity").status_code == 403


def test_settings_and_special_prices_need_owner_or_manager(client):
    web, db = client(role="pricing_billbacks")
    view = web.get("/api/insights/pricing-integrity/settings").json()
    assert view["configured"] is True and view["can_edit"] is False
    assert web.put("/api/insights/pricing-integrity/settings", json={
        "invoice_quantity_unit": "case", "invoice_currency": "USD"}).status_code == 403
    assert web.post("/api/insights/pricing-integrity/special-prices", json={
        "customer_ref": "c1", "sku": "RUM", "special_price_per_case": "90", "starts_on": "2026-01-01",
    }).status_code == 403


def test_owner_records_and_ends_a_deal_and_company_id_is_never_from_client(client):
    web, db = client()
    created = web.post("/api/insights/pricing-integrity/special-prices", json={
        "customer_ref": "c1", "sku": "RUM", "special_price_per_case": "90.00",
        "starts_on": "2026-01-01", "ends_on": "2026-03-31", "reason": "Launch deal",
    })
    assert created.status_code == 201, created.text
    row = db.tables["pricing_special_prices"][-1]
    assert row["company_id"] == "tenant-a" and row["created_by"] == "user-1" and row["status"] == "active"
    # Extra fields such as company_id are rejected outright.
    assert web.post("/api/insights/pricing-integrity/special-prices", json={
        "customer_ref": "c1", "sku": "RUM", "special_price_per_case": "90", "starts_on": "2026-01-01",
        "company_id": "tenant-b"}).status_code == 422
    assert web.post("/api/insights/pricing-integrity/special-prices", json={
        "customer_ref": "c1", "sku": "RUM", "special_price_per_case": 90.1, "starts_on": "2026-01-01",
    }).status_code == 422   # floats refused; money must be exact text
    listed = web.get("/api/insights/pricing-integrity/special-prices").json()
    assert [i["customer_ref"] for i in listed["items"]] == ["c1"]
    assert "company_id" not in listed["items"][0]
    # Ending tenant B's deal from tenant A finds nothing.
    other = "00000000-0000-0000-0000-000000000001"
    db.tables["pricing_special_prices"][0]["id"] = other
    assert web.post(f"/api/insights/pricing-integrity/special-prices/{other}/end").status_code == 404
    db.tables["pricing_special_prices"][-1]["id"] = "00000000-0000-0000-0000-000000000002"
    ended = web.post("/api/insights/pricing-integrity/special-prices/00000000-0000-0000-0000-000000000002/end")
    assert ended.status_code == 200
    assert db.tables["pricing_special_prices"][-1]["status"] == "ended"
    assert db.tables["pricing_special_prices"][0]["status"] == "active"


def test_owner_saves_settings_for_own_company(client):
    web, db = client(db=FakeDB({k: v for k, v in tables().items() if k != "pricing_integrity_settings"}))
    assert web.get("/api/insights/pricing-integrity/settings").json()["missing"] == [
        "invoice_quantity_unit", "invoice_currency"]
    saved = web.put("/api/insights/pricing-integrity/settings", json={
        "invoice_quantity_unit": "bottle", "invoice_currency": "USD", "stale_deal_days": 90})
    assert saved.status_code == 200, saved.text
    assert db.tables["pricing_integrity_settings"][0]["company_id"] == "tenant-a"
    assert web.get("/api/insights/pricing-integrity/settings").json()["configured"] is True
