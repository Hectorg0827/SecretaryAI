"""Reaching the reorder point set in QuickBooks is an alert, with or without a sales rate."""
import pytest

from app.ai.data_summarizer import summarize_inventory
from app.ai.system_prompts import build_secretary_prompt
from app.api.inventory import _build_alert_dict, _inventory_status
from app.intelligence.inventory_monitor import at_or_below_reorder_point
from app.scheduler.dashboard_snapshot import compute_dashboard_payload
from test_gate_a_snapshot_source_fail_closed import CompleteReader


def _item(qty, point, **extra):
    return {"qb_id": "95", "product_name": "Mojito", "total_qty": qty, "reorder_point": point,
            "weekly_sell_rate_observed": False, "weekly_sell_rate_source_status": "missing", **extra}


@pytest.mark.parametrize("qty,point,expected", [
    (28, 78, True), (78, 78, True), (79, 78, False), (5, None, False), (5, 0, False),
    ("nan", 5, False), (0.5, "0.5", True),
])
def test_reorder_point_comparison(qty, point, expected):
    assert at_or_below_reorder_point(qty, point) is expected


def test_status_without_a_sales_rate():
    low = _inventory_status(_item(28, 78))
    assert (low.status, low.weeks_remaining) == ("low", None)
    assert _build_alert_dict(_item(28, 78), low)["reorder_point"] == 78
    # Above the point, or with no point set, coverage is still unknown, not fine.
    assert _inventory_status(_item(565, 470)).status == "unassessed"
    assert _inventory_status(_item(5, None)).status == "unassessed"


def test_a_measured_shortage_stays_more_urgent_and_a_wrong_count_is_not_an_alert():
    rate = {"weekly_sell_rate_observed": True, "weekly_sell_rate": 20}
    assert _inventory_status(_item(20, 78, **rate)).status == "critical"
    assert _inventory_status(_item(-3, 78)).status == "unassessed"
    slow = {"weekly_sell_rate_observed": True, "weekly_sell_rate": 1}
    assert _inventory_status(_item(28, 78, **slow)).status == "low"


@pytest.mark.asyncio
async def test_dashboard_counts_reached_reorder_points():
    reader = CompleteReader()
    reader.inventory = [
        _item(28, 78), _item(565, 470),
        _item(28, 78, weekly_sell_rate_observed=True, weekly_sell_rate=1),
    ]
    payload = await compute_dashboard_payload(reader)
    assert [(a["stock_status"], a["needs_po"], a["reorder_point"]) for a in payload["inventory_alerts"]] == [
        ("low", False, 78), ("low", False, 78)]
    assert payload["inventory_unassessed"] == 1


def test_lola_is_told_which_reorder_points_are_set_and_reached():
    text = summarize_inventory([
        {**_item(28, 78.0), "stock_status": "low"},
        {**_item(565, 470.0), "product_name": "Water", "stock_status": "unassessed"},
        {**_item(9, None), "product_name": "Amaretto", "stock_status": "unassessed"},
    ])
    assert "set on 2 of these 3 product(s); 1 at or below" in text
    assert "reorder point 78 (REACHED)" in text
    assert "reorder point 470 (not reached)" in text
    assert "Amaretto: 9" in text and "no reorder point set in QuickBooks" in text


def test_lola_is_told_to_look_up_and_answer_briefly():
    from app.industry_modules.wholesale_distribution import WholesaleDistributionModule
    prompt = build_secretary_prompt({"company_name": "Test"}, WholesaleDistributionModule())
    assert "Reading never needs permission" in prompt
    assert "Never pad a list or table with empty rows" in prompt


def test_short_is_the_default_and_the_wide_view_is_for_broad_questions():
    from app.industry_modules.wholesale_distribution import WholesaleDistributionModule
    prompt = build_secretary_prompt({"company_name": "Test"}, WholesaleDistributionModule())
    assert "For a simple lookup it does not apply" in prompt
    assert "no closing question or offer" in prompt
    assert "Keep it under 200 words" in prompt
    # The old instruction that made every answer cover every department.
    assert "never in a single silo" not in prompt
    # Being brief never hides a source problem or invents a figure.
    assert "a source was unavailable or records are missing" in prompt
    assert "Never write a placeholder" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", ["inventory_check", "general_question"])
async def test_reorder_points_reach_lola_on_the_first_read(intent):
    from app.api.chat import _fetch_data_for_intent

    reader = CompleteReader()
    reader.inventory = [_item(28, 78), _item(9, None)]
    rows = (await _fetch_data_for_intent(intent, "What is low?", reader))["inventory"]
    assert [(r["stock_status"], r["reorder_point"]) for r in rows] == [("low", 78), ("unassessed", None)]
    assert "set on 1 of these 2" in summarize_inventory(rows)


def test_a_missing_field_is_never_reported_as_no_reorder_point():
    text = summarize_inventory([{"product_name": "X", "total_qty": 5, "stock_status": "low"}])
    assert "reorder point" not in text
