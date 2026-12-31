"""QuickBooks product reads and writes, with synthetic HTTP only."""
from decimal import Decimal as D
from unittest.mock import AsyncMock

import pytest

from app.connectors.qb_desktop import QBDesktopAdapter
from app.connectors.qb_online import QBOnlineAdapter
from app.pricing_desk.quickbooks_sync import ProductSyncError

ITEM = {"Id": "7", "Name": "Rum", "Sku": "R", "Type": "Inventory", "UnitPrice": 150, "PurchaseCost": 0, "Active": True, "SyncToken": "3", "Taxable": True,
        "IncomeAccountRef": {"value": "1"}, "ExpenseAccountRef": {"value": "2"}, "AssetAccountRef": {"value": "3"}}


def online():
    return QBOnlineAdapter("c", "s", "t", "r", "realm")


async def test_online_create_copies_the_usual_accounts_and_is_safe_to_retry():
    qb = online()
    qb._query_all = AsyncMock(return_value=[ITEM, {**ITEM, "Id": "8"}, {**ITEM, "Id": "9", "IncomeAccountRef": {"value": "99"}}])
    qb._post = AsyncMock(return_value={"Item": {**ITEM, "Id": "10", "Name": "Gin", "Sku": "G", "UnitPrice": 99.5}})
    made = await qb.create_product_item({"name": "Gin", "sku": "G", "price": "99.50"}, idempotency_key="abc")
    entity, payload = qb._post.await_args.args
    assert entity == "item" and qb._post.await_args.kwargs == {"request_id": "abc"}
    assert payload["IncomeAccountRef"] == {"value": "1"} and payload["QtyOnHand"] == 0
    assert made["id"] == "10" and made["price"] == D("99.5")


async def test_online_create_never_guesses_accounts():
    qb = online()
    qb._query_all, qb._post = AsyncMock(return_value=[]), AsyncMock()
    with pytest.raises(ProductSyncError):
        await qb.create_product_item({"name": "Gin", "sku": "G", "price": None}, idempotency_key="abc")
    qb._post.assert_not_awaited()


async def test_online_update_sends_every_other_field_back_unchanged():
    qb = online()
    qb._get_entity, qb._post = AsyncMock(return_value={"Item": dict(ITEM)}), AsyncMock(return_value={"Item": {**ITEM, "UnitPrice": 160}})
    await qb.update_product_item("7", {"price": "160.00"})
    assert qb._post.await_args.args[1] == {**ITEM, "UnitPrice": 160.0}
    with pytest.raises(ValueError):
        await qb.update_product_item("7/../bill", {"price": "1"})


async def test_online_request_id_is_sent_to_quickbooks(monkeypatch):
    import httpx
    seen = {}

    def answer(request):
        seen.update(url=str(request.url))
        return httpx.Response(200, json={"Item": ITEM})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    await online()._post("item", {}, request_id="abc")
    assert "requestid=abc" in seen["url"] and "minorversion=70" in seen["url"]


async def test_desktop_create_update_and_length_limit():
    qb = QBDesktopAdapter("key", "user")
    row = {"id": "80-1", "name": "Rum", "sku": "R", "salesPrice": "150.00", "purchaseCost": None, "isActive": True, "revisionNumber": "55",
           "incomeAccount": {"id": "i"}, "cogsAccount": {"id": "c"}, "assetAccount": {"id": "a"}}
    qb._paginate, qb._get, qb._post = AsyncMock(return_value=[row]), AsyncMock(return_value=row), AsyncMock(return_value=row)
    assert (await qb.get_product_items())[0]["price"] == D("150.00")
    await qb.create_product_item({"name": "Gin", "sku": "G", "price": "9.00"}, idempotency_key="k")
    assert qb._post.await_args.args[1] == {"name": "Gin", "incomeAccountId": "i", "cogsAccountId": "c", "assetAccountId": "a", "externalId": "k", "sku": "G", "salesPrice": "9.00"}
    await qb.update_product_item("80-1", {"price": "10.00"})
    assert qb._post.await_args.args == ("/quickbooks-desktop/inventory-items/80-1", {"revisionNumber": "55", "salesPrice": "10.00"})
    with pytest.raises(ProductSyncError, match="31 characters"):
        await qb.create_product_item({"name": "x" * 32, "sku": "G", "price": None}, idempotency_key="k")
