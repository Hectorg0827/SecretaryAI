"""PR #264 review fixes: currency separation and credit-memo rep attribution."""
import asyncio
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from app.api.deps import get_adapter, get_db
from app.connectors.base import Invoice
from app.connectors.qb_online import QBOnlineAdapter
from app.intelligence.finance.cash_forecast import build_cash_forecast
from app.intelligence.finance.margins import build_margin_report
from app.main import app
from test_finance_planning_api import FakeAdapter, FakeDB, auth

AS_OF = date(2026, 12, 21)
D = Decimal


def invoice(iid, cid, amount, due_offset=5, currency=None, rep=None, lines=()):
    return Invoice(id=iid, qb_id=iid, customer_id=cid, customer_name=cid, date=AS_OF - timedelta(days=10),
                   due_date=AS_OF + timedelta(days=due_offset), total=D(amount), balance=D(amount),
                   status="open", sales_rep=rep, currency=currency,
                   line_items=[{"item_id": i, "quantity": D(q), "amount": D(a)} for i, q, a in lines])


def test_qbo_invoice_normalizers_keep_source_currency():
    adapter = QBOnlineAdapter("c", "s", "a", "r", "realm")
    raw = {"Id": "1", "TxnDate": "2026-12-01", "TotalAmt": "10", "Balance": "10",
           "CustomerRef": {"value": "C1"}, "CurrencyRef": {"value": "EUR"},
           "Line": [{"Id": "1", "DetailType": "SalesItemLineDetail", "Amount": "10",
                     "SalesItemLineDetail": {"ItemRef": {"value": "1"}, "Qty": 1}}]}
    assert adapter._normalize_invoice(raw).currency == "EUR"
    assert adapter._normalize_invoice_summary(raw).currency == "EUR"
    assert adapter._normalize_invoice({**raw, "CurrencyRef": None}).currency is None


def test_cash_forecast_never_counts_foreign_invoice_as_home_currency():
    r = build_cash_forecast(
        as_of=AS_OF, currency="USD", source_system="quickbooks_online", source_observed_at="t",
        bank_accounts=[{"id": "1", "name": "Checking", "balance": "100.00"}],
        open_invoices=[invoice("u", "C1", "50.00"), invoice("e", "C2", "1000.00", currency="EUR"),
                       invoice("h", "C3", "25.00", currency="USD")],
        payment_history=[], open_bills=[], open_purchase_orders=[], low_cash_threshold=None,
    )
    assert r["totals"]["collections"] == "75.00"
    assert r["foreign_currency_invoices_excluded"][0]["id"] == "e"
    assert r["foreign_currency_invoices_excluded"][0]["currency"] == "EUR"
    assert "foreign_currency_invoices_excluded" in r["exceptions"]


ITEMS = {"1": {"name": "Rioja", "sku": "R1", "brand": "Bodega", "unit_cost": D("5")}}


def margins(invoices, memos, dimension="rep"):
    return build_margin_report(invoices, memos, items=ITEMS, customers={}, dimension=dimension,
                               start=AS_OF - timedelta(days=30), end=AS_OF, currency="USD",
                               source_system="s", source_observed_at="t")


def memo(mid, cid, amount, rep=None, currency=None):
    return {"source_credit_memo_id": mid, "customer_id": cid, "total": D(amount), "sales_rep": rep,
            "currency": currency, "line_items": [{"item_id": "1", "quantity": D("1"), "amount": D(amount)}]}


def test_margins_exclude_foreign_invoices_and_memos():
    r = margins([invoice("u", "C1", "100", lines=[("1", "10", "100")]),
                 invoice("e", "C1", "900", currency="EUR", lines=[("1", "10", "900")])],
                [memo("m", "C1", "40", currency="EUR")], dimension="brand")
    assert r["totals"]["gross_revenue"] == "100.00"
    assert r["totals"]["credits_and_returns"] == "0.00"
    assert r["foreign_currency_documents_excluded"] == 2
    assert "foreign_currency_documents_excluded" in r["exceptions"]


def test_credit_memo_rep_from_memo_or_single_rep_customer():
    invoices = [invoice("a", "C1", "100", rep="Ana", lines=[("1", "10", "100")]),
                invoice("b", "C2", "100", rep="Luis", lines=[("1", "10", "100")]),
                invoice("c", "C3", "50", rep="Ana", lines=[("1", "5", "50")]),
                invoice("d", "C3", "50", rep="Luis", lines=[("1", "5", "50")])]
    memos = [memo("m1", "C1", "20"),               # customer's only rep -> Ana
             memo("m2", "C3", "10", rep="Luis"),    # memo's own Sales Rep field wins
             memo("m3", "C3", "5")]                 # two reps: cannot attribute -> disclosed
    rows = {row["label"]: row for row in margins(invoices, memos)["rows"]}
    assert rows["Ana"]["credits_and_returns"] == "20.00" and rows["Ana"]["net_revenue"] == "130.00"
    assert rows["Luis"]["credits_and_returns"] == "10.00"
    assert rows["Unassigned"]["credits_and_returns"] == "5.00"
    report = margins(invoices, memos)
    assert report["credit_memos_rep_unattributed"] == 1
    assert "credit_memos_rep_unattributed" in report["exceptions"]


def test_qbo_credit_memo_carries_sales_rep_field():
    adapter = QBOnlineAdapter("c", "s", "a", "r", "realm")

    async def fake_query(sql):
        return {"QueryResponse": {"CreditMemo": [{
            "Id": "m", "TotalAmt": "5", "CustomerRef": {"value": "C1"},
            "CustomField": [{"Name": "Sales Rep", "StringValue": "Ana"}], "Line": []}]}, "time": "now"}

    adapter._query = fake_query
    memos = asyncio.run(adapter.get_credit_memos_read_only(AS_OF - timedelta(days=5), AS_OF))
    assert memos[0]["sales_rep"] == "Ana"


class ForeignAdapter(FakeAdapter):
    async def get_invoice_summaries_last_n_days(self, days):
        rows = await super().get_invoice_summaries_last_n_days(days)
        today = date.today()
        return [*rows, Invoice(id="E1", qb_id="E1", customer_id="C2", customer_name="C2",
                               date=today - timedelta(days=20), due_date=today - timedelta(days=40),
                               total=D("900"), balance=D("900"), status="open", line_items=[],
                               currency="EUR")]


def test_collections_exclude_foreign_invoices():
    db, adapter = FakeDB(), ForeignAdapter()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_adapter] = lambda: adapter
    try:
        body = TestClient(app).get("/api/finance/planning/ar/collections?currency=USD",
                                   headers=auth("owner")).json()
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_adapter, None)
    assert [p["customer_id"] for p in body["priorities"]] == ["C1"]
    assert body["totals"]["total_open"] == "300.00"
    assert body["foreign_currency_invoices_excluded"] == 1
    assert "foreign_currency_invoices_excluded" in body["exceptions"]
