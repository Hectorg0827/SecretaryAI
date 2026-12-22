"""Regression tests for review findings on the brand/portfolio PR (#276)."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import brand_portfolio_testkit as kit
from app.api.insights._brand_analyses import lifecycle_report, promotion_report
from app.api.insights._brand_data import BrandDataset, Fact
from app.api.insights._product_sales import Product
from app.api.insights._supplier_ledger import read_supplier_histories
from app.intelligence.brands.lifecycle import classify_lifecycle
from app.intelligence.brands.promotions import PeriodSales, PromotionTerms, promotion_results
from app.intelligence.brands.supplier_performance import POHistory, SupplierHistory, supplier_performance


def _product(item_id, cost):
    return Product(item_id=item_id, name=item_id, sku=item_id, stock=D("0"), unit_cost=D(cost),
                   list_price=None, stock_quality="partial")


def _dataset(today, facts, products):
    return BrandDataset(
        company_id="tenant-a", today=today, window_start=today - timedelta(days=799),
        read_at=datetime.now(timezone.utc), catalog={p.item_id: p for p in products},
        brand_of={p.item_id: "Valley" for p in products}, brand_source={p.item_id: "quickbooks" for p in products},
        supplier_of={}, facts=facts, customers={}, po_lines=[],
    )


def _fact(day, item, cases, sales):
    return Fact(f"I-{day}-{item}", day, "A1", item, "Valley", D(cases), D(sales), "CA")


# 5010981092: each period is costed from its own product mix.

def test_promotion_engine_uses_each_periods_cost_of_goods():
    result = promotion_results(
        baseline=PeriodSales(D("10"), D("100"), D("50")), promo=PeriodSales(D("10"), D("1000"), D("900")),
        after=None, unit_cost=None, terms=PromotionTerms(),
    )
    assert result["incremental_gross_profit"] == D("50")


def test_promotion_report_costs_baseline_and_promo_mix_separately():
    today = date(2026, 12, 20)
    start, end = date(2026, 12, 1), date(2026, 12, 10)
    facts = [_fact(date(2026, 11, 25), "cheap", 10, 100),    # baseline: cheap product, cost 5
             _fact(date(2026, 12, 5), "premium", 10, 1000)]  # promo: premium product, cost 90
    ds = _dataset(today, facts, [_product("cheap", "5"), _product("premium", "90")])
    report = promotion_report(ds, {"id": "p", "name": "Mix", "brand": "Valley", "kind": "display",
                                   "start_date": start.isoformat(), "end_date": end.isoformat(),
                                   "allowance_per_case": 0, "fixed_cost": 0})
    assert report["incremental_gross_profit"] == 50.0
    assert report["net_return"] == 50.0


# 5010981102: a partly elapsed month is not compared with complete months.

def test_partial_current_month_does_not_read_as_decline():
    today = date(2026, 12, 1)
    facts = [_fact(date(2026 if m <= 11 else 2025, m if m <= 11 else 12, 15), "x", 30, 300)
             for m in list(range(1, 12)) + [12]]
    facts.append(_fact(today, "x", 1, 10))   # one case on the first day of the month
    ds = _dataset(today, facts, [_product("x", "5")])
    report = lifecycle_report(ds, months=12)
    brand = report["brands"][0]
    assert brand["stage"] == "mature", brand["explanation"]
    assert brand["month_to_date_cases"] == 1.0
    assert report["months"][-1] == "2026-11-01"


def test_first_sales_this_month_is_a_launch():
    result = classify_lifecycle([D("0")] * 12, month_to_date_cases=D("4"))
    assert result.stage == "launch"
    assert classify_lifecycle([D("0")] * 12, month_to_date_cases=D("0")).stage == "inactive"


# 5010981111: short deliveries count against fill rate once they are late.

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _po(po_id, approved_days_ago, ordered, received, closed):
    approved = NOW - timedelta(days=approved_days_ago)
    return POHistory(po_id, approved, approved + timedelta(days=20), D(ordered), D(received), closed)


def test_overdue_short_delivery_lowers_fill_rate():
    history = SupplierHistory("Bodega", orders=[_po("P1", 100, "100", "100", True),
                                                _po("P2", 90, "100", "60", False),   # short and late
                                                _po("P3", 10, "100", "50", False)],  # short, still in promise
                              promised_lead_days=45)
    result = supplier_performance("tenant-a", history, as_of=NOW)
    assert result["fill_rate_pct"] == D("80")


def test_short_delivery_without_promise_is_reported_not_hidden():
    history = SupplierHistory("Bodega", orders=[_po("P1", 100, "100", "100", True),
                                                _po("P2", 90, "100", "60", False)])
    result = supplier_performance("tenant-a", history, as_of=NOW)
    assert result["fill_rate_pct"] == D("100")
    assert "short_orders_not_scored_without_promised_lead_time" in result["gaps"]


def test_ledger_partially_received_order_reaches_fill_rate():
    db = kit.ledger_db()
    now = datetime.now(timezone.utc)
    db.tables["purchasing_orders"].append({
        "id": "po3", "company_id": "tenant-a", "supplier_ref": "Bodega Sur", "status": "partially_received",
        "approved_at": (now - timedelta(days=90)).isoformat(), "created_at": "4"})
    db.tables["purchasing_order_lines"].append(
        {"company_id": "tenant-a", "po_id": "po3", "qty_ordered": 100, "qty_received": 40})
    db.tables["warehouse_receipt_documents"].append(
        {"id": "r3", "company_id": "tenant-a", "po_id": "po3", "posted_at": (now - timedelta(days=60)).isoformat()})
    histories, _ = read_supplier_histories(db, "tenant-a", [])
    result = supplier_performance("tenant-a", histories["Bodega Sur"])
    # po1 100/100 and po2 80/100 (fixture) plus the late short po3 40/100.
    assert result["fill_rate_pct"] == D("220") * 100 / D("300")
