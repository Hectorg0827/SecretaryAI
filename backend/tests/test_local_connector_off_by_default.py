"""
The separately installed local QuickBooks Desktop connector is OFF unless the
operator switches it on (LOCAL_CONNECTOR_ENABLED=true).

Ported from PR #108 (commit a2bd8b7). The connector program needs the
operator's single Conductor API key on the machine it runs on (see
connector/config.py: CONDUCTOR_API_KEY). That key reaches every company's
QuickBooks Desktop, so the connector must never be set up on a customer's
computer. The launch plan already lists the "QuickBooks Desktop helper" as
switched off in v1. When the switch is off the server refuses everything that
sets up or feeds a connector: install secrets, registration, task dispatch,
and existing connector tokens. Status pages stay readable.

conftest.py turns the switch on for the existing connector suites, the same
way it does for Logistics and Compliance; these tests turn it off explicitly.
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.auth.jwt import create_access_token
from app.config import Settings
from app.main import app

COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

REQUIRED_ENV = {
    "SECRET_KEY": "x" * 64,
    "SUPABASE_URL": "https://x.supabase.co",
    "SUPABASE_ANON_KEY": "anon",
    "SUPABASE_SERVICE_ROLE_KEY": "service",
    "DATABASE_URL": "postgresql://u:p@h:5432/d",
    "ANTHROPIC_API_KEY": "sk-ant-test",
    "BILLING_ENABLED": "false",
}


def _owner() -> dict:
    token = create_access_token({"sub": "owner-1", "company_id": COMPANY, "role": "owner"})
    return {"Authorization": f"Bearer {token}"}


def _connector() -> dict:
    token = create_access_token({"scope": "connector", "registration_id": "reg-1",
                                 "company_id": COMPANY, "connector_type": "qb_desktop"})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def db():
    mock = MagicMock()
    mock.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    app.dependency_overrides[get_db] = lambda: mock
    yield mock
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def switch_off():
    with patch("app.middleware.module_guard.get_settings",
               return_value=SimpleNamespace(local_connector_enabled=False)):
        yield


def test_switch_defaults_to_off():
    with patch.dict(os.environ, REQUIRED_ENV, clear=True):
        cfg = Settings(_env_file=None)
    assert cfg.local_connector_enabled is False


@pytest.mark.parametrize("method,path,body,auth", [
    ("POST", "/api/connectors/generate-install-secret", {}, "owner"),
    ("POST", "/api/connectors/dispatch-task", {"task_type": "fetch_customers"}, "owner"),
    ("POST", "/api/connectors/register", {
        "company_id": COMPANY, "connector_type": "qb_desktop", "connector_id": "pc-1",
        "version": "1.0", "install_secret": "synthetic-secret",
    }, "owner"),
    ("POST", "/api/connectors/registration-code", {}, "owner"),
    ("POST", "/api/connectors/register-with-code", {
        "company_id": COMPANY, "connector_type": "qb_desktop", "connector_id": "pc-1",
        "version": "1.0", "registration_code": "lbrc_" + "a" * 43,
    }, "none"),
    ("POST", "/api/connectors/heartbeat", {"registration_id": "reg-1"}, "connector"),
    ("GET", "/api/connectors/tasks", None, "connector"),
])
def test_when_off_nothing_can_set_up_or_feed_a_connector(db, switch_off, method, path, body, auth):
    headers = {"owner": _owner, "connector": _connector, "none": dict}[auth]()
    response = TestClient(app).request(method, path, json=body, headers=headers)
    assert response.status_code == 403, (path, response.status_code, response.text)
    assert "disabled" in response.json()["detail"]
    db.table.assert_not_called()


def test_when_off_the_status_page_still_answers(db, switch_off):
    response = TestClient(app).get("/api/connectors/status", headers=_owner())
    assert response.status_code == 200, response.text


def test_when_on_the_owner_can_still_create_an_install_secret(db):
    with patch("app.middleware.module_guard.get_settings",
               return_value=SimpleNamespace(local_connector_enabled=True)):
        response = TestClient(app).post("/api/connectors/generate-install-secret", headers=_owner())
    assert response.status_code == 200, response.text
    assert response.json()["install_secret"]
