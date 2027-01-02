"""Every Finance total can be opened, and what is behind it adds up to it."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.connectors.qb_online import QBOnlineAdapter
from app.intelligence.finance.cash_forecast import build_cash_forecast
from app.intelligence.finance.margins import DIMENSIONS, build_margin_report
from app.intelligence.finance.payables import build_payables_report

from test_finance_planning_api import BASE, PERIOD, TODAY, FakeAdapter, auth, env, inv  # noqa: F401

D = Decimal
SOURCE = {"currency": "USD", "source_system": "quickbooks_online", "source_observed_at": "now"}


def total(amounts):
    return sum((D(a) for a in amounts), D(0))


def bill(n, due, balance, **more):
    return {"source_bill_id": n, "doc_number": f"N-{n}", "vendor_id": "v", "vendor_name": "Rioja SL", "txn_date": "2026-11-02",
            "due_date": due and (TODAY + timedelta(days=due)).isoformat(), "total": D(balance), "balance": D(balance), "currency": None, **more}


def test_the_bills_behind_the_totals_add_up_to_them():
    bills = [bill("1", -9, "100.10", lines=[{"name": "Rioja\n12x750", "detail": None, "quantity": D("10.0"), "amount": D("100.1")}, {"name": "", "amount": "x"}]),
             bill("2", 3, "50"), bill("3", 40, "7"), bill("4", None, "1")]
    report = build_payables_report(bills, [], as_of=TODAY, detail=True, **SOURCE)
    found = report["bills"]
    assert total(b["balance"] for b in found) == D(report["open_total"]) == D("158.10")
    assert total(b["balance"] for b in found if b["days_overdue"]) == D(report["overdue_total"])
    assert total(b["balance"] for b in found if b["due_this_week"]) == D(report["due_this_week_total"])
    assert found[0]["lines"][0] == {"name": "Rioja 12x750", "detail": "", "quantity": "10", "unit_price": None, "amount": "100.10"}
    assert found[0]["lines"][1]["amount"] is None and found[0]["date"] == "2026-11-02"
    assert "bills" not in build_payables_report(bills, [], as_of=TODAY, **SOURCE)


def test_what_is_in_each_cash_week_adds_up_to_the_week():
    invoices = [inv("late", "C1", "100.01", "100.01", -10), inv("very", "C1", "90", "90", -60), inv("next", "C2", "40", "40", 9),
                inv("far", "C2", "5", "5", 200), inv("old", "C2", "77", "77", -120)]
    orders = [{"source_po_id": "p1", "number": "PO-9", "vendor_id": "v", "vendor_name": "Rioja SL", "total": D("30"), "expected_date": (TODAY + timedelta(days=15)).isoformat(),
               "billed": False, "currency": None, "lines": [{"item_id": "1", "name": "Rioja", "quantity": D("3"), "unit_price": D("10")}]}]
    orders.append({**orders[0], "source_po_id": "p2", "expected_date": None})
    forecast = build_cash_forecast(as_of=TODAY, bank_accounts=[{"name": "Checking", "balance": "500"}], open_invoices=invoices, payment_history=[],
                                   open_bills=[bill("1", -9, "60"), bill("2", 9, "20")], open_purchase_orders=orders, low_cash_threshold=None, detail=True, **SOURCE)
    for week in forecast["weeks"]:
        for column, kind in (("collections", "invoice"), ("bills", "bill"), ("purchase_orders", "purchase_order")):
            inside = total(w["amount"] for e in forecast["entries"] if e["type"] == kind for w in e["weeks"] if w["week"] == week["week"])
            assert inside == D(week[column]), (week["week"], column)
    by_id = {e["id"]: e for e in forecast["entries"]}
    assert len(by_id["late"]["weeks"]) == 4 and by_id["late"]["basis"] == "late" and by_id["far"]["weeks"] == []
    assert "old" not in by_id     # doubtful, listed on its own
    assert by_id["p2"]["weeks"] == [] and by_id["p2"]["expected"] is None and by_id["p2"]["lines"]     # no date, still opens
    assert by_id["p1"]["number"] == "PO-9" and by_id["p1"]["lines"][0]["unit_price"] == "10.00"


def test_margin_inside_a_group_adds_up_to_the_group():
    items = {"1": {"name": "Tinto", "sku": "T", "brand": "Rioja", "unit_cost": D("2")}, "2": {"name": "Blanco", "sku": "B", "brand": "Rioja", "unit_cost": D("3")},
             "3": {"name": "Ron", "sku": "R", "brand": "Cana", "unit_cost": None}}
    customers = {"C1": {"name": "Deli", "territory": "NY", "rep": None}, "C2": {"name": "Bay", "territory": "NJ", "rep": None}}
    invoices = [inv("1", "C1", "60", "0", 5, [("1", "5", "20"), ("2", "5", "30"), ("3", "1", "10")]), inv("2", "C2", "8", "0", 5, [("1", "2", "8")])]
    memos = [{"source_credit_memo_id": "m", "customer_id": "C1", "total": "4", "line_items": [{"item_id": "1", "quantity": "1", "amount": "4"}]}]
    window = {"items": items, "customers": customers, "start": TODAY - timedelta(days=30), "end": TODAY}

    def report(dimension, **within):
        return build_margin_report(invoices, memos, dimension=dimension, within=within, **window, **SOURCE)
    for outer in DIMENSIONS:
        for row in report(outer)["rows"]:
            for inner in DIMENSIONS:
                inside = report(inner, **{outer: row["key"]})
                for figure in ("net_revenue", "gross_margin", "cost_of_goods"):
                    assert D(inside["totals"][figure]) == D(row[figure]) == total(r[figure] for r in inside["rows"])
                assert inside["totals"]["gross_margin_pct"] == row["gross_margin_pct"]
                assert inside["within"] == [{"dimension": outer, "key": row["key"], "label": row["label"]}]


def test_the_records_are_sent_only_when_asked_and_only_to_the_right_role(env):  # noqa: F811
    client, _, _ = env
    for path, key in (("ar/collections", "invoices"), ("ap", "bills"), ("cash-forecast", "entries")):
        assert key not in client.get(f"{BASE}/{path}?currency=USD", headers=auth("owner")).json()
        assert client.get(f"{BASE}/{path}?currency=USD&detail=true", headers=auth("owner")).json()[key]
        assert client.get(f"{BASE}/{path}?currency=USD&detail=true", headers=auth("sales_rep")).status_code == 403
    owed = client.get(f"{BASE}/ar/collections?currency=USD&detail=true", headers=auth("ar_specialist")).json()
    assert owed["invoices"] == [{"id": "I1", "number": None, "customer_id": "C1", "customer_name": "Corner Deli", "date": (TODAY - timedelta(days=20)).isoformat(),
                                 "due_date": (TODAY - timedelta(days=40)).isoformat(), "total": "300.00", "balance": "300.00", "bucket": "days_31_60", "days_late": 40}]
    assert owed["totals"]["total_overdue"] == "300.00"
    assert client.get(f"{BASE}/ap?currency=USD&detail=true", headers=auth("ar_specialist")).status_code == 403
    assert client.get(f"{BASE}/cash-forecast?currency=USD&detail=true", headers=auth("owner")).json()["alert_stored_for_briefing"] is False


def test_margin_inside_a_brand_over_http(env):  # noqa: F811
    client, _, _ = env
    got = client.get(f"{BASE}/margins?{PERIOD}&dimension=sku&currency=USD&within=brand:Bodega", headers=auth("owner"))
    assert [r["label"] for r in got.json()["rows"]] == ["R1"]
    assert got.json()["totals"]["net_revenue"] == "300.00" and got.json()["totals"]["credit_memo_documents_total"] is None
    other = client.get(f"{BASE}/margins?{PERIOD}&dimension=sku&currency=USD&within=brand:Other", headers=auth("owner")).json()
    assert other["rows"] == [] and other["totals"]["net_revenue"] == "0.00"
    for bad in ("within=brand:A&within=brand:B", "within=cost:A", "within=brand", "within=brand:"):
        assert client.get(f"{BASE}/margins?{PERIOD}&currency=USD&{bad}", headers=auth("owner")).status_code == 422


@pytest.mark.parametrize("line,expected", [
    ({"Amount": 20, "Description": "May rent", "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "9", "name": "Rent"}}}, ("Rent", None, 20)),
    ({"Amount": 30, "ItemBasedExpenseLineDetail": {"ItemRef": {"value": "1", "name": "Rioja"}, "Qty": 3}}, ("Rioja", 3, 30))])
def test_a_bill_says_what_is_on_it(line, expected):
    raw = {"Id": "1", "TotalAmt": 50, "Balance": 50, "VendorRef": {"value": "v", "name": "V"}, "Line": [line, {"DetailType": "x"}]}
    shown = QBOnlineAdapter.__new__(QBOnlineAdapter)._normalize_open_bill(raw)["lines"]
    assert [(x["name"], x["quantity"], x["amount"]) for x in shown] == [expected]
