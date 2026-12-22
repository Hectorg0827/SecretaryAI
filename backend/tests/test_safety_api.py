"""Kill-switch and audit-chain endpoints (/api/safety)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.auth.jwt import create_access_token
from app.main import app
from test_kill_switch import FakeDB

pytestmark = pytest.mark.real_kill_switch

COMPANY = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.delenv("SECRETARYAI_EMERGENCY_STOP", raising=False)
    db = FakeDB()
    redis = fakeredis.FakeRedis(decode_responses=True)
    app.dependency_overrides[get_db] = lambda: db
    with patch("app.safety.kill_switch._default_redis", return_value=redis):
        yield db
    app.dependency_overrides.pop(get_db, None)


def call(method, path, role, json=None, company=COMPANY):
    token = create_access_token({"sub": f"user-{role}", "company_id": company, "role": role})
    return TestClient(app).request(method, path, json=json,
                                   headers={"Authorization": f"Bearer {token}"})


def test_any_member_can_see_state(env):
    r = call("GET", "/api/safety/automation", "viewer")
    assert r.status_code == 200
    assert r.json()["paused"] is False and r.json()["can_toggle"] is False


def test_owner_pauses_and_resumes_with_audit(env):
    r = call("POST", "/api/safety/automation/pause", "owner", {"reason": "Checking a wrong order"})
    assert r.status_code == 200 and r.json()["paused"] is True
    assert call("GET", "/api/safety/automation", "sales_rep").json()["paused"] is True
    r = call("POST", "/api/safety/automation/resume", "owner", {})
    assert r.status_code == 200 and r.json()["paused"] is False
    actions = [(a["action_type"], a["actor"]) for a in env.store["action_log"]]
    assert actions == [("automation_paused", "user-owner"), ("automation_resumed", "user-owner")]


@pytest.mark.parametrize("role", ["viewer", "sales_rep", "back_office", "finance_controller"])
def test_non_leaders_cannot_toggle(env, role):
    assert call("POST", "/api/safety/automation/pause", role, {}).status_code == 403
    assert "action_log" not in env.store


def test_manager_needs_owner_permission(env):
    assert call("POST", "/api/safety/automation/pause", "manager", {}).status_code == 403
    assert call("PUT", "/api/safety/automation/manager-access", "manager",
                {"allowed": True}).status_code == 403
    assert call("PUT", "/api/safety/automation/manager-access", "owner",
                {"allowed": True}).status_code == 200
    r = call("POST", "/api/safety/automation/pause", "manager", {"reason": "x"})
    assert r.status_code == 200 and r.json()["paused"] is True


def test_tenant_isolation(env):
    call("POST", "/api/safety/automation/pause", "owner", {})
    other = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    assert call("GET", "/api/safety/automation", "owner", company=other).json()["paused"] is False


def test_platform_stop_visible(env, monkeypatch):
    monkeypatch.setenv("SECRETARYAI_EMERGENCY_STOP", "true")
    body = call("GET", "/api/safety/automation", "viewer").json()
    assert body["paused"] is True and body["platform_emergency_stop"] is True


def test_computer_use_start_refused_when_paused(env):
    call("POST", "/api/safety/automation/pause", "owner", {})
    with patch("app.middleware.module_guard.get_settings",
               return_value=SimpleNamespace(computer_use_enabled=True)), \
         patch("app.api.computer_use.settings", SimpleNamespace(computer_use_enabled=True)):
        r = call("POST", "/api/computer-use/start", "owner", {"app_name": "QB", "task": "read"})
    assert r.status_code == 423


def test_verify_audit_chain(monkeypatch):
    db = MagicMock()
    db.rpc.return_value.execute.return_value = MagicMock(
        data=[{"ok": False, "rows_checked": 7, "first_broken_seq": 4,
               "problem": "row content does not match its hash"}])
    app.dependency_overrides[get_db] = lambda: db
    try:
        assert call("GET", "/api/safety/audit/verify", "viewer").status_code == 403
        r = call("GET", "/api/safety/audit/verify", "owner")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert r.status_code == 200
    assert r.json() == {"intact": False, "rows_checked": 7, "first_broken_seq": 4,
                        "problem": "row content does not match its hash"}
    db.rpc.assert_called_with("verify_action_log_chain", {"p_company_id": COMPANY})


def test_verify_audit_chain_unavailable_is_503():
    db = MagicMock()
    db.rpc.side_effect = ConnectionError
    app.dependency_overrides[get_db] = lambda: db
    try:
        assert call("GET", "/api/safety/audit/verify", "owner").status_code == 503
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_resume_with_failed_audit_returns_503_and_stays_paused(env):
    call("POST", "/api/safety/automation/pause", "owner", {"reason": "stop"})
    env.fail_audit = True
    assert call("POST", "/api/safety/automation/resume", "owner", {}).status_code == 503
    env.fail_audit = False
    assert call("GET", "/api/safety/automation", "viewer").json()["paused"] is True
