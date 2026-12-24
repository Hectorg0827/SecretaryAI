"""The figures people act on: sales, dormant customers, stock warnings, briefing."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.dashboard import get_sales_data
from app.intelligence.account_health import score_account
from app.intelligence.finance.cash_forecast import build_cash_forecast
from app.intelligence.net_sales import read_sales_documents, sales_documents
from app.scheduler.overnight_scan import run_overnight_scan, store_inventory
from tasks import morning_briefing

TODAY = date.today()


def doc(amount, days_ago=1, **extra):
    return {"id": str(len(str(amount)) * 1000 + days_ago), "date": TODAY - timedelta(days=days_ago), "customer_name": "Bodega",
            "customer_id": "c", "total": amount, "status": "paid", **extra}


def test_sales_are_before_tax_after_returns_in_one_currency():
    found = sales_documents(
        [doc("108.88", tax="8.88"), doc("100", 2, currency="EUR", exchange_rate="1.10"), doc("999", 3, status="void")],
        receipts=[doc("50", 4)], credits=[doc("20", 5)])
    assert sum(d.amount for d in found) == D("240.00")   # 100 + 110 + 50 - 20
    assert sum(d.is_order for d in found) == 3


def test_a_document_read_twice_is_refused():
    with pytest.raises(ValueError, match="duplicate"):
        sales_documents([doc("10"), doc("10")])


class Reader:
    def __init__(self, invoices):
        self.invoices = invoices

    async def get_sales_documents_between(self, start, end):
        return self.invoices, [], []


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [7, 30, 90])
async def test_flat_sales_show_no_growth(days):
    rows = [{**doc("100", i), "id": str(i)} for i in range(200)]
    result = await get_sales_data(days=days, user={"role": "owner"}, adapter=Reader(rows))
    assert result["vs_prior_period_pct"] == 0.0
    assert result["total_revenue"] == 100 * days == sum(x["revenue"] for x in result["chart_data"])
    assert len(await read_sales_documents(Reader(rows), TODAY - timedelta(days=days - 1), TODAY)) == days


@pytest.mark.parametrize("days,status", [(5, "healthy"), (100, "slowing"), (181, "dormant"), (300, "dormant")])
def test_a_long_silence_means_dormant(days, status):
    last = TODAY - timedelta(days=days)
    result = score_account("1", "A", last, None, [{"date": last, "total": D("5")}], D("0"), TODAY)
    assert result.status == status


def test_briefing_is_told_the_real_counts():
    text = morning_briefing._payload_to_text({
        "accounts": {"healthy": 210, "slowing": 45, "at_risk": 0, "dormant": 0, "unknown": 0, "total": 255},
        "sales_30d": 1234.5, "receivables_overdue": {"amount": "900.00", "count": 3},
        "inventory_alerts": [{"product_name": "Rioja", "stock_status": "low", "weeks_remaining": 2.5}],
    }, "Lion")
    for fact in ("255 in total", "Healthy: 210", "Slowing: 45", "$1,234.50", "3, worth $900.00", "Rioja: low, about 2.5 weeks left"):
        assert fact in text
    assert "do not state one" in morning_briefing._payload_to_text({"accounts": {}}, "Lion")


def test_a_failed_briefing_is_tried_again(monkeypatch):
    cache = MagicMock()
    company = {"id": "co-1", "name": "Lion", "timezone": "America/New_York"}
    monkeypatch.setattr(morning_briefing, "_redis", lambda: cache)
    monkeypatch.setattr(morning_briefing, "briefing_due_date", lambda *_: date(2026, 12, 24))
    monkeypatch.setattr(morning_briefing, "get_supabase", MagicMock())
    monkeypatch.setattr(morning_briefing, "get_active_companies", lambda _db: [company])
    monkeypatch.setattr(morning_briefing, "automation_paused_for", lambda *_: False)
    monkeypatch.setattr(morning_briefing, "build_adapter", MagicMock(side_effect=RuntimeError("QuickBooks down")))
    morning_briefing.send_morning_briefing_all.run.__wrapped__(None, "co-1") if hasattr(
        morning_briefing.send_morning_briefing_all.run, "__wrapped__") else morning_briefing.send_morning_briefing_all.run("co-1")
    cache.delete.assert_called_once_with("morning_briefing_queued:co-1:2026-12-24")


@pytest.mark.asyncio
async def test_overnight_scan_measures_the_weekly_rate_and_flags_low_stock():
    def sale(iid, days_ago, quantity, status="paid"):
        return SimpleNamespace(customer_id="c", date=TODAY - timedelta(days=days_ago), total=D("1"), status=status,
                               line_items=[{"item_id": "low", "quantity": quantity}])

    def item(qb_id, on_hand):
        return SimpleNamespace(id=qb_id, qb_id=qb_id, name=qb_id, sku=None, quantity_on_hand=D(on_hand))

    adapter = SimpleNamespace(
        get_all_customers=AsyncMock(return_value=[]),
        get_orders_last_n_days=AsyncMock(return_value=[
            sale("1", 5, D("65")), sale("2", 88, D("65")), sale("3", 6, D("999"), "void"), sale("4", 7, None)]),
        get_inventory_qb=AsyncMock(return_value=[item("low", "15"), item("wrong", "-4"), item("unsold", "8")]))
    result = await run_overnight_scan("co-1", adapter)
    rows = {r["qb_item_id"]: r for r in result["inventory_rows"]}
    assert rows["low"]["weekly_sell_rate"] == "10.00" and rows["low"]["stock_status"] == "critical"
    assert rows["wrong"]["stock_status"] == "unknown" and rows["unsold"]["stock_status"] == "healthy"
    assert [a["item_id"] for a in result["inventory_alerts"]] == ["low"]

    db = MagicMock()
    store_inventory(db, "co-1", result["inventory_rows"])
    saved = db.table.return_value.upsert.call_args
    assert len(saved.args[0]) == 3 and saved.kwargs == {"on_conflict": "company_id,qb_item_id"}
    assert {r["company_id"] for r in saved.args[0]} == {"co-1"}


def test_late_money_is_spread_out_not_all_counted_this_week():
    result = build_cash_forecast(
        as_of=TODAY, currency="USD", source_system="q", source_observed_at=datetime.now(timezone.utc).isoformat(),
        bank_accounts=[{"id": "1", "name": "Bank", "balance": "0"}],
        open_invoices=[{"id": "1", "customer_id": "c", "balance": "100.00", "status": "open", "due_date": TODAY - timedelta(days=10)},
                       {"id": "2", "customer_id": "c", "balance": "80.00", "status": "open", "due_date": TODAY - timedelta(days=60)}],
        payment_history=[], open_bills=[], open_purchase_orders=[], low_cash_threshold=None)
    assert [w["collections"] for w in result["weeks"][:9]] == ["35.00"] * 4 + ["10.00"] * 4 + ["0.00"]
    assert result["late_receivables_spread"] == "180.00"
