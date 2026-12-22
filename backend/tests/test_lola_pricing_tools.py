"""Lola's pricing & cost tools: RBAC, tenant scope, honest gaps."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.ai.pricing_tools import authorized_pricing_tools
from app.ai.veteran_intelligence import VeteranToolRuntime
from app.connectors.base import Invoice
from pricing_ws_fakedb import FakeAdapter, FakeDB
from test_api_pricing_health_cost_builder import cost_tables
from test_api_pricing_integrity import TODAY, tables as integrity_tables


def _runtime(role="owner", tables=None, adapter=None):
    db = FakeDB(tables if tables is not None else {**integrity_tables(), **cost_tables()})
    adapter = adapter or FakeAdapter(
        inventory=[{"qb_id": "1", "sku": "RUM", "product_name": "Rum"}],
        invoices=[Invoice(id="I1", qb_id="I1", customer_id="c1", customer_name="Bodega Uno",
                          date=TODAY - timedelta(days=2), due_date=None, total=Decimal("900"),
                          balance=Decimal("0"), status="Paid", sales_rep="Ana",
                          line_items=[{"item_id": "1", "quantity": Decimal("10"), "amount": Decimal("900")}])])
    return VeteranToolRuntime(user={"company_id": "tenant-a", "sub": "u1", "role": role}, adapter=adapter, db=db)


def test_role_gating():
    assert authorized_pricing_tools("sales_rep", has_adapter=True, has_db=True) == []
    assert authorized_pricing_tools("owner", has_adapter=False, has_db=True) == [
        "inspect_pricing_health", "inspect_cost_creep", "build_state_price_ladder"]
    rt = _runtime(role="pricing_billbacks")
    assert "inspect_pricing_integrity" in rt.authorized_tool_names()
    assert {s["name"] for s in rt.tool_schemas()} >= {"inspect_cost_creep", "build_state_price_ladder"}


@pytest.mark.asyncio
async def test_integrity_tool_reports_exact_giveaway():
    text = await _runtime().execute("inspect_pricing_integrity", {"days": 30})
    assert "$100.00" in text and "Ana $100.00" in text and "Bodega Uno" in text
    assert "nothing was changed" in text


@pytest.mark.asyncio
async def test_integrity_tool_refuses_to_estimate_without_settings():
    tables = {k: v for k, v in integrity_tables().items() if k != "pricing_integrity_settings"}
    text = await _runtime(tables=tables).execute("inspect_pricing_integrity", {})
    assert "not assessed" in text and "$" not in text


@pytest.mark.asyncio
async def test_cost_creep_and_ladder_tools():
    rt = _runtime()
    creep = await rt.execute("inspect_cost_creep", {})
    assert "Freight" in creep and "$800.00" in creep
    ladder = await rt.execute("build_state_price_ladder", {"sku": "RUM", "state": "fl"})
    assert "importer_price: $97.43/case" in ladder
    assert "retail_shelf_price_with_tax: RATE NEEDED (sales_tax_pct)" in ladder
    missing = await rt.execute("build_state_price_ladder", {"sku": "RUM", "state": "TX"})
    assert "RATE NEEDED (importer_margin_pct)" in missing   # tenant B's TX rates never used


@pytest.mark.asyncio
async def test_health_tool_without_report_and_source_outage():
    rt = _runtime()
    assert "No monthly pricing health report" in await rt.execute("inspect_pricing_health", {})
    broken = _runtime(tables={**cost_tables()})
    broken.db.fail_tables.add("pricing_cost_lines")
    assert "[SOURCE UNAVAILABLE]" in await broken.execute("inspect_cost_creep", {})
    rep = _runtime(role="sales_rep")
    assert "[ACCESS DENIED]" in await rep.execute("inspect_cost_creep", {})
