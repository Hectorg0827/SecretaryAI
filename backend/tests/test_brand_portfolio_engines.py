"""Portfolio health, promotion lift, supplier performance, evaluation and strategy engines."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from app.intelligence.brands.evaluation import Candidate, PortfolioContext, evaluate_candidate
from app.intelligence.brands.promotions import PeriodSales, PromotionTerms, promotion_results
from app.intelligence.brands.strategy import Segment, rank_segments
from app.intelligence.brands.supplier_performance import (
    POHistory, PriceObservation, ReceiptQuality, SupplierHistory, price_changes, supplier_performance,
)
from app.intelligence.portfolio.health import (
    SkuActivity, classify_skus, concentration, range_gaps,
)

TODAY = date(2026, 12, 1)


def sku(item, last_days, stock="10", cost="5", price="20", group="G"):
    return SkuActivity(item, item, group, TODAY - timedelta(days=last_days) if last_days is not None else None,
                       D(stock) if stock is not None else None, D(cost) if cost else None, D(price) if price else None)


def test_classify_skus_active_slow_dead():
    result = classify_skus([sku("A", 10), sku("B", 120), sku("C", None), sku("D", None, stock="0")],
                           today=TODAY, window_days=365)
    status = {row["item_id"]: row["status"] for row in result["skus"]}
    assert status == {"A": "active", "B": "slow", "C": "dead", "D": "dormant_no_stock"}
    assert result["dead_stock_value_at_cost"] == D("50")
    assert result["skus"][0]["item_id"] == "C"


def test_dead_not_claimed_when_window_too_short():
    result = classify_skus([sku("C", None)], today=TODAY, window_days=90)
    assert result["skus"][0]["status"] == "not_determined"


def test_range_gaps_bands_and_single_sku():
    skus = [sku("A", 1, price="10", group="Red"), sku("B", 1, price="20", group="Red"),
            sku("C", 1, price="30", group="White")]
    gaps = range_gaps(skus, {"A", "B", "C"})
    groups = {g["group"]: g for g in gaps["groups"]}
    assert groups["White"]["gaps"] == ["single_active_sku", "missing_price_bands"]
    assert groups["Red"]["price_bands"] == ["mid", "value"]
    assert groups["Red"]["missing_price_bands"] == ["premium"]


def test_concentration_hhi_and_level():
    result = concentration({"S1": D("60"), "S2": D("40"), "S3": D("0")})
    assert result["hhi"] == D("5200")
    assert result["top_share_pct"] == D("60")
    assert result["level"] == "high"
    assert concentration({})["level"] == "not_determined"
    many = concentration({f"S{i}": D("10") for i in range(10)})
    assert many["level"] == "low" and many["hhi"] == D("1000")


def test_promotion_lift_and_roi():
    result = promotion_results(
        baseline=PeriodSales(D("100"), D("2000")), promo=PeriodSales(D("150"), D("2850")),
        after=PeriodSales(D("90"), D("1800")), unit_cost=D("12"),
        terms=PromotionTerms(allowance_per_case=D("1"), fixed_cost=D("50")),
    )
    assert result["lift_pct"] == D("50")
    # promo GP 2850-1800=1050; base GP 2000-1200=800; incremental 250; cost 150+50=200
    assert result["incremental_gross_profit"] == D("250")
    assert result["net_return"] == D("50")
    assert result["roi_pct"] == D("25")
    assert result["post_period_change_pct"] == D("-10")
    assert result["verdict"] == "worked"


def test_promotion_supplier_funded_and_missing_data():
    funded = promotion_results(
        baseline=PeriodSales(D("0"), D("0")), promo=PeriodSales(D("10"), D("200")), after=None,
        unit_cost=None, terms=PromotionTerms(allowance_per_case=D("2"), supplier_funded=True),
    )
    assert funded["distributor_cost"] == D("0")
    assert funded["verdict"] == "not_measurable"
    assert set(funded["gaps"]) == {"no_baseline_sales", "unavailable_product_cost", "post_period_not_complete"}
    with pytest.raises(ValueError):
        promotion_results(baseline=PeriodSales(D("1"), D("1")), promo=PeriodSales(D("1"), D("1")),
                          after=None, unit_cost=None, terms=PromotionTerms(fixed_cost=D("-1")))


def at(days):
    return datetime(2026, 10, 1, tzinfo=timezone.utc) + timedelta(days=days)


def test_supplier_performance_from_ledger():
    history = SupplierHistory(
        supplier="Bodega",
        orders=[POHistory("P1", at(0), at(30), D("100"), D("100"), True),
                POHistory("P2", at(0), at(50), D("100"), D("90"), True),
                POHistory("P3", at(0), None, D("50"), D("0"), False)],
        receipts=[ReceiptQuality(D("185"), D("5"), D("0"))],
        prices=[PriceObservation("Red", date(2026, 1, 1), D("10")),
                PriceObservation("Red", date(2026, 6, 1), D("11")),
                PriceObservation("White", date(2026, 1, 1), D("8"))],
        promised_lead_days=45,
    )
    result = supplier_performance("tenant-a", history)
    assert result["on_time_pct"] == D("50")
    assert result["fill_rate_pct"] == D("95")
    assert result["median_lead_days"] == D("40")
    assert result["lead_time_spread_days"] == D("20")
    assert result["price_increases"] == 1
    assert result["price_changes"][0]["change_pct"] == D("10")
    assert result["composite_score"] is not None
    assert result["gaps"] == []


def test_supplier_without_promise_has_no_on_time():
    history = SupplierHistory("New", orders=[POHistory("P1", at(0), at(10), D("5"), D("5"), True)])
    result = supplier_performance("tenant-a", history)
    assert result["on_time_pct"] is None
    assert result["composite_score"] is None
    assert "promised_lead_time_not_set" in result["gaps"]
    assert price_changes([]) == []


def ctx(**overrides):
    base = dict(groups={"Red": ["value", "mid"]}, price_band_edges=(D("15"), D("30")),
                median_margin_pct=D("25"), min_margin_pct=D("15"), supplier_score=D("90"))
    base.update(overrides)
    return PortfolioContext(**base)


READY = {k: True for k in ("label_approved", "state_registrations_ready", "samples_available",
                           "supplier_marketing_support", "pricing_confirmed")}


def test_evaluation_accept_fills_gap():
    result = evaluate_candidate(Candidate("Reserva", "Red", D("20"), D("40"), 0, READY), ctx())
    assert result["decision"] == "accept"
    assert result["price_band"] == "premium"
    assert result["factors"]["portfolio_fit"]["score"] == D("100")
    assert result["factors"]["margin"]["margin_pct"] == D("50")


def test_evaluation_develop_and_pass():
    develop = evaluate_candidate(
        Candidate("Reserva", "Red", D("20"), D("40"), 0, {**READY, "label_approved": False}), ctx())
    assert develop["decision"] == "develop"
    assert develop["to_finish"] == ["label_approved"]
    fail = evaluate_candidate(Candidate("Cheap", "Red", D("19"), D("20"), 0, READY), ctx())
    assert fail["decision"] == "pass"
    assert fail["blockers"] == ["margin_below_minimum"]
    with pytest.raises(ValueError):
        evaluate_candidate(Candidate("X", "Red", D("1"), D("0"), 0, READY), ctx())


def test_strategy_ranks_grow_keep_fix_drop():
    rows = rank_segments([
        Segment("Star", D("1200"), D("1000"), D("360"), 10, 40),
        Segment("Steady", D("1000"), D("1000"), D("300"), 30, 40),
        Segment("Thin", D("1000"), D("1000"), D("50"), 30, 40),
        Segment("Gone", D("0"), D("500"), None, 0, 40),
    ])
    actions = {r["name"]: r["action"] for r in rows}
    assert actions == {"Star": "grow", "Steady": "keep", "Thin": "fix", "Gone": "review_drop"}
    assert rows[0]["name"] == "Star"
    assert "margin 30.0%" in rows[0]["why"]
