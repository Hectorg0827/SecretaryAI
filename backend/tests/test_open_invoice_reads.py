"""Money owed and the cash forecast read only what they need, and give the same answer as reading everything."""
import asyncio
import re
from datetime import date, timedelta

import pytest

from app.api import finance_planning as planning
from app.connectors import unified_adapter
from app.connectors.qb_online import BILL_BACK_MARK, QBOnlineAdapter
from app.connectors.unified_adapter import UnifiedDataAdapter

TODAY = date(2026, 12, 31)


def invoice(n, days_ago, balance, *, customer="1", note="", due=30, total=100):
    day = TODAY - timedelta(days=days_ago)
    return {"Id": str(n), "DocNumber": str(n), "TxnDate": day.isoformat(), "DueDate": (day + timedelta(days=due)).isoformat(),
            "TotalAmt": total, "Balance": balance, "CustomerRef": {"value": customer, "name": f"Store {customer}"},
            "CurrencyRef": {"value": "USD"}, "PrivateNote": note, "Line": []}


INVOICES = [
    invoice(1, 2000, 40), invoice(2, 100, 60, customer="2"), invoice(3, 5, 100),      # unpaid: very old, late, not due
    invoice(4, 50, 0), invoice(5, 500, 0), invoice(6, 3000, 0),                        # paid: recent, older, very old
    invoice(7, 90, 75, customer="2", note=f"{BILL_BACK_MARK} 7"), invoice(8, -10, 55), # supplier bill back, future date
]
PAYMENTS = [{"Id": str(90 + n), "TxnDate": (TODAY - timedelta(days=20 + n)).isoformat(), "TotalAmt": 100, "CustomerRef": {"value": "1"},
             "Line": [{"Amount": 100, "LinkedTxn": [{"TxnId": str(n), "TxnType": "Invoice"}]}]} for n in (4, 5, 6)]


class Books(QBOnlineAdapter):
    """QuickBooks Online with these records, understanding the few filters used here."""
    def __init__(self):
        self.asked = []

    async def _query_all(self, entity, where="", *, record_limit=None):
        self.asked.append((entity, where))
        rows = {"Invoice": INVOICES, "Payment": PAYMENTS, "Customer": [
            {"Id": k, "DisplayName": f"Store {k}", "Balance": 0, "Active": True} for k in ("1", "2")],
            "Account": [{"Id": "9", "Name": "Bank", "AccountType": "Bank", "CurrentBalance": 1000, "Active": True}]}.get(entity, [])
        span = re.fullmatch(r"TxnDate >= '(.+?)' AND TxnDate <= '(.+?)'", where)
        ids = re.fullmatch(r"Id IN \((.+)\)", where)
        if span:
            return [r for r in rows if span[1] <= r["TxnDate"] <= span[2]]
        if ids:
            return [r for r in rows if f"'{r['Id']}'" in ids[1].split(",")]
        if where == "Balance > '0'":
            return [r for r in rows if r["Balance"] > 0]
        return list(rows)


def adapter(together=False):
    books = object.__new__(UnifiedDataAdapter)
    books._qb, books._config, books.recent_reads_on = Books(), {"id": "c"}, together
    return books


async def everything(self, *_args):
    """How it was read before: every invoice since 1990."""
    return await self._qb.get_invoice_summaries(date(1990, 1, 1), TODAY)


def plain(value):
    """Without the moment of reading, which always differs."""
    return re.sub(r"\d{4}-\d\d-\d\dT[0-9:.+]+|datetime\.datetime\(.*?\)+", "", repr(value))


@pytest.mark.asyncio
@pytest.mark.parametrize("together", [False, True])
async def test_money_owed_is_the_same_as_reading_every_invoice(monkeypatch, together):
    books = adapter(together)
    fast = await planning.compute_collections(books, tenant_id="t", currency="USD", today=TODAY)
    assert ("Invoice", "Balance > '0'") in books._qb.asked and not any("1990" in w for _, w in books._qb.asked)
    monkeypatch.setattr(UnifiedDataAdapter, "get_open_customer_invoices", everything)
    full = await planning.compute_collections(adapter(), tenant_id="t", currency="USD", today=TODAY)
    assert plain(fast) == plain(full)
    assert fast["result"]["totals"]["total_overdue"] == 100  # 40 + 60: no bill back, no paid invoice


@pytest.mark.asyncio
@pytest.mark.parametrize("together", [False, True])
async def test_the_cash_forecast_is_the_same_as_reading_every_invoice(monkeypatch, together):
    books = adapter(together)
    fast = await planning.compute_cash_forecast(books, currency="USD", threshold=None, today=TODAY)
    assert ("Invoice", "Id IN ('5','6')") in books._qb.asked    # only the two that were paid late enough to be missing

    async def known(_self, _ids, invoices, *_a):
        return invoices
    monkeypatch.setattr(UnifiedDataAdapter, "get_open_customer_invoices", everything)
    monkeypatch.setattr(UnifiedDataAdapter, "get_invoices_for_payments", known)
    full = await planning.compute_cash_forecast(adapter(), currency="USD", threshold=None, today=TODAY)
    assert plain(fast) == plain(full) and fast["weeks"]


@pytest.mark.asyncio
async def test_reads_go_together_only_where_the_connection_limits_them():
    running = most = 0

    async def read():
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.001)
        running -= 1
        return running
    await unified_adapter.side_by_side(adapter(False), read, read, read)
    assert most == 1
    await unified_adapter.side_by_side(adapter(True), read, read, read)
    assert most == 3
