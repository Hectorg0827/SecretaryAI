"""
Only an approver (owner or manager) may cancel a workflow run.

Ported from PR #108 (commit 1b5808e). Cancelling a run (for example a
re-order workflow waiting for approval) is an approval decision, but
POST /api/workflows/{run_id}/cancel accepted any signed-in role in the
company, including viewers and sales reps. The company check (a run from
another company is 404) was already in place and is unchanged.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.auth.jwt import create_access_token
from app.main import app

COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture
def db():
    mock = MagicMock()
    # The run belongs to the caller's company.
    mock.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value.data = [
        {"id": "run-1"}
    ]
    app.dependency_overrides[get_db] = lambda: mock
    yield mock
    app.dependency_overrides.pop(get_db, None)


def _cancel(role: str):
    token = create_access_token({"sub": f"user-{role}", "company_id": COMPANY, "role": role})
    return TestClient(app).post("/api/workflows/run-1/cancel", headers={"Authorization": f"Bearer {token}"})


@pytest.mark.parametrize("role", [
    "viewer", "sales_rep", "back_office",
    "finance_controller", "ar_specialist", "ap_specialist", "pricing_billbacks",
])
def test_non_approver_cannot_cancel_a_workflow(db, role):
    response = _cancel(role)
    assert response.status_code == 403, (role, response.status_code, response.text)
    db.table.assert_not_called()


@pytest.mark.parametrize("role", ["owner", "manager"])
def test_approver_can_still_cancel(db, role):
    response = _cancel(role)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
