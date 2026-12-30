"""Sales rep names live in custom fields QuickBooks only returns when asked."""
from datetime import date

import httpx
import pytest

from app.connectors.qb_online import QBOnlineAdapter

FIELD = "enhancedAllCustomFields"
INVOICE = {"Id": "1", "DocNumber": "13091", "TxnDate": "2026-10-02", "TotalAmt": 175, "Balance": 0,
           "CustomerRef": {"value": "7", "name": "Bergen Crown"},
           "Line": [{"Id": "1", "DetailType": "SalesItemLineDetail", "Amount": 175,
                     "SalesItemLineDetail": {"ItemRef": {"value": "2", "name": "Lager"}, "Qty": 7, "UnitPrice": 25}}]}
REP = {"CustomField": [{"DefinitionId": "1000000001", "Name": "Sales Rep", "Type": "StringType",
                        "StringValue": "Nick Tarrant"}]}


@pytest.fixture
def quickbooks(monkeypatch):
    """A made-up QuickBooks; ``refuse`` is the status it gives to the custom field option."""
    asked, refuse, real = [], {}, httpx.AsyncClient

    def answer(request):
        params = dict(request.url.params)
        asked.append(params)
        if "include" in params and refuse.get("status"):
            return httpx.Response(refuse["status"], json={})
        if refuse.get("always"):
            return httpx.Response(refuse["always"], json={})
        entity = params["query"].split()[3]
        rows = [{**INVOICE, **(REP if "include" in params else {})}] if entity == "Invoice" else []
        return httpx.Response(200, json={"QueryResponse": {entity: rows}, "time": "t"})
    monkeypatch.setattr("app.connectors.qb_online.httpx.AsyncClient",
                        lambda **k: real(transport=httpx.MockTransport(answer), **k))
    return QBOnlineAdapter("i", "s", "a", "r", "realm"), asked, refuse


DAYS = date(2026, 10, 1), date(2026, 10, 31)


@pytest.mark.asyncio
async def test_the_rep_on_an_invoice_is_read(quickbooks):
    qb, asked, _ = quickbooks
    assert (await qb.get_invoices(*DAYS))[0].sales_rep == "Nick Tarrant"
    assert asked[0]["include"] == FIELD


@pytest.mark.asyncio
async def test_only_sales_and_purchase_orders_ask_for_custom_fields(quickbooks):
    qb, asked, _ = quickbooks
    for entity in ("SalesReceipt", "CreditMemo", "RefundReceipt", "PurchaseOrder", "Customer", "Item", "Bill"):
        await qb._query_all(entity)
    assert ["include" in a for a in asked] == [True] * 4 + [False] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 403])
async def test_sales_still_load_when_the_option_is_refused(quickbooks, status):
    qb, asked, refuse = quickbooks
    refuse["status"] = status
    assert (await qb.get_invoices(*DAYS))[0].sales_rep is None
    await qb.get_invoices(*DAYS)
    assert ["include" in a for a in asked] == [True, False, False]  # refused once, not asked again


@pytest.mark.asyncio
async def test_a_real_error_is_still_an_error(quickbooks):
    qb, asked, refuse = quickbooks
    refuse["status"] = refuse["always"] = 400
    with pytest.raises(httpx.HTTPStatusError):
        await qb.get_invoices(*DAYS)
    assert qb._custom_fields_refused is False


@pytest.mark.asyncio
async def test_the_sales_report_counts_the_field_as_set_up_once_a_rep_is_read(quickbooks):
    from app.connectors.unified_adapter import UnifiedDataAdapter
    adapter = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
    adapter._qb = quickbooks[0]
    found = await adapter.get_sales_report_inputs(current=DAYS, prior=(date(2025, 10, 1), date(2025, 10, 31)))
    assert found["rep_field"] == "configured"
