"""Exporting a list makes one new sheet, holding exactly what the app shows."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api import google_sheets as sheets_api
from app.api.deps import get_adapter, get_db
from app.auth.jwt import create_access_token
from app.connectors.google_sheets import GoogleSheetsConnector
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.main import app
from lola_alert_fakes import FakeDB

URL = "/api/google-sheets/export"
ITEM = {"qb_id": "1", "product_name": "=HYPERLINK(1)", "sku": "S1", "total_qty": 12, "unit_price": 9.5}


def _auth(role="owner"):
    token = create_access_token({"sub": f"user-{role}", "company_id": "tenant-a", "role": role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def adapter(monkeypatch):
    made = SimpleNamespace(get_inventory_merged=AsyncMock(return_value=[ITEM] * 250),
                           google_sheets=MagicMock(create_with_rows=AsyncMock(return_value="https://docs.google.com/x")))
    app.dependency_overrides[get_adapter] = lambda: made
    app.dependency_overrides[get_db] = lambda: FakeDB(companies=[{"id": "tenant-a"}])
    monkeypatch.setattr("app.utils.rate_limiter.RedisRateLimiter.is_allowed", lambda *a: True)
    yield made
    app.dependency_overrides.pop(get_adapter, None)
    app.dependency_overrides.pop(get_db, None)


def _export(name="inventory", role="owner"):
    return TestClient(app).post(URL, headers=_auth(role), json={"list": name})


def test_every_product_is_exported_and_unknowns_stay_blank(adapter):
    assert _export().json() == {"url": "https://docs.google.com/x", "rows": 250}
    rows = adapter.google_sheets.create_with_rows.await_args.args[1]
    assert rows[1] == ["=HYPERLINK(1)", "S1", 12, 9.5, "unassessed", None]


def test_customers_are_exported(adapter, monkeypatch):
    account = {"name": "Bar", "email": "", "phone": "", "state": "FL", "current_balance": 10.25,
               "last_order_date": None, "avg_order_value": 0, "avg_order_value_observed": False,
               "health_status": "unknown"}
    monkeypatch.setattr(sheets_api, "list_accounts", AsyncMock(return_value={"accounts": [account]}))
    assert _export("customers").json()["rows"] == 1
    row = adapter.google_sheets.create_with_rows.await_args.args[1][1]
    assert row == ["Bar", "", "", "FL", 10.25, None, None, "unknown"]


def test_plain_answers_when_it_cannot_export(adapter):
    adapter.google_sheets.create_with_rows.side_effect = RuntimeError("token=secret")
    failed = _export()
    assert failed.status_code == 502 and "secret" not in failed.text
    adapter.get_inventory_merged.return_value = []
    assert _export().status_code == 409
    adapter.google_sheets = None
    assert "not connected" in _export().json()["detail"]


@pytest.mark.parametrize("role", ["sales_rep", "viewer", "warehouse"])
def test_other_roles_cannot_export(adapter, role):
    assert _export(role=role).status_code == 403
    adapter.google_sheets.create_with_rows.assert_not_awaited()


@pytest.mark.asyncio
async def test_text_is_stored_as_text_in_one_request():
    connector = GoogleSheetsConnector({})
    connector._service = service = MagicMock()
    create = service.spreadsheets.return_value.create
    create.return_value.execute.return_value = {"spreadsheetId": "abc"}
    assert await connector.create_with_rows("T", [["=1+1", 2, None]]) == "https://docs.google.com/spreadsheets/d/abc/edit"
    create.assert_called_once()
    assert create.call_args.kwargs["body"]["sheets"][0]["data"][0]["rowData"][0]["values"] == [
        {"userEnteredValue": {"stringValue": "=1+1"}}, {"userEnteredValue": {"numberValue": 2}}, {}]


def test_sheets_uses_the_connected_google_account():
    assert UnifiedDataAdapter({}).google_sheets is None
    creds = {"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s"}
    assert UnifiedDataAdapter({"gmail_credentials": creds}).google_sheets._creds_dict == creds
