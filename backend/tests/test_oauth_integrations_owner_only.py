"""
Only the company owner may connect or disconnect QuickBooks Online and Gmail.

Ported from PR #108 (commit 9ca4f6e). The default branch already makes Outlook,
QuickBooks Desktop and account settings owner-only (see
tests/test_manager_owner_only_api.py); the QuickBooks Online and Gmail OAuth
routes accepted ANY signed-in role, so a viewer could disconnect the company's
QuickBooks or re-point it at a different QuickBooks company.

No real database, Redis state or provider is contacted: every side-effect
helper is replaced, and each test records whether one was reached.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.main import app

COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

ROUTES = [
    ("GET", "/auth/qbo/connect-url"),
    ("GET", "/auth/qbo/connect"),
    ("DELETE", "/auth/qbo/disconnect"),
    ("GET", "/auth/gmail/connect-url"),
    ("DELETE", "/auth/gmail/disconnect"),
]
NON_OWNER_ROLES = [
    "manager", "back_office", "sales_rep", "viewer",
    "finance_controller", "ar_specialist", "ap_specialist", "pricing_billbacks",
]


def _headers(role: str) -> dict:
    token = create_access_token({"sub": f"user-{role}", "company_id": COMPANY, "role": role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def side_effects():
    """Replace every helper that could touch Redis, the database or a provider."""
    reached = MagicMock()
    supabase_client = MagicMock()
    # No stored Google token: disconnect only clears the row.
    supabase_client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [{}]

    async def qbo_start_state(_company_id):
        reached("qbo_state")
        return "synthetic-state"

    def state_set(_state, _company_id):
        reached("state_set")

    def qbo_read_refresh(_company_id):
        reached("qbo_read")
        return None  # nothing stored, so nothing to revoke at Intuit

    def qbo_clear_connection(_company_id):
        reached("qbo_clear")

    def create_client(*_args):
        reached("google_db")
        return supabase_client

    with patch("app.api.auth._qbo_start_state", new=qbo_start_state), \
         patch("app.api.auth._state_set", new=state_set), \
         patch("app.api.auth._qbo_read_refresh", new=qbo_read_refresh), \
         patch("app.api.auth._qbo_clear_connection", new=qbo_clear_connection), \
         patch("app.api.auth.revoke_google_token", new=AsyncMock()), \
         patch("supabase.create_client", new=create_client):
        yield reached


@pytest.mark.parametrize("role", NON_OWNER_ROLES)
@pytest.mark.parametrize("method,path", ROUTES)
def test_non_owner_is_refused_before_any_side_effect(side_effects, method, path, role):
    client = TestClient(app, follow_redirects=False)
    response = client.request(method, path, headers=_headers(role))
    assert response.status_code == 403, (role, path, response.status_code)
    side_effects.assert_not_called()


@pytest.mark.parametrize("method,path", ROUTES)
def test_owner_still_passes_the_gate(side_effects, method, path):
    client = TestClient(app, follow_redirects=False)
    response = client.request(method, path, headers=_headers("owner"))
    assert response.status_code in (200, 307), (path, response.status_code, response.text)
    side_effects.assert_called()
