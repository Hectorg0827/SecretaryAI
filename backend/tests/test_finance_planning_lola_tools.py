"""Lola finance planning tools: role gating, currency gate and grounded text output."""
import asyncio

import pytest

from app.ai.finance_tools import authorized_finance_tools, execute_finance_tool
from app.ai.veteran_intelligence import VeteranToolRuntime
from test_finance_planning_api import FakeAdapter, FakeDB


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("role,expected", [
    ("owner", {"inspect_accounts_payable", "inspect_cash_forecast", "inspect_margins", "inspect_brand_pnl"}),
    ("finance_controller", {"inspect_accounts_payable", "inspect_cash_forecast", "inspect_margins", "inspect_brand_pnl"}),
    ("ap_specialist", {"inspect_accounts_payable"}),
    ("pricing_billbacks", {"inspect_margins"}),
    ("ar_specialist", set()),
    ("sales_rep", set()),
    ("back_office", set()),
])
def test_finance_tool_role_gating(role, expected):
    assert set(authorized_finance_tools(role, has_adapter=True)) == expected
    assert authorized_finance_tools(role, has_adapter=False) == []


def test_runtime_denies_finance_tool_to_sales_rep():
    rt = VeteranToolRuntime(user={"company_id": "tenant-a", "role": "sales_rep"}, adapter=FakeAdapter(), db=FakeDB())
    assert "[ACCESS DENIED]" in run(rt.execute("inspect_cash_forecast", {}))


def test_tool_requires_confirmed_currency():
    out = run(execute_finance_tool("inspect_accounts_payable", {}, user={"company_id": "tenant-a"},
                                   adapter=FakeAdapter(), db=FakeDB()))
    assert out.startswith("[CURRENCY NOT CONFIRMED]")


@pytest.mark.parametrize("tool,needle", [
    ("inspect_accounts_payable", "Open 400.00"),
    ("inspect_cash_forecast", "Opening cash 500.00"),
    ("inspect_margins", "gross margin 100.00"),
    ("inspect_brand_pnl", "brand profit 100.00"),
])
def test_tools_return_grounded_text(tool, needle):
    rt = VeteranToolRuntime(user={"company_id": "tenant-a", "role": "owner"}, adapter=FakeAdapter(), db=FakeDB())
    out = run(rt.execute(tool, {"confirmed_currency": "USD", "days": 30}))
    assert needle in out
    assert "quickbooks_online" in out


def test_cash_alert_feeds_owner_briefing_red_section():
    from test_gate_a_briefing_api import NOW, snapshot
    from app.api import briefing
    from app.domain.briefing_wire import BriefingTodayResponseV1

    alert = {"severity": "high", "week": 2, "week_start": "2026-10-28", "projected_closing": "-1700.00",
             "threshold": "1000.00", "currency": "USD", "source_system": "quickbooks_online",
             "as_of": "2026-10-26", "generated_at": NOW.isoformat()}
    result = briefing.build_owner_briefing(company_id="company-a", role="owner", snapshot=snapshot(),
                                           now=NOW, cash_alert=alert)
    titles = [e["title"] for e in result["sections"]["red_alerts"]]
    assert any("Cash forecast: projected USD -1700.00 in week 2" in t for t in titles)
    BriefingTodayResponseV1.model_validate(result)
    # A malformed optional alert never breaks the briefing.
    broken = briefing.build_owner_briefing(company_id="company-a", role="owner", snapshot=snapshot(),
                                           now=NOW, cash_alert={"generated_at": "bad"})
    assert len(broken["sections"]["red_alerts"]) == 1
