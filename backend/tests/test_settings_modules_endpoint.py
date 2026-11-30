"""GET /api/settings/modules tells the web app which optional modules are on.

The web app hides the menu entries and routes of switched-off modules
(docs/ACTION_PLAN_TO_LAUNCH.md step 1.6). This endpoint is a display hint
only; the module routers refuse requests on their own (test_v1_module_switches).
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.main import app


def _auth(role: str) -> dict:
    token = create_access_token({"sub": f"user-{role}", "company_id": "tenant-a", "role": role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client():
    return TestClient(app)


def _switches(logistics: bool, compliance: bool, computer_use: bool):
    return SimpleNamespace(
        logistics_enabled=logistics,
        compliance_enabled=compliance,
        computer_use_enabled=computer_use,
    )


@pytest.mark.parametrize(
    "switches",
    [(False, False, False), (True, False, True), (False, True, False), (True, True, True)],
)
def test_reports_exactly_the_server_switches(client, switches):
    with patch("app.api.settings.get_settings", return_value=_switches(*switches)):
        response = client.get("/api/settings/modules", headers=_auth("owner"))
    assert response.status_code == 200
    assert response.json() == dict(zip(("logistics", "compliance", "computer_use"), switches))


@pytest.mark.parametrize("role", ["owner", "manager", "sales_rep", "back_office", "viewer"])
def test_every_signed_in_role_can_read_it(client, role):
    with patch("app.api.settings.get_settings", return_value=_switches(False, False, False)):
        response = client.get("/api/settings/modules", headers=_auth(role))
    assert response.status_code == 200
    assert set(response.json()) == {"logistics", "compliance", "computer_use"}


def test_requires_sign_in(client):
    response = client.get("/api/settings/modules")
    assert response.status_code in (401, 403)


def test_module_routers_still_refuse_when_off_whatever_the_hint_says(client):
    """Hiding is cosmetic: a switched-off router answers 403 by itself."""
    off = SimpleNamespace(logistics_enabled=False, compliance_enabled=False)
    with patch("app.middleware.module_guard.get_settings", return_value=off):
        for path in ("/api/logistics/warehouses", "/api/compliance/licenses"):
            response = client.get(path, headers=_auth("owner"))
            assert response.status_code == 403, (path, response.status_code)
            assert "disabled on this server" in response.json()["detail"]
