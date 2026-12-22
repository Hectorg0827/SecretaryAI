"""Lola's read-only brand, portfolio and purchasing tools."""
import json

import pytest

import brand_portfolio_testkit as kit
from app.ai import brand_portfolio_tools as tools
from app.ai.veteran_intelligence import VeteranToolRuntime

OWNER = {"company_id": "tenant-a", "sub": "u-owner", "role": "owner"}


def _payload(text: str) -> dict:
    prefix, _, body = text.partition(" ")
    assert prefix.startswith("[") and prefix.endswith("]")
    return json.loads(body)


def runtime(user=OWNER, adapter=None, db=None):
    return VeteranToolRuntime(user=user, adapter=adapter or kit.adapter(), db=db if db is not None else kit.ledger_db())


def test_only_owner_and_manager_get_tools():
    assert tools.authorized("sales_rep", object(), object()) == []
    assert tools.authorized("finance_controller", object(), object()) == []
    assert tools.authorized("manager", None, object()) == []
    assert "inspect_supplier_scorecards" not in tools.authorized("owner", object(), None)
    assert len(tools.authorized("manager", object(), object())) == 7
    for name in tools.authorized("owner", object(), object()):
        assert tools.TOOL_SCHEMAS[name]["name"] == name


@pytest.mark.asyncio
async def test_sales_rep_is_denied():
    rt = runtime(user={"company_id": "tenant-a", "sub": "r", "role": "sales_rep"})
    for name in tools.TOOL_SCHEMAS:
        assert "[ACCESS DENIED]" in await rt.execute(name, {})


@pytest.mark.asyncio
async def test_lifecycle_and_strategy_tool():
    rt = runtime()
    lifecycle = _payload(await rt.execute("inspect_brand_lifecycle_and_strategy", {"view": "lifecycle"}))
    stages = {b["brand"]: b["stage"] for b in lifecycle["brands"]}
    assert stages["Coast"] == "launch"
    assert lifecycle["basis"]["source_system"] == "quickbooks"
    strategy = _payload(await rt.execute("inspect_brand_lifecycle_and_strategy", {"view": "strategy", "weeks": 8}))
    assert {b["name"]: b["action"] for b in strategy["brands"]}["Coast"] == "grow"


@pytest.mark.asyncio
async def test_review_cannibalization_health_scorecards_promotions():
    rt = runtime()
    review = _payload(await rt.execute("inspect_supplier_brand_review", {"supplier": "Bodega Sur"}))
    assert "quarter" in review and "basis" in review
    pairs = _payload(await rt.execute("inspect_brand_cannibalization", {"weeks": 13}))["pairs"]
    assert pairs[0]["gaining_brand"] == "Coast"
    health = _payload(await rt.execute("inspect_portfolio_health", {}))
    assert health["counts"]["dead"] == 1
    cards = _payload(await rt.execute("inspect_supplier_scorecards", {"supplier": "bodega"}))
    assert [c["supplier"] for c in cards["suppliers"]] == ["Bodega Sur"]
    promos = _payload(await rt.execute("inspect_promotion_results", {}))
    assert promos["promotions"] == []


@pytest.mark.asyncio
async def test_evaluate_new_brand_never_saves_and_needs_inputs():
    db = kit.ledger_db()
    rt = runtime(db=db)
    missing = await rt.execute("evaluate_new_brand", {"candidate_name": "X"})
    assert missing.startswith("[NEEDS INPUT]")
    result = _payload(await rt.execute("evaluate_new_brand", {
        "candidate_name": "Coast Reserve", "group": "Coast", "landed_cost_per_case": 12,
        "planned_price_per_case": 25, "label_approved": True, "state_registrations_ready": True}))
    assert result["decision"] in {"accept", "develop"}
    assert result["saved"] is False
    assert db.tables["brand_evaluations"] == []


@pytest.mark.asyncio
async def test_source_failure_is_reported_not_invented():
    rt = runtime(adapter=kit.adapter(get_orders_last_n_days=RuntimeError("down")))
    text = await rt.execute("inspect_portfolio_health", {})
    assert text.startswith("[SOURCE UNAVAILABLE]")


@pytest.mark.asyncio
async def test_tools_only_read_callers_tenant():
    db = kit.ledger_db()
    rt = runtime(user={"company_id": "tenant-b", "sub": "b", "role": "owner"}, db=db)
    cards = _payload(await rt.execute("inspect_supplier_scorecards", {}))
    assert all(c["supplier"] != "Bodega Sur" or c["purchase_orders"] == 0 for c in cards["suppliers"])
    lifecycle = _payload(await rt.execute("inspect_brand_lifecycle_and_strategy", {"view": "lifecycle"}))
    assert "LEAK" in {b["brand"] for b in lifecycle["brands"]}  # tenant-b's own override applies
    assert "Porto House" not in {b["brand"] for b in lifecycle["brands"]}
