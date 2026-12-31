"""Pricing tiers and plan entitlements.

Covers: the catalog (integer cents, tiers, revenue bands), parity between the
Python catalog and the SQL seed migration, Stripe price IDs from
configuration only, the /api/billing/plans and /api/billing/entitlements
responses, and the real require_entitlement gate on mounted routers
(without the autouse conftest override).
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import entitlements as ent

_MIGRATIONS = Path(__file__).resolve().parents[1] / "supabase" / "migrations"
# The table, RLS and grants come from the first pricing migration.
MIGRATION_SCHEMA = _MIGRATIONS / "20261221150000_pricing_tiers_and_entitlements.sql"
# Prices and plan contents come from the latest pricing seed.
MIGRATION = _MIGRATIONS / "20261222160000_pricing_update_2026_12_22.sql"


class _Query:
    def __init__(self, rows, fail=False):
        self.rows, self.fail = rows, fail

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        if self.fail:
            raise RuntimeError("db down")
        return SimpleNamespace(data=self.rows)


class FakeDB:
    def __init__(self, tables=None, fail=False):
        self.tables, self.fail = tables or {}, fail
        self.seen = []

    def table(self, name):
        self.seen.append(name)
        return _Query(self.tables.get(name, []), self.fail)


USER = {"sub": "u1", "company_id": "tenant-a", "role": "owner"}


# ── Catalog ──────────────────────────────────────────────────────────────────

def test_public_tiers_and_prices_in_integer_cents():
    public = [p for p in ent.PLANS.values() if p.is_public]
    assert [p.id for p in sorted(public, key=lambda p: p.sort_order)] == [
        "starter", "professional", "enterprise"]
    assert ent.PLANS["starter"].price_monthly_cents == 39_900
    assert ent.PLANS["professional"].price_monthly_cents == 69_900
    assert ent.PLANS["enterprise"].price_monthly_cents == 109_900
    assert ent.PLANS["enterprise"].price_monthly_max_cents == 159_900
    # Yearly is exactly ten months (two months free) on every public plan.
    for plan in public:
        assert plan.price_yearly_cents == plan.price_monthly_cents * 10, plan.id
    for plan in ent.PLANS.values():
        for value in (plan.price_monthly_cents, plan.price_yearly_cents,
                      plan.revenue_band_min_cents):
            assert isinstance(value, int) and not isinstance(value, bool) and value >= 0


def test_revenue_bands_are_contiguous():
    s, p, e = (ent.PLANS[k] for k in ("starter", "professional", "enterprise"))
    assert s.revenue_band_min_cents == 1_000_000 * 100
    assert s.revenue_band_max_cents == p.revenue_band_min_cents == 3_000_000 * 100
    assert p.revenue_band_max_cents == e.revenue_band_min_cents == 10_000_000 * 100
    assert e.revenue_band_max_cents is None  # $50M+ is open-ended


def test_tiers_are_strict_supersets_and_logistics_is_professional():
    s, p, e = (set(ent.PLANS[k].features) for k in ("starter", "professional", "enterprise"))
    assert s < p < e
    assert "logistics_pipeline" not in s and "logistics_pipeline" in p
    assert "compliance" in e and "compliance" not in p
    assert ent.minimum_plan_for("logistics_pipeline").id == "professional"
    assert ent.minimum_plan_for("api_access").id == "enterprise"
    assert ent.minimum_plan_for("dashboard").id == "starter"
    # 2026-12-22 owner decision: Desktop helper in every plan, WhatsApp from Professional.
    assert ent.minimum_plan_for("qb_desktop").id == "starter"
    assert ent.minimum_plan_for("whatsapp").id == "professional"
    for plan in ent.PLANS.values():
        assert set(plan.features) <= set(ent.FEATURE_LABELS)


def test_legacy_growth_keeps_professional_features_but_is_not_sold():
    assert ent.PLANS["growth"].is_public is False
    assert set(ent.PLANS["growth"].features) == set(ent.PLANS["professional"].features)


def test_unknown_plan_has_no_features():
    assert ent.has_feature("platinum", "dashboard") is False
    assert ent.has_feature(None, "dashboard") is False


def test_unknown_feature_key_is_a_programming_error():
    with pytest.raises(ValueError):
        ent.require_entitlement("not_a_feature")


# ── Migration parity ─────────────────────────────────────────────────────────

def _sql() -> str:
    return MIGRATION.read_text()


def test_migration_seed_matches_catalog_prices_and_limits():
    sql = _sql()
    for plan_id in ("starter", "professional", "enterprise"):
        plan = ent.PLANS[plan_id]
        row = re.search(rf"\('{plan_id}', '{plan.name}',(.*?)\)\s*[,\n]", sql, re.S)
        assert row, plan_id
        text = row.group(1)
        assert f" {plan.max_users}, {plan.max_skus}," in text
        assert f"{plan.price_monthly_cents}," in text
        assert f"{plan.price_yearly_cents}," in text
        assert f"'{plan.audience}', {plan.max_locations}," in text


def test_migration_seed_matches_catalog_entitlements():
    sql = _sql()
    for plan_id in ("starter", "professional", "growth", "enterprise"):
        block = re.search(rf"when '{plan_id}' then array\[(.*?)\]", sql, re.S)
        assert block, plan_id
        seeded = re.findall(r"'([a-z_]+)'", block.group(1))
        assert seeded == list(ent.PLANS[plan_id].features), plan_id


def test_migration_is_backend_only_and_has_no_price_ids():
    sql = MIGRATION_SCHEMA.read_text()
    assert "enable row level security" in sql
    assert "revoke all on table public.plan_entitlements from public, anon, authenticated" in sql
    for text in (sql, _sql()):
        assert not re.search(r"price_[A-Za-z0-9]{8,}", text.replace("price_monthly", "").replace("price_yearly", ""))


def test_price_update_changes_data_only():
    code = [line.split("--", 1)[0] for line in _sql().lower().splitlines()]
    sql = "\n".join(code)
    for forbidden in ("grant ", "revoke ", "create table", "alter table", "drop ", "policy", "truncate"):
        assert forbidden not in sql, forbidden
    assert "truncate" not in sql.lower()


# ── Stripe price IDs come from configuration ────────────────────────────────

def test_configured_price_id_reads_env(monkeypatch):
    monkeypatch.setenv("STRIPE_PRICE_PROFESSIONAL_MONTHLY", "price_TestProMonthly1")
    assert ent.configured_price_id("professional", "monthly") == "price_TestProMonthly1"
    assert ent.configured_price_id("professional", "yearly") is None
    assert ent.plan_id_for_configured_price("price_TestProMonthly1") == "professional"


def test_malformed_configured_price_id_is_ignored(monkeypatch):
    monkeypatch.setenv("STRIPE_PRICE_STARTER_MONTHLY", "sk_live_oops")
    assert ent.configured_price_id("starter", "monthly") is None
    assert ent.configured_price_id("../etc", "monthly") is None
    assert ent.configured_price_id("starter", "weekly") is None


def test_checkout_resolver_prefers_config_then_db(monkeypatch):
    from app.api import billing
    plan = {"id": "starter", "stripe_price_id_monthly": "price_FromDatabase1"}
    assert billing._resolve_price_id(plan, "monthly") == "price_FromDatabase1"
    monkeypatch.setenv("STRIPE_PRICE_STARTER_MONTHLY", "price_FromConfig1")
    assert billing._resolve_price_id(plan, "monthly") == "price_FromConfig1"
    assert billing._resolve_price_id(plan, "weekly") is None


# ── Dependency behaviour ─────────────────────────────────────────────────────

def _billing(monkeypatch, enabled=True):
    monkeypatch.setattr(ent, "get_settings", lambda: SimpleNamespace(billing_enabled=enabled))


def _sub(plan_id):
    return FakeDB({"company_subscriptions": [{"plan_id": plan_id, "status": "active"}]})


def test_starter_is_refused_logistics_with_upgrade_detail(monkeypatch):
    _billing(monkeypatch)
    check = ent.require_entitlement("logistics_pipeline")
    with pytest.raises(HTTPException) as err:
        check(user=USER, db=_sub("starter"))
    assert err.value.status_code == 403
    assert err.value.detail["code"] == "plan_upgrade_required"
    assert err.value.detail["required_plan"] == "professional"
    assert "Settings > Billing" in err.value.detail["message"]


def test_professional_gets_logistics(monkeypatch):
    _billing(monkeypatch)
    out = ent.require_entitlement("logistics_pipeline")(user=USER, db=_sub("professional"))
    assert out == {"feature": "logistics_pipeline", "plan": "professional"}


def test_unknown_plan_fails_closed(monkeypatch):
    _billing(monkeypatch)
    with pytest.raises(HTTPException) as err:
        ent.require_entitlement("dashboard")(user=USER, db=_sub("platinum"))
    assert err.value.status_code == 403


def test_no_subscription_is_402(monkeypatch):
    _billing(monkeypatch)
    with pytest.raises(HTTPException) as err:
        ent.require_entitlement("dashboard")(user=USER, db=FakeDB())
    assert err.value.status_code == 402


def test_db_failure_is_503_not_allowed(monkeypatch):
    _billing(monkeypatch)
    with pytest.raises(HTTPException) as err:
        ent.require_entitlement("dashboard")(user=USER, db=FakeDB(fail=True))
    assert err.value.status_code == 503


def test_billing_disabled_allows_everything_without_db(monkeypatch):
    _billing(monkeypatch, enabled=False)
    db = FakeDB(fail=True)
    out = ent.require_entitlement("api_access")(user=USER, db=db)
    assert out["billing"] == "disabled" and db.seen == []


def test_missing_company_is_400(monkeypatch):
    _billing(monkeypatch)
    with pytest.raises(HTTPException) as err:
        ent.require_entitlement("dashboard")(user={"role": "owner"}, db=_sub("starter"))
    assert err.value.status_code == 400


def test_check_limit(monkeypatch):
    _billing(monkeypatch)
    ent.check_limit("starter", "max_users", 4)  # 5th user fits
    with pytest.raises(HTTPException) as err:
        ent.check_limit("starter", "max_users", 5)
    assert err.value.detail["code"] == "plan_limit_reached"
    assert err.value.detail["required_plan"] == "professional"
    _billing(monkeypatch, enabled=False)
    ent.check_limit("starter", "max_users", 500)


# ── Mounted routers use the real gate ────────────────────────────────────────

GATED = {
    "/api/logistics": "logistics_pipeline",
    "/api/workflows": "workflow_automation",
    "/api/compliance": "compliance",
    "/api/computer-use": "computer_use",
    "/api/finance": "finance_workspace",
}


def _route_entitlements():
    from fastapi.routing import iter_route_contexts
    from app.main import app
    found: dict[str, set[str]] = {}
    for context in iter_route_contexts(app.routes):
        path = getattr(context, "path", "") or ""
        names = set()
        stack = [getattr(context, "dependant", None)]
        while stack:
            dep = stack.pop()
            if dep is None:
                continue
            q = getattr(getattr(dep, "call", None), "__qualname__", "") or ""
            if q.startswith("require_entitlement.<"):
                names.add(q[len("require_entitlement.<"):-1])
            stack.extend(getattr(dep, "dependencies", []) or [])
        for dep in getattr(context, "dependencies", ()) or ():
            q = getattr(getattr(dep, "dependency", None), "__qualname__", "") or ""
            if q.startswith("require_entitlement.<"):
                names.add(q[len("require_entitlement.<"):-1])
        found.setdefault(path, set()).update(names)
    return found


def test_premium_routers_are_entitlement_gated():
    routes = _route_entitlements()
    for prefix, feature in GATED.items():
        matching = {p: f for p, f in routes.items() if p.startswith(prefix + "/")}
        assert matching, prefix
        if prefix == "/api/finance":
            matching = {p: f for p, f in matching.items() if "ar-" not in p and "ar_" not in p}
        for path, features in matching.items():
            assert feature in features, f"{path} is not gated by {feature}"


def test_core_starter_routers_are_not_entitlement_gated():
    routes = _route_entitlements()
    for prefix in ("/api/dashboard", "/api/chat", "/api/briefing", "/api/billing", "/api/settings"):
        for path, features in routes.items():
            if path.startswith(prefix + "/"):
                assert not features, f"{path} unexpectedly gated by {features}"


def test_starter_tenant_gets_403_from_real_logistics_route(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api.deps import get_db
    from app.auth.rbac import get_current_user
    from conftest import _subscription_dependencies

    _billing(monkeypatch)
    saved = dict(app.dependency_overrides)
    try:
        for dep in _subscription_dependencies():
            if getattr(dep, "__qualname__", "").startswith("require_entitlement"):
                app.dependency_overrides.pop(dep, None)
        app.dependency_overrides[get_current_user] = lambda: USER
        app.dependency_overrides[get_db] = lambda: _sub("starter")
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/api/logistics/warehouses")
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["required_plan"] == "professional"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)


# ── Billing API responses ────────────────────────────────────────────────────

def _client(db, user=USER):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api.deps import get_db
    from app.auth.rbac import get_current_user
    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app), saved


def _restore(saved):
    from app.main import app
    app.dependency_overrides.clear()
    app.dependency_overrides.update(saved)


def test_plans_endpoint_hides_legacy_and_price_ids():
    db = FakeDB({"subscription_plans": [
        {"id": "growth", "name": "Growth", "is_public": False},
        {"id": "enterprise", "name": "Enterprise", "stripe_price_id_monthly": "price_x"},
        {"id": "starter", "name": "Starter", "stripe_price_id_monthly": "price_y"},
    ]})
    client, saved = _client(db)
    try:
        body = client.get("/api/billing/plans").json()
    finally:
        _restore(saved)
    assert [p["id"] for p in body["plans"]] == ["starter", "enterprise"]
    starter = body["plans"][0]
    assert starter["price_monthly_cents"] == 39_900
    assert "logistics_pipeline" not in starter["entitlements"]
    assert "stripe_price_id_monthly" not in starter
    assert body["plans"][1]["price_monthly_max_cents"] == 159_900


def test_entitlements_endpoint_reports_current_plan_and_upgrades():
    client, saved = _client(_sub("starter"), user={**USER, "role": "viewer"})
    try:
        body = client.get("/api/billing/entitlements").json()
    finally:
        _restore(saved)
    assert body["plan_id"] == "starter"
    assert "dashboard" in body["entitlements"]
    assert [p["id"] for p in body["upgrades"]] == ["professional", "enterprise"]


def test_entitlements_endpoint_without_subscription():
    client, saved = _client(FakeDB())
    try:
        body = client.get("/api/billing/entitlements").json()
    finally:
        _restore(saved)
    assert body["plan"] is None and body["entitlements"] == []
    assert [p["id"] for p in body["upgrades"]] == ["starter", "professional", "enterprise"]


# ── Seat limit on team invitations ──────────────────────────────────────────


def test_seat_limit_blocks_sixth_starter_user(monkeypatch):
    _billing(monkeypatch)
    users = [{"id": f"u{i}"} for i in range(5)]
    db = FakeDB({"company_subscriptions": [{"plan_id": "starter"}], "users": users})
    with pytest.raises(HTTPException) as err:
        ent.require_user_seat_available()(user=USER, db=db)
    assert err.value.status_code == 403
    assert err.value.detail["code"] == "plan_limit_reached"


def test_seat_limit_allows_under_limit_and_when_billing_off(monkeypatch):
    _billing(monkeypatch)
    db = FakeDB({"company_subscriptions": [{"plan_id": "professional"}],
                 "users": [{"id": "u1"}] * 5})
    assert ent.require_user_seat_available()(user=USER, db=db) is None
    _billing(monkeypatch, enabled=False)
    assert ent.require_user_seat_available()(user=USER, db=FakeDB(fail=True)) is None


def test_team_invitation_route_carries_seat_limit():
    routes = _route_entitlements()
    assert "limit:max_users" in routes.get("/api/team/invitations", set())


class _FilteringQuery:
    def __init__(self, rows):
        self.rows, self.filters = rows, []

    def select(self, *_a):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def execute(self):
        return SimpleNamespace(data=[r for r in self.rows
                                     if all(r.get(f) == v for f, v in self.filters)])


class _FilteringDB:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return _FilteringQuery(self.tables.get(name, []))


def _team(active: int, inactive: int, company="tenant-a"):
    return ([{"id": f"a{i}", "company_id": company, "is_active": True} for i in range(active)]
            + [{"id": f"x{i}", "company_id": company, "is_active": False} for i in range(inactive)])


def test_deactivated_members_do_not_hold_seats(monkeypatch):
    """PR #277 review: removing a member (is_active=false) must free a seat."""
    _billing(monkeypatch)
    subs = [{"company_id": "tenant-a", "plan_id": "starter"}]
    db = _FilteringDB({"company_subscriptions": subs, "users": _team(active=4, inactive=3)})
    assert ent.require_user_seat_available()(user=USER, db=db) is None
    full = _FilteringDB({"company_subscriptions": subs, "users": _team(active=5, inactive=3)})
    with pytest.raises(HTTPException) as err:
        ent.require_user_seat_available()(user=USER, db=full)
    assert err.value.detail["code"] == "plan_limit_reached"


def test_other_tenants_users_do_not_count(monkeypatch):
    _billing(monkeypatch)
    db = _FilteringDB({
        "company_subscriptions": [{"company_id": "tenant-a", "plan_id": "starter"}],
        "users": _team(active=1, inactive=0) + _team(active=20, inactive=0, company="tenant-b"),
    })
    assert ent.require_user_seat_available()(user=USER, db=db) is None


def test_plan_check_never_opens_the_database_while_billing_is_off(monkeypatch):
    """Billing off: the gate is a no-op and must not need a database at all."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from app.api.deps import get_db
    from app.auth.rbac import get_current_user

    _billing(monkeypatch, enabled=False)
    app = FastAPI()

    @app.get("/gated", dependencies=[Depends(ent.require_entitlement("computer_use"))])
    def gated():
        return {"ok": True}

    def broken_db():
        raise AssertionError("database opened while billing is off")

    app.dependency_overrides[get_current_user] = lambda: USER
    app.dependency_overrides[get_db] = broken_db
    response = TestClient(app).get("/gated")
    assert response.status_code == 200 and response.json() == {"ok": True}


def test_plan_check_still_uses_the_database_when_billing_is_on(monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from app.api.deps import get_db
    from app.auth.rbac import get_current_user

    _billing(monkeypatch)
    app = FastAPI()

    @app.get("/gated", dependencies=[Depends(ent.require_entitlement("logistics_pipeline"))])
    def gated():
        return {"ok": True}

    app.dependency_overrides[get_current_user] = lambda: USER
    app.dependency_overrides[get_db] = lambda: _sub("starter")
    response = TestClient(app).get("/gated")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "plan_upgrade_required"
