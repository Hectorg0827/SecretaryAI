"""Pure finance planning calculations: AP, cash forecast, margins, brand P&L, reminders."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.connectors.base import Invoice
from app.intelligence.finance.brand_pnl import build_brand_pnl, split_exact, validate_allocation_model
from app.intelligence.finance.cash_forecast import build_cash_forecast, customer_payment_delays
from app.intelligence.finance.collection_reminders import draft_reminder, eligible_for_reminder
from app.intelligence.finance.margins import build_margin_report
from app.intelligence.finance.payables import build_payables_report, classify_bill

AS_OF = date(2026, 12, 21)
D = Decimal


def bill(bid, vendor, balance, due_offset, total=None, vid=None, accounts=(), currency=None):
    return {
        "source_bill_id": bid, "vendor_id": vid or vendor, "vendor_name": vendor,
        "total": D(total or balance), "balance": D(balance),
        "due_date": (AS_OF + timedelta(days=due_offset)).isoformat() if due_offset is not None else None,
        "line_accounts": list(accounts), "line_descriptions": [], "currency": currency,
    }


# ── payables ─────────────────────────────────────────────────────────────────

def test_classify_bill_keywords_and_company_override():
    assert classify_bill({"vendor_name": "Acme Customs Brokers"})[0] == "customs_broker"
    assert classify_bill({"vendor_name": "US CBP"})[0] == "duties"
    assert classify_bill({"vendor_name": "Blue Ocean Freight"})[0] == "freight"
    assert classify_bill({"vendor_name": "Bodega Rioja", "line_accounts": ["Import Duty"]}) == ("duties", "keyword:duty")
    assert classify_bill({"vendor_name": "Bodega Rioja"}) == ("supplier", "default")
    assert classify_bill({"vendor_id": "V9", "vendor_name": "Blue Ocean Freight"},
                         {"V9": "supplier"}) == ("supplier", "company_setting")


def test_payables_aging_due_this_week_and_credits_not_double_counted():
    bills = [
        bill("1", "Bodega Rioja", "1000.00", 3),        # due this week
        bill("2", "Blue Ocean Freight", "250.50", -10),  # overdue 10 days
        bill("3", "Acme Customs Brokers", "99.99", -45),
        bill("4", "Bodega Rioja", "500.00", 40),
        bill("5", "Paid Vendor", "0.00", -5, total="10"),
        bill("6", "No Due", "10.00", None),
        bill("7", "Euro Vendor", "70.00", 1, currency="EUR"),
        bill("8", "Broken", "20.00", 1, total="10.00"),  # balance > total
    ]
    credits = [{"vendor_id": "Bodega Rioja", "vendor_name": "Bodega Rioja", "balance": D("100.00")},
               {"vendor_id": "X", "vendor_name": "X", "balance": None}]
    r = build_payables_report(bills, credits, as_of=AS_OF, currency="USD",
                              source_system="quickbooks_online", source_observed_at="t")
    assert r["open_total"] == "1860.49"
    assert r["overdue_total"] == "350.49"
    assert r["buckets"]["current"] == "1500.00"
    assert r["buckets"]["days_1_30"] == "250.50"
    assert r["buckets"]["days_31_60"] == "99.99"
    assert r["buckets"]["no_due_date"] == "10.00"
    assert [b["source_bill_id"] for b in r["due_this_week"]] == ["1"]
    assert r["due_this_week_total"] == "1000.00"
    assert r["by_category"]["freight"] == "250.50"
    assert r["by_category"]["customs_broker"] == "99.99"
    assert r["vendor_credits_available"] == "100.00"
    assert r["net_if_credits_applied"] == "1760.49"
    assert r["source_system"] == "quickbooks_online" and r["accounting_reconciled"] is False
    assert set(r["exceptions"]) == {"bills_skipped_invalid", "foreign_currency_bills_excluded",
                                    "vendor_credit_balance_unknown", "bills_without_due_date"}
    assert r["vendors"][0]["vendor_name"] == "Blue Ocean Freight"


def test_payables_duplicate_bill_id_is_skipped_not_double_counted():
    r = build_payables_report([bill("1", "A", "10", 5), bill("1", "A", "10", 5)], [], as_of=AS_OF,
                              currency="USD", source_system="s", source_observed_at="t")
    assert r["open_total"] == "10.00"
    assert r["skipped"][0]["reason"] == "duplicate bill id"


def test_payables_requires_confirmed_currency():
    with pytest.raises(ValueError):
        build_payables_report([], [], as_of=AS_OF, currency="usd", source_system="s", source_observed_at="t")


# ── cash forecast ────────────────────────────────────────────────────────────

def inv(iid, cid, balance, due_offset, status="open"):
    return Invoice(id=iid, qb_id=iid, customer_id=cid, customer_name=cid, date=AS_OF - timedelta(days=200),
                   due_date=AS_OF + timedelta(days=due_offset) if due_offset is not None else None,
                   total=D(balance), balance=D(balance), status=status, line_items=[])


def test_payment_delays_median_needs_two_samples():
    hist = [
        {"customer_id": "A", "invoice_due_date": "2026-01-01", "paid_date": "2026-01-11"},
        {"customer_id": "A", "invoice_due_date": "2026-02-01", "paid_date": "2026-02-15"},
        {"customer_id": "B", "invoice_due_date": "2026-02-01", "paid_date": "2026-02-01"},
    ]
    per, company = customer_payment_delays(hist)
    assert per == {"A": 12}
    assert company == 10


def test_cash_forecast_weeks_threshold_alert_and_exclusions():
    hist = [
        {"customer_id": "A", "invoice_due_date": "2026-01-01", "paid_date": "2026-01-15"},
        {"customer_id": "A", "invoice_due_date": "2026-02-01", "paid_date": "2026-02-15"},
    ]
    r = build_cash_forecast(
        as_of=AS_OF, currency="USD", source_system="quickbooks_online", source_observed_at="t",
        bank_accounts=[{"id": "1", "name": "Checking", "balance": "5000.00"},
                       {"id": "2", "name": "Euro", "balance": "900", "currency": "EUR"}],
        open_invoices=[inv("i1", "A", "1000.00", 0),       # +14 days -> week 3
                       inv("i2", "B", "300.00", -5),       # overdue -> week 1 (company median 14 -> day 9 -> week 2)
                       inv("i3", "C", "800.00", -120),     # doubtful
                       inv("i4", "C", "50.00", None)],     # unscheduled
        payment_history=hist,
        open_bills=[bill("b1", "V", "4000.00", -3), bill("b2", "V", "3000.00", 8)],
        open_purchase_orders=[
            {"source_po_id": "p1", "vendor_name": "V", "total": "700.00", "expected_date": (AS_OF + timedelta(days=20)).isoformat()},
            {"source_po_id": "p2", "vendor_name": "V", "total": "999.00", "expected_date": AS_OF.isoformat(), "billed": True},
        ],
        low_cash_threshold=D("1000"),
    )
    assert r["opening_cash"] == "5000.00"
    weeks = r["weeks"]
    assert len(weeks) == 13
    assert weeks[0]["bills"] == "4000.00" and weeks[0]["closing"] == "1000.00"
    assert weeks[1]["collections"] == "300.00" and weeks[1]["bills"] == "3000.00"
    assert weeks[1]["closing"] == "-1700.00"
    assert weeks[2]["collections"] == "1000.00" and weeks[2]["purchase_orders"] == "700.00"
    assert r["alert"]["week"] == 2 and r["alert"]["severity"] == "high"
    assert r["doubtful_total"] == "800.00"
    assert r["unscheduled"][0]["id"] == "i4"
    assert r["purchase_orders_excluded_already_billed"] == 1
    assert r["collection_timing_basis"] == {"customer_history": 1, "company_history": 1, "due_date": 0}
    assert "bank_accounts_excluded" in r["exceptions"]
    assert r["lowest_week"] == {"week": 2, "closing": "-1700.00"}


def test_cash_forecast_without_bank_balance_makes_no_alert_claim():
    r = build_cash_forecast(as_of=AS_OF, currency="USD", source_system="s", source_observed_at="t",
                            bank_accounts=[], open_invoices=[], payment_history=[],
                            open_bills=[bill("b", "V", "10", 1)], open_purchase_orders=None,
                            low_cash_threshold=D("100"))
    assert r["forecast_status"] == "unavailable"
    assert r["alert"] is None and r["weeks"] == [] and r["opening_cash"] is None
    assert "purchase_orders_not_read" in r["exceptions"]


# ── margins and brand P&L ────────────────────────────────────────────────────

ITEMS = {
    "1": {"name": "Rioja Crianza", "sku": "RC-750", "brand": "Bodega Rioja", "unit_cost": D("6.00")},
    "2": {"name": "Mezcal Joven", "sku": "MJ-750", "brand": "Mezcal Sol", "unit_cost": D("12.50")},
    "3": {"name": "Sample kit", "sku": "", "brand": None, "unit_cost": None},
}
CUSTOMERS = {"C1": {"name": "Corner Deli", "territory": "FL"}, "C2": {"name": "Bay Grocers", "territory": "GA"}}


def sale(iid, cid, lines, rep=None, status="open"):
    return Invoice(id=iid, qb_id=iid, customer_id=cid, customer_name=cid, date=AS_OF - timedelta(days=5),
                   due_date=AS_OF, total=D("0"), balance=D("0"), status=status, sales_rep=rep,
                   line_items=[{"item_id": i, "quantity": D(q), "amount": D(a)} for i, q, a in lines])


def margin(dimension):
    invoices = [
        sale("a", "C1", [("1", "10", "100.00"), ("3", "1", "5.00")], rep="Ana"),
        sale("b", "C2", [("2", "4", "80.00")]),
        sale("v", "C2", [("2", "100", "9999.00")], status="void"),
        sale("a", "C1", [("1", "10", "100.00")]),  # duplicate id ignored
    ]
    memos = [{"source_credit_memo_id": "m1", "customer_id": "C1", "total": D("20.00"),
              "line_items": [{"item_id": "1", "quantity": D("2"), "amount": D("20.00")}]}]
    return build_margin_report(invoices, memos, items=ITEMS, customers=CUSTOMERS, dimension=dimension,
                               start=AS_OF - timedelta(days=30), end=AS_OF, currency="USD",
                               source_system="quickbooks_online", source_observed_at="t")


def test_margin_by_brand_nets_credits_and_flags_uncosted():
    r = margin("brand")
    rows = {row["label"]: row for row in r["rows"]}
    rioja = rows["Bodega Rioja"]
    assert rioja["gross_revenue"] == "100.00" and rioja["credits_and_returns"] == "20.00"
    assert rioja["net_revenue"] == "80.00" and rioja["cost_of_goods"] == "60.00"
    assert rioja["gross_margin"] == "20.00" and rioja["gross_margin_pct"] == "25.0"
    assert rows["Mezcal Sol"]["gross_margin"] == "30.00"
    assert rows["Unbranded"]["cost_coverage_pct"] == "0.0"
    assert r["totals"]["net_revenue"] == "165.00"
    assert r["totals"]["gross_margin"] == "50.00"
    assert "items_without_cost" in r["exceptions"]
    assert r["cost_basis"] == "current_quickbooks_purchase_cost_not_landed"


@pytest.mark.parametrize("dimension,labels", [
    ("sku", {"RC-750", "MJ-750", "Sample kit"}),
    ("account", {"Corner Deli", "Bay Grocers"}),
    ("rep", {"Ana", "Unassigned"}),
    ("territory", {"FL", "GA"}),
])
def test_margin_other_dimensions(dimension, labels):
    assert {row["label"] for row in margin(dimension)["rows"]} == labels


def test_split_exact_always_sums_to_amount():
    parts = split_exact(D("100.00"), {"a": D(1), "b": D(1), "c": D(1)})
    assert sum(parts.values()) == D("100.00")
    assert sorted(parts.values()) == [D("33.33"), D("33.33"), D("33.34")]


def test_allocation_model_validation():
    with pytest.raises(ValueError):
        validate_allocation_model({"cost_pools": [{"key": "x", "amount": "10", "driver": "magic"}]})
    with pytest.raises(ValueError):
        validate_allocation_model({"cost_pools": [{"key": "x", "amount": "10", "driver": "manual",
                                                   "manual_shares": {"A": "50"}}]})
    assert validate_allocation_model(None) == {"cost_pools": []}


def test_brand_pnl_allocates_pools_and_explains():
    model = {"cost_pools": [
        {"key": "rep_time", "label": "Rep time", "amount": "30.00", "driver": "revenue"},
        {"key": "samples", "label": "Samples", "amount": "10.00", "driver": "manual",
         "manual_shares": {"Bodega Rioja": "100"}},
        {"key": "warehouse", "label": "Warehouse", "amount": "9.00", "driver": "equal"},
    ]}
    pnl = build_brand_pnl(margin("brand"), model)
    rows = {r["brand"]: r for r in pnl["rows"]}
    total_alloc = sum(D(r["allocated_costs"]) for r in pnl["rows"])
    assert total_alloc == D("49.00")
    assert rows["Bodega Rioja"]["allocations"]["samples"] == "10.00"
    assert pnl["totals"]["brand_profit"] == "1.00"
    # A brand with no cost in QuickBooks has an unknown profit, never a loss.
    assert pnl["brands_without_cost"] == [b for b, r in rows.items() if r["brand_profit"] is None] != []
    assert "brand_costs_missing" in pnl["exceptions"]
    assert len(pnl["explanations"]) == 3 and "share of net revenue" in pnl["explanations"][0]["explanation"]
    assert pnl["allocation_model_set"] is True


def test_brand_pnl_without_model_equals_gross_margin():
    pnl = build_brand_pnl(margin("brand"), None)
    assert pnl["totals"]["brand_profit"] == pnl["totals"]["gross_margin"]
    assert pnl["allocation_model_set"] is False


# ── reminders ────────────────────────────────────────────────────────────────

def test_reminder_eligibility_and_bilingual_drafts():
    row = {"customer_id": "C1", "customer_name": "Corner\nDeli", "priority": "high",
           "collectible_overdue_amount": D("1234.5"), "promise_status": "none", "reasons": []}
    assert eligible_for_reminder(row) == (True, "eligible")
    assert eligible_for_reminder({**row, "promise_status": "active"})[0] is False
    assert eligible_for_reminder({**row, "priority": "disputed_hold"})[0] is False
    en = draft_reminder(row, language="en", currency="USD", company_name="Lion Imports",
                        customer_email=None, overdue_invoice_count=2, source_system="quickbooks_online",
                        as_of="2026-12-21")
    assert "USD 1234.50" in en["body"] and "Corner Deli" in en["body"]
    assert en["recipient_missing"] is True and en["external_send_authorized"] is False
    es = draft_reminder(row, language="es", currency="USD", company_name="Lion Imports",
                        customer_email="ap@deli.test", overdue_invoice_count=2,
                        source_system="quickbooks_online", as_of="2026-12-21")
    assert es["subject"].startswith("Recordatorio") and "factura" in es["body"]
    for text in (en["body"], es["body"]):
        for banned in ("legal", "attorney", "fee", "abogado", "cargo"):
            assert banned not in text.lower()
