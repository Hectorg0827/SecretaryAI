"""The Sales report adds up to the dashboard's sales figure, to the cent.

Real QuickBooks shapes go through the real connectors; only the network is fake.
"""
from collections import Counter
from datetime import date
from decimal import Decimal as D
from unittest.mock import AsyncMock

import pytest

from app.connectors.qb_desktop import QBDesktopAdapter
from app.connectors.qb_online import QBOnlineAdapter
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.intelligence.net_sales import (
    NO_CUSTOMER_ID, OTHER_ITEM_ID, detailed_sales, read_sales_documents,
)
from app.intelligence.sales_report import build_sales_facts

CUR = (date(2026, 1, 1), date(2026, 3, 31))
PRI = (date(2025, 1, 1), date(2025, 3, 31))
SHIPPING = {"DetailType": "SalesItemLineDetail", "Amount": 12, "SalesItemLineDetail": {"ItemRef": {"value": "SHIPPING_ITEM_ID"}}}


def sold(line_id, item, qty, amount):
    return {"Id": line_id, "DetailType": "SalesItemLineDetail", "Amount": amount,
            "SalesItemLineDetail": {"ItemRef": {"value": item, "name": f"Item {item}"}, "Qty": qty}}


def doc(doc_id, total, lines, *, customer="C1", tax=None, rep=None, day="2026-01-05", **extra):
    raw = {"Id": doc_id, "TxnDate": day, "TotalAmt": total, "Balance": 0, "Line": lines, **extra}
    if customer:
        raw["CustomerRef"] = {"value": customer, "name": f"Store {customer}"}
    if tax is not None:
        raw["TxnTaxDetail"] = {"TotalTax": tax}
    if rep:
        raw["CustomField"] = [{"Name": "Sales Rep", "StringValue": rep}]
    return raw


QBO = {
    "Invoice": [
        # 100.00 of product, 10% off, 12.00 freight, 8.16 tax
        doc("1", 110.16, [sold("1", "A", 10, 100), SHIPPING,
                          {"DetailType": "DiscountLineDetail", "Amount": 10}], tax=8.16, rep="Ana"),
        # a bundle, in euros
        doc("2", 33.33, [{"DetailType": "GroupLineDetail", "GroupLineDetail": {
            "Line": [sold("1", "A", 1, 11.11), sold("2", "B", 2, 22.22)]}}],
            customer="C2", ExchangeRate=1.0837, CurrencyRef={"value": "EUR"}),
        doc("3", 0, [sold("1", "A", 1, 0)], customer="C3", PrivateNote="Voided"),
    ],
    "SalesReceipt": [doc("4", 25, [sold("1", "B", 1, 25)], customer=None)],
    "CreditMemo": [doc("5", 43.2, [sold("1", "A", 4, 40)], tax=3.2)],
    "RefundReceipt": [doc("6", 7.5, [{"DetailType": "SalesItemLineDetail", "Amount": 7.5}], customer="C2")],
}


def adapter_for(qb) -> UnifiedDataAdapter:
    adapter = UnifiedDataAdapter({})
    adapter._qb = qb
    return adapter


def online(data=QBO):
    qb = QBOnlineAdapter("client", "secret", "access", "refresh", "realm")

    async def query(entity, where="", **_):
        rows = data.get(entity, [])
        return [r for r in rows if f"'{r['TxnDate']}'" >= where.split(">= ")[1][:12]
                and f"'{r['TxnDate']}'" <= where.split("<= ")[1][:12]] if "TxnDate" in where else rows
    qb._query_all = query
    qb.get_item_brand_hints = AsyncMock(return_value={"A": {"name": "Reposado", "sku": "", "brand": "Casa"}})
    qb.get_sales_rep_field_status = AsyncMock(return_value="configured")
    return adapter_for(qb)


async def report(adapter) -> dict:
    inputs = await adapter.get_sales_report_inputs(current=CUR, prior=PRI)
    inputs.pop("rep_field")
    return build_sales_facts(**inputs, current=CUR, prior=PRI, brand_overrides={})


@pytest.mark.asyncio
async def test_quickbooks_online_report_equals_the_dashboard():
    adapter = online()
    dashboard = sum(d.amount for d in await read_sales_documents(adapter, *CUR))
    result = await report(adapter)
    assert dashboard == D("102.00") + D("36.12") + D("25") - D("40") - D("7.50")
    assert D(sum(f[5] for f in result["facts"])) / 100 == dashboard

    products = [p["id"] for p in result["products"]]
    by_product, cases = Counter(), Counter()
    for fact in result["facts"]:
        by_product[products[fact[3]]] += fact[5]
        cases[products[fact[3]]] += fact[6]
    # A: 100.00 + 12.04 (11.11 euros) - 40.00 returned; the rest is its own row.
    assert by_product["A"] == 7204 and cases["A"] == 7
    assert by_product[OTHER_ITEM_ID] == 200 - 750  # freight less discount, less the refund with no product
    assert {f[1] for f in result["facts"] if f[5] < 0 and products[f[3]] == "A"} == {-1}
    assert result["invoice_count"] == 3 and result["quality"]["invoices_used"] == 3
    names = {c["id"]: c["name"] for c in result["customers"]}
    assert names[NO_CUSTOMER_ID] == "No customer on the sale"


@pytest.mark.asyncio
async def test_a_credit_goes_to_the_only_rep_of_that_customer_and_is_never_guessed():
    result = await report(online())
    credit = next(f for f in result["facts"] if f[5] == -4000)
    assert result["reps"][credit[4]] == "Ana"
    two_reps = {**QBO, "Invoice": [*QBO["Invoice"], doc("9", 5, [sold("1", "A", 1, 5)], rep="Luis")]}
    result = await report(online(two_reps))
    credit = next(f for f in result["facts"] if f[5] == -4000)
    assert credit[4] == 0


@pytest.mark.asyncio
async def test_quickbooks_desktop_report_equals_the_dashboard():
    def line(line_id, item, qty, amount, rate="1"):
        return {"id": line_id, "item": {"id": item, "fullName": item} if item else None,
                "quantity": qty, "rate": rate, "amount": amount}
    c = {"customer": {"id": "C1", "fullName": "Store"}, "transactionDate": "2026-02-01"}
    pages = {
        "/quickbooks-desktop/invoices": [{**c, "id": "1", "subtotal": "90.00", "salesTaxTotal": "7.20",
                                          "balanceRemaining": "0", "lines": [line("1", "A", 10, "100.00"), line("2", "Disc", None, "-10.00")]}],
        "/quickbooks-desktop/sales-receipts": [{**c, "id": "2", "totalAmount": "20.00", "lines": [line("1", "B", 1, "20.00")]}],
        # QuickBooks' own "Subtotal" row repeats the line above it.
        "/quickbooks-desktop/credit-memos": [{**c, "id": "3", "totalAmount": "16.20", "salesTaxTotal": "1.20", "lines": [
            line("1", "A", 1, "15.00"), line("2", "Subtotal", None, "15.00", rate=None)]}],
    }
    qb = QBDesktopAdapter("key", "user")

    async def paginate(path, params=None):
        return pages.get(path, []) if not params or params["transactionDateFrom"].startswith("2026") else []
    qb._paginate = paginate
    adapter = adapter_for(qb)
    result = await report(adapter)
    assert sum(f[5] for f in result["facts"]) == 9500
    assert sum(d.amount for d in await read_sales_documents(adapter, *CUR)) == D("95.00")
    assert OTHER_ITEM_ID not in {p["id"] for p in result["products"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("entity", ["SalesReceipt", "CreditMemo", "RefundReceipt"])
async def test_a_source_that_cannot_be_read_is_an_error_not_a_smaller_number(entity):
    adapter = online()
    working = adapter._qb._query_all

    async def broken(name, where="", **kw):
        if name == entity:
            raise ConnectionError("QuickBooks down")
        return await working(name, where, **kw)
    adapter._qb._query_all = broken
    with pytest.raises(ConnectionError):
        await report(adapter)


def test_the_parts_always_add_up_to_the_document():
    [sale] = detailed_sales([{"id": "1", "date": "2026-01-02", "customer_id": "C", "total": "100.00", "line_items": [
        {"item_id": "A", "quantity": "3", "amount": "33.335"}, {"item_id": "B", "amount": "not a number"}, "junk"]}])
    assert sum(line["amount"] for line in sale.line_items) == D("100.00")
    assert sale.line_items[-1]["item_id"] == OTHER_ITEM_ID
