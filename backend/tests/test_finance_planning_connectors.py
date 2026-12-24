"""Read-only finance connector reads for QuickBooks Online and Desktop (mocked HTTP)."""
import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.connectors.qb_desktop import QBDesktopAdapter
from app.connectors.qb_online import QBOnlineAdapter
from app.connectors.unified_adapter import UnifiedDataAdapter


def run(coro):
    return asyncio.run(coro)


def qbo(pages: dict):
    adapter = QBOnlineAdapter("client", "secret", "access", "refresh", "realm")
    seen = []

    async def fake_query(sql):
        seen.append(sql)
        entity = sql.split()[3]
        return {"QueryResponse": {entity: pages.get(entity, [])}, "time": "now"}

    async def forbidden(*_a, **_k):
        raise AssertionError("finance reads must never POST")

    adapter._query = fake_query
    adapter._post = forbidden
    return adapter, seen


def test_qbo_open_bills_normalized_with_accounts_and_currency():
    adapter, seen = qbo({"Bill": [
        {"Id": "1", "TotalAmt": "100.00", "Balance": "60.00", "DueDate": "2026-12-25",
         "VendorRef": {"value": "V1", "name": "Acme Customs Broker"}, "CurrencyRef": {"value": "USD"},
         "Line": [{"AccountBasedExpenseLineDetail": {"AccountRef": {"name": "Brokerage Fees"}},
                   "Description": "Entry 123"}]},
        {"Id": "2", "TotalAmt": "50.00", "Balance": "0"},
    ]})
    bills = run(adapter.get_open_bills_read_only())
    assert len(bills) == 1
    assert bills[0]["balance"] == Decimal("60.00") and bills[0]["currency"] == "USD"
    assert bills[0]["line_accounts"] == ["Brokerage Fees"]
    assert all(sql.startswith("SELECT * FROM Bill") for sql in seen)


def test_qbo_bill_balance_above_total_fails_closed():
    adapter, _ = qbo({"Bill": [{"Id": "1", "TotalAmt": "10", "Balance": "20"}]})
    with pytest.raises(ValueError):
        run(adapter.get_open_bills_read_only())


def test_qbo_vendor_credit_bank_payments_memos_items_pos():
    adapter, seen = qbo({
        "VendorCredit": [{"Id": "9", "TotalAmt": "30", "Balance": "12.50", "VendorRef": {"value": "V1"}},
                         {"Id": "10", "TotalAmt": "5"}],
        "Account": [{"Id": "1", "Name": "Checking", "CurrentBalance": "-25.10", "Active": True},
                    {"Id": "2", "Name": "Old", "CurrentBalance": "5", "Active": False}],
        "Payment": [{"Id": "p", "TxnDate": "2026-12-01", "CustomerRef": {"value": "C1"},
                     "Line": [{"LinkedTxn": [{"TxnType": "Invoice", "TxnId": "I1"},
                                             {"TxnType": "CreditMemo", "TxnId": "M"}]}]}],
        "CreditMemo": [{"Id": "m", "TotalAmt": "20", "CustomerRef": {"value": "C1"},
                        "Line": [{"DetailType": "SalesItemLineDetail", "Amount": "20",
                                  "SalesItemLineDetail": {"ItemRef": {"value": "1"}, "Qty": 2}},
                                 {"DetailType": "SubTotalLineDetail", "Amount": "20"}]}],
        "Item": [{"Id": "1", "Name": "Rioja", "PurchaseCost": "6.5", "Type": "Inventory"},
                 {"Id": "2", "Name": "Kit", "PurchaseCost": 0, "Type": "NonInventory"},
                 {"Id": "3", "Name": "Wine", "Type": "Category"}],
        "PurchaseOrder": [{"Id": "po1", "POStatus": "Open", "TotalAmt": "700", "DueDate": "2027-01-10"},
                          {"Id": "po2", "POStatus": "Open", "TotalAmt": "70",
                           "LinkedTxn": [{"TxnType": "Bill", "TxnId": "B"}]},
                          {"Id": "po3", "POStatus": "Closed", "TotalAmt": "1"}],
    })
    credits = run(adapter.get_vendor_credits_read_only())
    assert credits[0]["balance"] == Decimal("12.50") and credits[1]["balance"] is None
    banks = run(adapter.get_bank_balances_read_only())
    assert banks == [{"id": "1", "name": "Checking", "balance": Decimal("-25.10"), "currency": None}]
    payments = run(adapter.get_customer_payments_read_only(date(2026, 1, 1), date(2026, 12, 21)))
    assert payments[0]["invoice_ids"] == ["I1"]
    memos = run(adapter.get_credit_memos_read_only(date(2026, 1, 1), date(2026, 12, 21)))
    assert memos[0]["line_items"] == [{"item_id": "1", "quantity": Decimal("2"), "amount": Decimal("20")}]
    items = run(adapter.get_item_costs_read_only())
    assert items["1"]["unit_cost"] == Decimal("6.5") and items["2"]["unit_cost"] is None and "3" not in items
    pos = run(adapter.get_open_purchase_orders_read_only())
    assert [(p["source_po_id"], p["billed"]) for p in pos] == [("po1", False), ("po2", True)]
    assert any("AccountType = 'Bank'" in sql for sql in seen)
    assert all(sql.startswith("SELECT") for sql in seen)


def qbd(pages: dict):
    adapter = QBDesktopAdapter("key", "user")
    seen = []

    async def fake_get(path, params=None):
        seen.append(path)
        return {"data": pages.get(path, []), "hasMore": False}

    async def forbidden(*_a, **_k):
        raise AssertionError("finance reads must never write")

    adapter._get = fake_get
    adapter._post = forbidden
    adapter._patch = forbidden
    return adapter, seen


def test_qbd_finance_reads():
    adapter, seen = qbd({
        "/quickbooks-desktop/bills": [
            {"id": "b1", "amountDue": "40.00", "vendor": {"id": "V", "fullName": "Ocean Freight"},
             "dueDate": "2026-12-30", "expenseLines": [{"account": {"fullName": "Freight In"}}]},
            {"id": "b2", "amountDue": "0"},
            {"id": "b3", "amountDue": "10000.00", "openAmount": "4000.00"},
            {"id": "b4", "amountDue": "10000.00", "openAmount": "25000.00", "linkedTransactions": [
                {"id": "x", "transactionType": "bill_payment_check", "amount": "-6000.00"}]}],
        "/quickbooks-desktop/vendor-credits": [{"id": "c", "openAmount": "3.00", "vendor": {"id": "V"}}],
        "/quickbooks-desktop/accounts": [{"id": "a", "fullName": "Bank", "accountType": "bank",
                                          "balance": "1000.00"}],
        "/quickbooks-desktop/receive-payments": [{"id": "p", "customer": {"id": "C"},
                                                  "transactionDate": "2026-12-01",
                                                  "appliedToTransactions": [{"transactionId": "I1"}]}],
        "/quickbooks-desktop/credit-memos": [{"id": "m", "totalAmount": "5", "customer": {"id": "C"},
                                              "lines": [{"item": {"id": "1"}, "quantity": 1, "amount": "5"}]}],
        "/quickbooks-desktop/inventory-items": [{"id": "1", "name": "Rioja", "purchaseCost": "6"}],
        "/quickbooks-desktop/purchase-orders": [{"id": "po", "totalAmount": "9", "expectedDate": "2027-01-01"},
                                                {"id": "po2", "totalAmount": "9", "isFullyReceived": True}],
    })
    bills = run(adapter.get_open_bills_read_only())
    assert [b["source_bill_id"] for b in bills] == ["b1", "b3", "b4"] and bills[0]["line_accounts"] == ["Freight In"]
    # $10,000 bills with $6,000 paid: $4,000 is owed, however QuickBooks reports it.
    assert [(b["total"], b["balance"]) for b in bills[1:]] == [(Decimal("10000.00"), Decimal("4000.00"))] * 2
    assert run(adapter.get_vendor_credits_read_only())[0]["balance"] == Decimal("3.00")
    assert run(adapter.get_bank_balances_read_only())[0]["balance"] == Decimal("1000.00")
    assert run(adapter.get_customer_payments_read_only(date(2026, 1, 1), date(2026, 12, 21)))[0]["invoice_ids"] == ["I1"]
    assert run(adapter.get_credit_memos_read_only(date(2026, 1, 1), date(2026, 12, 21)))[0]["total"] == Decimal("5")
    assert run(adapter.get_item_costs_read_only())["1"]["unit_cost"] == Decimal("6")
    assert [p["source_po_id"] for p in run(adapter.get_open_purchase_orders_read_only())] == ["po"]


def test_unified_adapter_reports_source_system_and_routes_reads():
    online = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
    online._qb, _ = qbo({"Account": [{"Id": "1", "Name": "Checking", "CurrentBalance": "1"}]})
    assert online.finance_source_system() == "quickbooks_online"
    assert run(online.get_bank_balances_read_only())[0]["name"] == "Checking"
    desktop = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
    desktop._qb, _ = qbd({})
    assert desktop.finance_source_system() == "quickbooks_desktop"
    none = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
    none._qb = None
    with pytest.raises(RuntimeError):
        none.finance_source_system()
    with pytest.raises(RuntimeError):
        run(none.get_open_bills_read_only())
