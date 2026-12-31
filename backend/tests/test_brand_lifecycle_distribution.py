"""Brand lifecycle stages, supplier-view distribution and cannibalization."""
from decimal import Decimal as D

import pytest

from app.intelligence.brands.distribution import (
    CannibalizationPolicy, SaleFact, brand_supplier_view, cannibalization_pairs,
)
from app.intelligence.brands.lifecycle import STAGE_ACTIONS, classify_lifecycle


def series(*values):
    return [D(str(v)) for v in values]


def test_launch_after_empty_months():
    result = classify_lifecycle(series(0, 0, 0, 0, 0, 0, 0, 0, 5, 10, 12, 15))
    assert result.stage == "launch"
    assert result.first_sale_month_index == 8
    assert result.actions == STAGE_ACTIONS["launch"]


def test_first_sale_at_window_start_is_not_launch():
    result = classify_lifecycle(series(10, 10, 10, 10, 10, 10))
    assert result.stage == "mature"
    assert result.change_3m_pct == D("0")


def test_growth_and_decline_and_inactive():
    assert classify_lifecycle(series(10, 10, 10, 10, 10, 10, 10, 10, 10, 15, 15, 15)).stage == "growth"
    decline = classify_lifecycle(series(20, 20, 20, 20, 20, 20, 20, 20, 20, 10, 10, 10))
    assert decline.stage == "decline"
    assert decline.change_3m_pct == D("-50")
    assert classify_lifecycle(series(5, 5, 5, 0, 0, 0)).stage == "decline"
    assert classify_lifecycle(series(0, 0, 0, 0, 0, 0)).stage == "inactive"
    assert classify_lifecycle(series(1, 2, 3)).stage == "insufficient_history"


def test_mixed_signals_use_six_month_trend():
    # 3-month flat, 6-month strongly up -> growth
    result = classify_lifecycle(series(5, 5, 5, 5, 5, 5, 10, 10, 10, 10, 10, 10))
    assert result.stage == "growth"
    assert result.change_6m_pct == D("100")


def test_lifecycle_rejects_float():
    with pytest.raises(ValueError):
        classify_lifecycle([1.0] * 6)  # type: ignore[list-item]


def fact(acct, brand, cases, state="CA", item=None, sales=None):
    return SaleFact(acct, brand, item or f"{brand}-1", D(str(cases)),
                    D(str(sales if sales is not None else cases * 10)), state)


def test_supplier_view_gained_lost_and_coverage():
    previous = [fact("A1", "Valley", 10), fact("A2", "Valley", 5, "NV")]
    current = [fact("A1", "Valley", 12), fact("A3", "Valley", 4), fact("A4", "Coast", 3, "NV"),
               fact("A3", "Valley", -1)]
    view = brand_supplier_view("Valley", current, previous)
    assert view["depletions_cases"] == D("15")
    assert view["previous_depletions_cases"] == D("15")
    assert view["accounts_gained"] == ["A3"]
    assert view["accounts_lost"] == ["A2"]
    assert view["distribution_points"] == 2
    by_state = {row["state"]: row for row in view["territories"]}
    assert by_state["CA"]["coverage_pct"] == D("100")
    assert by_state["NV"]["buying_accounts"] == 0
    assert by_state["NV"]["coverage_pct"] == D("0")


def test_cannibalization_flags_excess_decline_against_control():
    previous, current = [], []
    for acct in ("A1", "A2", "A3"):  # New brand taken up, Old falls sharply
        previous.append(fact(acct, "Old", 10))
        current.append(fact(acct, "Old", 2))
        current.append(fact(acct, "New", 8))
    for acct in ("A4", "A5"):  # control: Old steady
        previous.append(fact(acct, "Old", 10))
        current.append(fact(acct, "Old", 10))
    pairs = cannibalization_pairs(current, previous)
    top = pairs[0]
    assert (top["gaining_brand"], top["losing_brand"]) == ("New", "Old")
    assert top["substituted_cases"] == D("24")
    assert top["losing_change_in_shared_accounts_pct"] == D("-80")
    assert top["losing_change_in_other_accounts_pct"] == D("0")
    assert top["likely_cannibalization"] is True


def test_cannibalization_not_flagged_when_whole_brand_falls():
    previous, current = [], []
    for acct in ("A1", "A2", "A3"):
        previous.append(fact(acct, "Old", 10))
        current.append(fact(acct, "Old", 5))
        current.append(fact(acct, "New", 5))
    for acct in ("A4", "A5"):
        previous.append(fact(acct, "Old", 10))
        current.append(fact(acct, "Old", 5))
    pairs = cannibalization_pairs(current, previous)
    assert pairs and pairs[0]["likely_cannibalization"] is False


def test_cannibalization_needs_min_shared_accounts():
    previous = [fact("A1", "Old", 10)]
    current = [fact("A1", "Old", 2), fact("A1", "New", 8)]
    assert cannibalization_pairs(current, previous) == []
    assert cannibalization_pairs(current, previous, CannibalizationPolicy(min_shared_accounts=1))
