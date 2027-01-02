"""Least-privilege checks for the warehouse, compliance and accounting roles."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.auth.rbac import ROLE_PERMISSIONS
from app.domain.finance_access import finance_scopes_for_role
from app.middleware.department_role_boundary import (
    DEPARTMENT_ROLES, DepartmentRoleBoundaryMiddleware, department_endpoint_allowed,
)

ADMIN_PERMS = {"view_all", "manage_users", "manage_billing", "approve_actions",
               "trigger_actions", "view_financials", "manage_inventory",
               "manage_team_tasks", "manage_knowledge", "view_customers",
               "view_own_accounts", "view_pricing", "draft_purchase_orders"}


def test_department_roles_have_exact_least_privilege_sets():
    assert ROLE_PERMISSIONS["warehouse"] == {"view_inventory", "view_orders", "use_team_workspace"}
    assert ROLE_PERMISSIONS["compliance"] == {
        "view_compliance_calendar", "manage_compliance", "use_team_workspace"}
    assert ROLE_PERMISSIONS["accounting"] == {"view_finance_workspace", "use_team_workspace"}
    for role in DEPARTMENT_ROLES:
        assert not ROLE_PERMISSIONS[role] & ADMIN_PERMS


def test_accounting_finance_scope_is_ar_ap_only():
    assert finance_scopes_for_role("accounting") == frozenset({"ar", "ap"})
    assert finance_scopes_for_role("warehouse") == frozenset()
    assert finance_scopes_for_role("compliance") == frozenset()


def test_only_owner_and_manager_manage_tasks_and_knowledge():
    for perm in ("manage_team_tasks", "manage_knowledge"):
        holders = {role for role, perms in ROLE_PERMISSIONS.items() if perm in perms}
        assert holders == {"owner", "manager"}


def test_finance_roles_unchanged():
    assert ROLE_PERMISSIONS["finance_controller"] == {"view_finance_workspace", "use_team_workspace"}
    assert ROLE_PERMISSIONS["pricing_billbacks"] == {
        "view_finance_workspace", "view_pricing", "use_team_workspace"}


@pytest.mark.parametrize("role,method,path,allowed", [
    ("warehouse", "GET", "/api/inventory", True),
    ("warehouse", "GET", "/api/inventory/alerts", True),
    ("warehouse", "GET", "/api/pick/products", True),
    ("warehouse", "GET", "/api/pick/customers", False),
    ("compliance", "GET", "/api/pick/products", True),
    ("compliance", "GET", "/api/pick/suppliers", False),
    ("accounting", "GET", "/api/pick/products", False),
    ("warehouse", "POST", "/api/logistics/warehouse/pick-plan", True),
    ("warehouse", "POST", "/api/logistics/warehouse/claim-preview", True),
    ("warehouse", "POST", "/api/warehouse/pick-plan", False),  # no such route
    ("warehouse", "POST", "/api/logistics/orders", False),
    ("warehouse", "GET", "/api/logistics/warehouse/pick-plan", False),
    ("warehouse", "GET", "/api/accounts", False),
    ("warehouse", "GET", "/api/finance/workspace", False),
    ("warehouse", "POST", "/api/inventory", False),
    ("compliance", "GET", "/api/workspace/home", True),
    ("compliance", "GET", "/api/settings/modules", True),
    ("compliance", "GET", "/api/settings/company", False),
    ("compliance", "GET", "/api/compliance/licenses", True),
    ("compliance", "POST", "/api/compliance/licenses", True),
    ("compliance", "DELETE", "/api/compliance/licenses/x", False),
    ("compliance", "GET", "/api/compliance/../admin", False),
    ("warehouse", "GET", "/api/compliance/licenses", False),
    ("warehouse", "GET", "/api/team-link/feed", True),
    ("compliance", "POST", "/api/chat/message", False),
    ("accounting", "GET", "/api/finance/workspace", True),
    ("accounting", "GET", "/api/finance/ar-payment-preview", False),
    ("accounting", "GET", "/api/dashboard/summary", False),
    ("accounting", "DELETE", "/api/workspace/tasks/x", False),
    ("accounting", "GET", "/api/workspace/../admin", False),
    ("accounting", "GET", "/api/workspace//home", False),
    ("manager", "GET", "/api/workspace/home", False),  # not a department role
])
def test_endpoint_allowlist(role, method, path, allowed):
    assert department_endpoint_allowed(role, method, path) is allowed


def _client():
    app = FastAPI()
    app.add_middleware(DepartmentRoleBoundaryMiddleware)

    @app.get("/api/accounts")
    def accounts():
        return {"ok": True}

    @app.get("/api/workspace/home")
    def home():
        return {"ok": True}
    return TestClient(app)


@pytest.mark.parametrize("role", sorted(DEPARTMENT_ROLES))
def test_middleware_blocks_legacy_routes_for_department_roles(role):
    token = create_access_token({"sub": "u1", "company_id": "c1", "role": role})
    client = _client()
    denied = client.get("/api/accounts", headers={"Authorization": f"Bearer {token}"})
    assert denied.status_code == 403
    assert client.get("/api/workspace/home",
                      headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_middleware_ignores_forged_and_other_roles():
    client = _client()
    owner = create_access_token({"sub": "u1", "company_id": "c1", "role": "owner"})
    assert client.get("/api/accounts", headers={"Authorization": f"Bearer {owner}"}).status_code == 200
    # An unsigned/forged token is not trusted by the boundary; RBAC rejects it later.
    assert client.get("/api/accounts", headers={"Authorization": "Bearer x.y.z"}).status_code == 200


def test_migration_is_additive_and_preserves_finance_roles_conditionally():
    sql = Path(__file__).resolve().parents[1].joinpath(
        "supabase/migrations/20261221110000_department_staff_roles.sql").read_text()
    for role in ("warehouse", "compliance", "accounting", "owner", "viewer"):
        assert f"'{role}'" in sql
    assert "position(quote_literal(role_name) IN current_definition)" in sql
    assert "Unexpected preexisting user role" in sql


def test_invite_flow_accepts_new_roles_only():
    from pydantic import ValidationError
    from app.api import team
    for role in ("warehouse", "compliance", "accounting", "sales_rep", "back_office"):
        assert team.InviteTeamRequest(email="a@b.co", full_name="Ana Test", role=role).role == role
    for role in ("owner", "viewer"):
        with pytest.raises(ValidationError):
            team.InviteTeamRequest(email="a@b.co", full_name="Ana Test", role=role)



@pytest.mark.parametrize("name", ["pick-plan", "cycle-count", "capacity", "claim-preview"])
def test_warehouse_role_reaches_the_real_mounted_preview_routes(name):
    """The allowlist must name routes the app actually serves: the boundary
    must not 403, so the route's own body validation (422) answers."""
    from app.main import app
    token = create_access_token({"sub": "u1", "company_id": "c1", "role": "warehouse"})
    with TestClient(app) as client:
        real = client.post(f"/api/logistics/warehouse/{name}", json={},
                           headers={"Authorization": f"Bearer {token}"})
        assert real.status_code == 422, real.text
        legacy = client.get("/api/accounts", headers={"Authorization": f"Bearer {token}"})
        assert legacy.status_code == 403
