"""Finance uses the home currency QuickBooks reports, and still asks when it is not certain."""
from unittest.mock import AsyncMock

import pytest

from app.ai.finance_tools import execute_finance_tool
from app.connectors.errors import QuickBooksNotConnected
from app.connectors.qb_online import QBOnlineAdapter
from app.connectors.unified_adapter import UnifiedDataAdapter
from test_finance_planning_api import BASE, FakeAdapter, FakeDB, auth, env  # noqa: F401


def _prefs(home="USD", multi=False):
    return {"QueryResponse": {"Preferences": [
        {"CurrencyPrefs": {"MultiCurrencyEnabled": multi, "HomeCurrency": {"value": home}}}]}}


@pytest.mark.asyncio
@pytest.mark.parametrize("response,expected", [
    (_prefs(), "USD"),
    (_prefs("EUR"), "EUR"),
    (_prefs(multi=True), None),      # amounts may be in several currencies
    (_prefs(multi=None), None),
    (_prefs(home=None), None),
    ({"QueryResponse": {"Preferences": [{}]}}, None),
    ({"QueryResponse": {}}, None),
    (None, None),
])
async def test_quickbooks_online_home_currency(response, expected):
    qbo = object.__new__(QBOnlineAdapter)
    qbo._query = AsyncMock(return_value=response)
    assert await qbo.get_home_currency_read_only() == expected


@pytest.mark.asyncio
async def test_unified_adapter_without_support_or_connection():
    unified = object.__new__(UnifiedDataAdapter)
    unified._qb = object()  # a connection that cannot say, such as Desktop
    assert await unified.get_home_currency_read_only() is None
    unified._qb = None
    with pytest.raises(QuickBooksNotConnected):
        await unified.get_home_currency_read_only()


def test_ap_shows_amounts_without_typing_a_currency(env):  # noqa: F811
    client, _, adapter = env
    adapter.get_home_currency_read_only = AsyncMock(return_value="USD")
    body = client.get(f"{BASE}/ap", headers=auth("owner")).json()
    assert (body["currency"], body["open_total"]) == ("USD", "400.00")


def test_a_typed_currency_wins_and_quickbooks_is_not_asked(env):  # noqa: F811
    client, _, adapter = env
    adapter.get_home_currency_read_only = AsyncMock(return_value="EUR")
    assert client.get(f"{BASE}/ap?currency=USD", headers=auth("owner")).json()["currency"] == "USD"
    adapter.get_home_currency_read_only.assert_not_awaited()


@pytest.mark.parametrize("reader", [
    AsyncMock(side_effect=ConnectionError("down")), AsyncMock(return_value=None), AsyncMock(return_value="usd"),
])
def test_still_asks_when_quickbooks_does_not_say(env, reader):  # noqa: F811
    client, _, adapter = env
    adapter.get_home_currency_read_only = reader
    body = client.get(f"{BASE}/ap", headers=auth("owner")).json()
    assert body["exceptions"] == ["currency_unverified"] and "bills" not in adapter.calls


def test_a_role_without_access_never_reaches_quickbooks(env):  # noqa: F811
    client, _, adapter = env
    adapter.get_home_currency_read_only = AsyncMock(return_value="USD")
    assert client.get(f"{BASE}/ap", headers=auth("ar_specialist")).status_code == 403
    adapter.get_home_currency_read_only.assert_not_awaited()


@pytest.mark.asyncio
async def test_lola_uses_the_quickbooks_currency():
    adapter = FakeAdapter()
    user = {"company_id": "tenant-a", "role": "owner"}
    text = await execute_finance_tool("inspect_accounts_payable", {}, user=user, adapter=adapter, db=FakeDB())
    assert text.startswith("[CURRENCY NOT CONFIRMED]")
    adapter.get_home_currency_read_only = AsyncMock(return_value="USD")
    text = await execute_finance_tool("inspect_accounts_payable", {}, user=user, adapter=adapter, db=FakeDB())
    assert "400.00" in text
