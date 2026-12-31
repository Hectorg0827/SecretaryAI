"""A company without QuickBooks gets a clear setup message, not a server error."""
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import accounts, dashboard, inventory
from app.api.deps import get_adapter, get_current_user, get_db
from app.api.sales_ops import reports
from app.connectors.errors import QuickBooksNotConnected
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.utils.error_handler import register_error_handlers

USER = {"sub": "owner-1", "company_id": "company-1", "role": "owner"}


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(accounts.router, prefix="/accounts")
    app.include_router(inventory.router, prefix="/inventory")
    app.include_router(dashboard.router, prefix="/dashboard")
    app.include_router(reports.router, prefix="/sales")
    adapter = UnifiedDataAdapter({"id": "company-1"})
    app.dependency_overrides[get_current_user] = lambda: USER
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[get_adapter] = lambda: adapter
    app.dependency_overrides[dashboard.get_dashboard_adapter] = lambda: adapter
    monkeypatch.setattr(dashboard, "read_snapshot", lambda *a, **k: None)
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("path", [
    "/accounts/", "/inventory/", "/inventory/alerts", "/dashboard/summary",
    "/sales/sales?start=2026-11-01&end=2026-11-30&group_by=brand",
    "/sales/scorecards?start=2026-11-01&end=2026-11-30",
])
def test_pages_say_connect_quickbooks(client, path):
    response = client.get(path)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": "quickbooks_not_connected", "message": "Connect QuickBooks to see this"}


def test_a_failing_connected_quickbooks_is_still_an_outage(client):
    broken = MagicMock()
    broken.get_all_customers.side_effect = RuntimeError("provider down")
    client.app.dependency_overrides[dashboard.get_dashboard_adapter] = lambda: broken
    assert client.get("/dashboard/summary").status_code == 503


def test_existing_runtime_error_handling_still_catches_it():
    assert issubclass(QuickBooksNotConnected, RuntimeError)
