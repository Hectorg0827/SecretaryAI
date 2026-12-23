"""Feature builder: safe DSL, read-only previews, trust ladder, API."""
from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.feature_builder.dsl import (
    ReadOnlyDB, ReadOnlyViolation, RecipeError, execute_recipe, recipe_sha256, validate_recipe,
)
from app.feature_builder.service import FeatureBuilder, TrustNotEarned
from app.feature_builder.spec import write_spec

A = "a0a0a0a0-0000-4000-8000-0000000000a0"
B = "b0b0b0b0-0000-4000-8000-0000000000b0"


class Q:
    def __init__(self, db, table):
        self.db, self.table_name = db, table
        self.filters, self.op, self.payload = [], "select", None
        self._limit, self._order = None, None

    def select(self, *_a):
        self.op = "select"
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, row):
        self.op, self.payload = "update", row
        self.db.calls.append(("update", self.table_name))
        return self

    def eq(self, f, v):
        self.filters.append(lambda r: r.get(f) == v)
        return self

    def neq(self, f, v):
        self.filters.append(lambda r: r.get(f) != v)
        return self

    def gt(self, f, v):
        self.filters.append(lambda r: r.get(f) is not None and r.get(f) > v)
        return self

    def in_(self, f, vs):
        self.filters.append(lambda r: r.get(f) in vs)
        return self

    def order(self, f, desc=False):
        self._order = (f, desc)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def execute(self):
        rows = self.db.store.setdefault(self.table_name, [])
        match = [r for r in rows if all(fn(r) for fn in self.filters)]
        if self.op == "insert":
            row = {"id": str(uuid.uuid4()), "created_at": "2026-12-22T00:00:00Z", **self.payload}
            rows.append(row)
            return MagicMock(data=[dict(row)])
        if self.op == "update":
            for r in match:
                r.update(self.payload)
            return MagicMock(data=[dict(r) for r in match])
        if self._order:
            f, desc = self._order
            match.sort(key=lambda r: (r.get(f) is None, r.get(f)), reverse=desc)
        if self._limit:
            match = match[: self._limit]
        return MagicMock(data=[dict(r) for r in match])


class DB:
    def __init__(self):
        self.store, self.calls = {}, []

    def table(self, name):
        return Q(self, name)


def seeded():
    db = DB()
    db.store["inventory"] = [
        {"company_id": A, "product_name": "Rioja 2019", "sku": "R19", "total_qty": 4,
         "weeks_remaining": 0.5, "stock_status": "critical", "secret_cost": 99},
        {"company_id": A, "product_name": "Cava", "sku": "CV", "total_qty": 400,
         "weeks_remaining": 20, "stock_status": "healthy"},
        {"company_id": B, "product_name": "Other tenant wine", "sku": "X", "total_qty": 1,
         "weeks_remaining": 0.1, "stock_status": "out_of_stock"},
    ]
    return db


# ── DSL ────────────────────────────────────────────────────────────────────

def test_spec_writer_maps_plain_words_to_safe_recipe():
    out = write_spec("Every morning tell me which wines are running low")
    assert out["spec"]["status"] == "proposed" and out["spec"]["schedule"] == "daily"
    assert out["recipe"]["output"]["type"] == "notify_owner"
    assert validate_recipe(out["recipe"]) == out["recipe"]


def test_unmappable_request_gets_no_recipe():
    out = write_spec("Build me a new payroll integration with ADP")
    assert out["recipe"] is None and out["spec"]["status"] == "needs_human_design"


@pytest.mark.parametrize("bad", [
    {"read": "users"},                                      # table not allowed
    {"read": "inventory", "fields": ["secret_cost"]},       # column not allowed
    {"read": "accounts", "where": [{"field": "email", "op": "eq", "value": "x"}]},
    {"read": "inventory", "where": [{"field": "sku", "op": "like", "value": "%"}]},
    {"read": "inventory", "limit": 100000},
    {"read": "inventory", "sql": "DELETE FROM inventory"},  # unknown key
    {"write": "inventory"},
])
def test_dsl_rejects_anything_outside_the_safe_subset(bad):
    recipe = {"version": 1, "name": "x", "steps": [dict(id="s", **bad)],
              "output": {"type": "summary", "from": "s"}}
    with pytest.raises(RecipeError):
        validate_recipe(recipe)


def test_dsl_rejects_external_send_outputs():
    base = {"version": 1, "name": "x", "steps": [{"id": "s", "read": "inventory"}]}
    for out in ({"type": "send_email", "from": "s"}, {"type": "deploy", "from": "s"},
                {"type": "draft_email", "from": "s"}):
        with pytest.raises(RecipeError):
            validate_recipe({**base, "output": out})


def test_read_only_wrapper_blocks_writes():
    ro = ReadOnlyDB(DB())
    for call in (lambda: ro.table("inventory").insert({}),
                 lambda: ro.table("inventory").update({}),
                 lambda: ro.table("inventory").delete(),
                 lambda: ro.table("inventory").upsert({}),
                 lambda: ro.rpc("anything"),
                 lambda: ro.table("action_log")):
        with pytest.raises(ReadOnlyViolation):
            call()


def test_execute_is_tenant_scoped_and_column_limited():
    recipe = write_spec("show me low stock")["recipe"]
    result = execute_recipe(recipe, db=seeded(), company_id=A)
    rows = result["steps"]["items"]
    assert [r["product_name"] for r in rows] == ["Rioja 2019"]
    assert "secret_cost" not in rows[0] and "company_id" not in rows[0]


def test_hash_changes_with_content():
    r1 = write_spec("show me low stock")["recipe"]
    r2 = dict(r1, name="Changed")
    assert recipe_sha256(r1) != recipe_sha256(validate_recipe(r2))


# ── Trust ladder ─────────────────────────────────────────────────────────────

def test_preview_never_writes_business_tables():
    db = seeded()
    fb = FeatureBuilder(db, A)
    rec = fb.request_feature("show me low stock", "owner-1")
    out = fb.preview(rec["id"], "owner-1")
    assert out["preview"]["status"] == "succeeded"
    assert out["progress"]["successful_previews"] == 1
    assert not any(t in ("inventory", "accounts") for op, t in db.calls)
    assert len(db.store["inventory"]) == 3


def test_approval_requires_n_previews_and_owner():
    db = seeded()
    fb = FeatureBuilder(db, A)
    rec = fb.request_feature("show me low stock", "owner-1")
    with pytest.raises(TrustNotEarned):
        fb.approve(rec["id"], "owner-1", "owner", None)
    for _ in range(3):
        fb.preview(rec["id"], "owner-1")
    with pytest.raises(TrustNotEarned):
        fb.approve(rec["id"], "mgr-1", "manager", None)
    approved = fb.approve(rec["id"], "owner-1", "owner", "Looks right")
    assert approved["trust_level"] == "notify" and approved["approved_by"] == "owner-1"
    actions = [r["action_type"] for r in db.store["action_log"]]
    assert "feature_recipe_approved" in actions


def test_editing_resets_trust_and_old_previews_do_not_count():
    db = seeded()
    fb = FeatureBuilder(db, A)
    rec = fb.request_feature("show me low stock", "owner-1")
    for _ in range(3):
        fb.preview(rec["id"], "owner-1")
    fb.approve(rec["id"], "owner-1", "owner", None)
    edited = dict(rec["recipe"], name="Low stock v2")
    row = fb.update_recipe(rec["id"], edited, "owner-1")
    assert row["trust_level"] == "preview_only" and row["approved_by"] is None
    assert fb.trust_progress(row)["successful_previews"] == 0


@pytest.mark.asyncio
async def test_run_requires_trust_and_kill_switch():
    db = seeded()
    fb = FeatureBuilder(db, A)
    rec = fb.request_feature("show me low stock", "owner-1")
    with pytest.raises(TrustNotEarned):
        await fb.run(rec["id"], "owner-1")
    for _ in range(3):
        fb.preview(rec["id"], "owner-1")
    fb.approve(rec["id"], "owner-1", "owner", None)
    result = await fb.run(rec["id"], "owner-1")
    assert result["output"]["summary"] == "Low stock products: 1 item(s)"


@pytest.mark.asyncio
@pytest.mark.real_kill_switch
async def test_trusted_recipe_still_stops_when_paused(monkeypatch):
    from app.safety import kill_switch as ks
    from app.safety.kill_switch import AutomationPausedError, AutomationState

    db = seeded()
    fb = FeatureBuilder(db, A)
    rec = fb.request_feature("show me low stock", "owner-1")
    monkeypatch.setattr(ks.KillSwitch, "state", lambda self, c: AutomationState(True, "company"))
    with pytest.raises(AutomationPausedError):
        await fb.run(rec["id"], "owner-1")


def test_other_tenant_cannot_see_recipe():
    db = seeded()
    rec = FeatureBuilder(db, A).request_feature("show me low stock", "owner-1")
    from app.feature_builder.service import RecipeNotFound
    with pytest.raises(RecipeNotFound):
        FeatureBuilder(db, B).get(rec["id"])


# ── API ──────────────────────────────────────────────────────────────────────

def test_api_flow_and_roles():
    from app.api.deps import get_db
    from app.auth.jwt import create_access_token
    from app.main import app

    db = seeded()
    app.dependency_overrides[get_db] = lambda: db

    def call(method, path, role, json=None):
        token = create_access_token({"sub": f"user-{role}", "company_id": A, "role": role})
        return TestClient(app).request(method, f"/api/feature-builder{path}", json=json,
                                       headers={"Authorization": f"Bearer {token}"})

    try:
        assert call("POST", "/requests", "viewer", {"request": "show low stock"}).status_code == 403
        r = call("POST", "/requests", "manager", {"request": "show me low stock weekly"})
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        for _ in range(3):
            assert call("POST", f"/recipes/{rid}/preview", "manager").status_code == 200
        assert call("POST", f"/recipes/{rid}/approve", "manager", {}).status_code == 403
        assert call("POST", f"/recipes/{rid}/approve", "owner", {}).status_code == 200
        run = call("POST", f"/recipes/{rid}/run", "owner")
        assert run.status_code == 200 and run.json()["draft_id"] is None
        assert isinstance(run.json()["steps"]["items"], list)  # the screen shows this list
        bad = call("PUT", f"/recipes/{rid}", "owner",
                   {"recipe": {"version": 1, "name": "x", "steps": [{"id": "s", "read": "users"}],
                               "output": {"type": "summary", "from": "s"}}})
        assert bad.status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.parametrize("text,template,schedule", [
    ("Muéstreme los productos con inventario bajo", "low_stock", "manual"),
    ("clientes que dejaron de comprar", "dormant_accounts", "manual"),
    ("¿Quién me debe dinero? cada semana", "balances", "weekly"),
    ("facturas vencidas todos los días", "balances", "daily"),
])
def test_spanish_requests_are_understood(text, template, schedule):
    from app.feature_builder.spec import write_spec
    spec = write_spec(text)["spec"]
    assert (spec["template"], spec["schedule"]) == (template, schedule)
