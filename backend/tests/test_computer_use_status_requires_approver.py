"""
Only an approver (owner or manager) may watch a screen-control session.

Ported from PR #108 (commit 9ca4f6e). Starting a Computer Use session and
approving or rejecting its steps were already owner/manager-only, but
GET /api/computer-use/sessions/{id} let any role in the company read the
session, including the data it extracted from the screen and the step
waiting for approval. Computer Use is switched off by default in v1; the
module switch is turned on here only to reach the route.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.main import app

COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SESSION = {
    "session_id": "cu-1", "company_id": COMPANY, "status": "awaiting_approval",
    "app_name": "QuickBooks", "task": "export the customer list",
    "steps_completed": "3", "started_at": "2026-12-01T00:00:00+00:00",
    "result": "", "error": "", "pending_approval": "",
}


@pytest.fixture
def session_store():
    reader = AsyncMock(return_value=dict(SESSION))
    with patch("app.middleware.module_guard.get_settings",
               return_value=SimpleNamespace(computer_use_enabled=True)), \
         patch("app.api.computer_use._read", new=reader):
        yield reader


def _status(role: str):
    token = create_access_token({"sub": f"user-{role}", "company_id": COMPANY, "role": role})
    return TestClient(app).get("/api/computer-use/sessions/cu-1",
                               headers={"Authorization": f"Bearer {token}"})


@pytest.mark.parametrize("role", ["viewer", "sales_rep", "back_office"])
def test_non_approver_cannot_read_a_session(session_store, role):
    response = _status(role)
    assert response.status_code == 403, (role, response.status_code, response.text)
    session_store.assert_not_awaited()


@pytest.mark.parametrize("role", ["owner", "manager"])
def test_approver_can_still_read_the_session(session_store, role):
    response = _status(role)
    assert response.status_code == 200, response.text
    assert response.json()["task"] == "export the customer list"
