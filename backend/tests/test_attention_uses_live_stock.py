"""Broad answers use live stock, and background checks respect QuickBooks reorder points."""
from decimal import Decimal

import pytest

from app.api.chat import _part_of_day
from app.connectors.base import InventoryItem
from app.leadership import health as h
from app.leadership.chat_tools import execute
from app.scheduler.inventory_alert_check import check_and_alert_inventory
from app.scheduler.overnight_scan import run_overnight_scan
from test_leadership_health_bottlenecks import CO, NOW, Adapter, seeded, snapshot_row


def _row(name, qty, point, **extra):
    return {"qb_id": name, "product_name": name, "total_qty": qty, "reorder_point": point,
            "weekly_sell_rate_observed": True, "weekly_sell_rate": 0, **extra}


STOCK = [_row("Mango", 1, 69), _row("Pilsner", 160, 348), _row("Water", 565, 470), _row("Amaretto", 9, None),
         _row("Gone", 0, 5), _row("Miscounted", -3, 5)]


class Live(Adapter):
    def __init__(self, rows=None, fail=False):
        self.rows, self.fail = STOCK if rows is None else rows, fail

    async def get_inventory_merged(self):
        if self.fail:
            raise ConnectionError("down")
        return self.rows


def _db():
    db = seeded()
    db.tables["report_snapshots"] = [snapshot_row()]
    return db


async def test_stock_is_read_now_and_low_products_are_a_risk():
    out = await h.business_health(_db(), Live(), CO, now=NOW)
    stock = out["stock"]
    assert (stock["out_of_stock"], stock["critical"], stock["low"], stock["not_assessed"]) == (1, 0, 2, 1)
    assert stock["source"] == "QuickBooks, read now" and stock["as_of"] == NOW.isoformat()
    assert stock["shortest"] == ["Gone (0 left, reorder point 5)", "Mango (1 left, reorder point 69)",
                                 "Pilsner (160 left, reorder point 348)"]
    assert any("2 low" in r["risk"] and "Mango" in r["risk"] for r in out["open_risks"])


async def test_failed_live_read_falls_back_to_the_dated_snapshot():
    out = await h.business_health(_db(), Live(fail=True), CO, now=NOW)
    assert out["stock"]["source"] == "QuickBooks via daily dashboard snapshot"
    assert out["stock"]["low"] == 1


async def test_missing_sales_rates_fall_back_too():
    rows = [_row("Mango", 1, None, weekly_sell_rate_observed=False, weekly_sell_rate_source_status="unavailable")]
    out = await h.business_health(_db(), Live(rows), CO, now=NOW)
    assert out["stock"]["source"] == "QuickBooks via daily dashboard snapshot"
    assert any("1 out of stock" in r["risk"] for r in out["open_risks"])


async def test_nothing_low_is_not_a_risk():
    out = await h.business_health(_db(), Live([_row("Water", 565, 470)]), CO, now=NOW)
    assert not any("out of stock" in r["risk"] for r in out["open_risks"])


async def test_lola_is_not_told_to_ask_for_a_bank_feed():
    text = await execute("business_health_at_a_glance", {}, user={"company_id": CO, "sub": "u", "role": "owner"},
                                         db=_db(), adapter=Live())
    assert "never tell the user to connect one" in text and "Mango" in text



async def test_six_hour_check_uses_reorder_points():
    out = await check_and_alert_inventory(CO, Live(), None, "u")
    assert out["low"] == ["Mango", "Pilsner"] and out["critical"] == [] and out["alerts_fired"] == 0


async def test_overnight_scan_uses_reorder_points():
    def item(name, qty, point):
        return InventoryItem(id=name, qb_id=name, name=name, sku=None, quantity_on_hand=Decimal(qty),
                             unit_price=Decimal(1), purchase_cost=Decimal(1),
                             reorder_point=None if point is None else Decimal(point))

    class Night:
        async def get_all_customers(self):
            return []

        async def get_orders_last_n_days(self, days):
            return []

        async def get_inventory_qb(self):
            return [item("Mango", "1", "69"), item("Water", "565", "470"), item("Amaretto", "9", None)]

    out = await run_overnight_scan(CO, Night())
    assert [(a["product_name"], a["status"]) for a in out["inventory_alerts"]] == [("Mango", "low")]
    assert [r["stock_status"] for r in out["inventory_rows"]] == ["low", "healthy", "healthy"]


@pytest.mark.parametrize("hour,part", [(4, "night"), (5, "morning"), (12, "afternoon"), (17, "evening"), (23, "night")])
def test_part_of_day(hour, part):
    assert _part_of_day(hour) == part
