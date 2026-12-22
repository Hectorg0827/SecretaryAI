"""Industry packages: the 10-component contract, a second module, per-company choice.

Proves that ``food_import`` swaps in through the loader with zero changes to
core code, and that an owner can choose the package from Settings.
"""
from __future__ import annotations

import dataclasses
import inspect
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.industry_modules import base
from app.industry_modules.loader import (
    DEFAULT_MODULE, _REGISTRY, clear_cache, get_module, get_module_for_company,
    is_registered, list_available_modules,
)

APP = Path(__file__).resolve().parents[1] / "app"

TEN_COMPONENTS = (
    "get_profile", "get_entity_schema", "get_kpi_definitions", "get_scoring_config",
    "get_causal_trees", "get_workflow_definitions", "get_pricing_config",
    "get_compliance_calendar", "get_terminology", "get_benchmarks",
)
REQUIRED_TERMS = ("account", "supplier", "product", "order", "unit_of_measure")


def test_base_contract_is_exactly_the_ten_components():
    abstract = set(base.IndustryModule.__abstractmethods__)
    assert abstract == set(TEN_COMPONENTS)


@pytest.mark.parametrize("slug", sorted(_REGISTRY))
def test_every_registered_module_implements_all_ten_components(slug):
    clear_cache()
    module = get_module(slug)
    cls = type(module)
    for name in TEN_COMPONENTS:
        impl = getattr(cls, name)
        assert impl is not getattr(base.IndustryModule, name), f"{slug}.{name} not implemented"
        assert "..." not in inspect.getsource(impl).split(":", 1)[1][:20]

    profile = module.get_profile()
    assert isinstance(profile, base.IndustryProfile) and profile.slug == slug
    assert profile.typical_order_cycle_days > 0

    schema = module.get_entity_schema()
    assert {"account", "product", "order"} <= set(schema) and all(schema.values())

    kpis = module.get_kpi_definitions()
    assert kpis and all(isinstance(k, base.KPIDefinition) for k in kpis.values())
    assert "dormant_account_days" in kpis
    for kpi in kpis.values():
        assert kpi.alert_direction in ("above", "below")
        assert kpi.applicable_roles and kpi.calculation_frequency

    scoring = module.get_scoring_config()
    assert "account_health" in scoring
    for cfg in scoring.values():
        assert isinstance(cfg, base.ScoringConfig) and cfg.components and cfg.status_boundaries

    trees = module.get_causal_trees()
    assert trees
    for tree in trees.values():
        assert tree.root_node_id in tree.nodes
        for node in tree.nodes.values():
            for nxt in (node.true_branch, node.false_branch):
                assert nxt is None or nxt in tree.nodes, f"{slug}: dangling branch {nxt}"
            # Every path ends in a conclusion.
            assert node.true_branch or node.true_conclusion
            assert node.false_branch or node.false_conclusion

    workflows = module.get_workflow_definitions()
    assert workflows
    for wf in workflows.values():
        ids = {s.step_id for s in wf.steps}
        assert wf.steps
        for step in wf.steps:
            assert 1 <= step.autonomy_tier <= 4
            assert step.next_step_on_success in ids | {None}
            assert step.next_step_on_failure in ids | {None}

    pricing = module.get_pricing_config()
    assert isinstance(pricing, base.PricingConfig) and pricing.landed_cost_components

    compliance = module.get_compliance_calendar()
    assert compliance and all(c.issuing_body and c.license_type for c in compliance)
    # Renewals carry reminder horizons (per-product approvals such as COLA may not).
    assert any(c.alert_days_before for c in compliance)

    terms = module.get_terminology()
    for key in REQUIRED_TERMS:
        assert terms.get(key), f"{slug} missing term {key}"

    benchmarks = module.get_benchmarks()
    assert benchmarks and all(b.source for b in benchmarks)
    assert all(dataclasses.is_dataclass(b) for b in benchmarks)


def test_food_import_is_a_real_swap():
    clear_cache()
    food = get_module_for_company({"industry_module": "food_import"})
    wholesale = get_module_for_company({})
    assert type(food).__name__ == "FoodImportModule"
    assert type(wholesale).__name__ == "WholesaleDistributionModule"
    assert food.translate("account") == "buyer"
    assert wholesale.translate("account") == "account"
    assert food.get_profile().unit_of_measure == "cartons"
    assert "days_to_best_before" in food.get_kpi_definitions()


def test_core_ai_paths_use_the_company_module():
    """System prompt, intent classifier and summaries follow the swap."""
    from app.ai.data_summarizer import summarize_inventory
    from app.ai.system_prompts import build_intent_classifier_prompt, build_secretary_prompt

    food = get_module_for_company({"industry_module": "food_import"})
    prompt = build_secretary_prompt(
        {"company_name": "Synthetic Foods", "user_role": "owner",
         "timezone": "UTC", "preferred_language": "English"}, food)
    assert "Specialty Food Import" in prompt or "cartons" in prompt
    classifier = build_intent_classifier_prompt("how many cartons left?", food)
    assert "cartons" in classifier and "buyer" in classifier
    summary = summarize_inventory(
        [{"product_name": "Olive oil 1L", "total_qty": 12, "stock_status": "low",
          "weeks_remaining": 2}], food)
    assert "carton" in summary.lower()


def test_food_benchmarks_are_labelled_unsourced():
    food = get_module("food_import")
    assert all("not a published" in b.source for b in food.get_benchmarks())


def test_zero_core_changes_needed_for_the_second_module():
    """Only the industry_modules package may name food_import."""
    offenders = []
    for path in APP.rglob("*.py"):
        if "industry_modules" in path.parts:
            continue
        if re.search(r"\bfood_import\b|FoodImportModule", path.read_text(errors="ignore")):
            offenders.append(str(path.relative_to(APP)))
    assert offenders == []


def test_unknown_or_missing_company_module_falls_back_to_default():
    assert type(get_module_for_company({"industry_module": "no_such_pkg"})) is type(get_module(DEFAULT_MODULE))
    assert type(get_module_for_company({"industry_module": None})) is type(get_module(DEFAULT_MODULE))
    assert type(get_module_for_company(None)) is type(get_module(DEFAULT_MODULE))
    assert not is_registered("../evil") and not is_registered(None)


def test_list_available_modules_includes_both():
    slugs = {m["slug"] for m in list_available_modules()}
    assert {"wholesale_distribution", "food_import"} <= slugs


def test_migration_adds_slug_shaped_column_only():
    sql = (Path(__file__).resolve().parents[1] / "supabase" / "migrations"
           / "20261221150100_company_industry_module.sql").read_text()
    assert "add column if not exists industry_module text" in sql
    assert "food_import" not in sql  # new modules never need a schema change


# ── Settings API ─────────────────────────────────────────────────────────────

class _Q:
    def __init__(self, db, table):
        self.db, self.table, self.update_payload, self.filters = db, table, None, {}

    def select(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def update(self, payload):
        self.update_payload = payload
        return self

    def execute(self):
        if self.update_payload is not None:
            self.db.updates.append((self.filters, self.update_payload))
            return SimpleNamespace(data=[])
        return SimpleNamespace(data=self.db.rows)


class _DB:
    def __init__(self, rows):
        self.rows, self.updates = rows, []

    def table(self, name):
        assert name == "companies"
        return _Q(self, name)


def _client(db, role="owner"):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api.deps import get_db
    from app.auth.rbac import get_current_user
    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: {
        "sub": "u1", "company_id": "tenant-a", "role": role}
    return TestClient(app), saved


def _restore(saved):
    from app.main import app
    app.dependency_overrides.clear()
    app.dependency_overrides.update(saved)


def test_owner_can_switch_to_food_import_for_own_company_only():
    db = _DB([{"industry_module": None}])
    client, saved = _client(db)
    try:
        assert client.get("/api/settings/industry-module").json()["industry_module"] == DEFAULT_MODULE
        response = client.put("/api/settings/industry-module",
                              json={"industry_module": "food_import", "company_id": "tenant-b"})
    finally:
        _restore(saved)
    assert response.status_code == 200
    assert db.updates == [({"id": "tenant-a"}, {"industry_module": "food_import"})]


def test_unregistered_package_is_refused():
    db = _DB([])
    client, saved = _client(db)
    try:
        response = client.put("/api/settings/industry-module", json={"industry_module": "auto_parts"})
    finally:
        _restore(saved)
    assert response.status_code == 422 and db.updates == []


@pytest.mark.parametrize("role", ["manager", "viewer", "sales_rep"])
def test_non_owner_cannot_switch(role):
    db = _DB([])
    client, saved = _client(db, role=role)
    try:
        response = client.put("/api/settings/industry-module", json={"industry_module": "food_import"})
    finally:
        _restore(saved)
    assert response.status_code == 403 and db.updates == []


def test_stale_stored_value_reports_default():
    client, saved = _client(_DB([{"industry_module": "retired_pkg"}]))
    try:
        body = client.get("/api/settings/industry-module").json()
    finally:
        _restore(saved)
    assert body["industry_module"] == DEFAULT_MODULE and body["stored_value_valid"] is False


def test_broken_package_error_text_never_reaches_the_client(monkeypatch):
    from app.industry_modules import loader
    monkeypatch.setattr(loader, "list_available_modules", lambda: [
        {"slug": "food_import", "name": "Food import", "description": "d", "business_model": "b", "extra": "x"},
        {"slug": "broken_pkg", "error": "Traceback: secret path /srv/app"},
    ])
    client, saved = _client(_DB([{"industry_module": None}]))
    try:
        body = client.get("/api/settings/industry-module").json()
    finally:
        _restore(saved)
    assert body["available"] == [
        {"slug": "food_import", "name": "Food import", "description": "d", "business_model": "b"}]
    assert "Traceback" not in str(body)
