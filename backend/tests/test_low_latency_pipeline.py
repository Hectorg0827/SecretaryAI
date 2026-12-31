"""Regression tests for low-latency Lola Chat & Lion BI data loading paths."""
from __future__ import annotations

import asyncio
import time
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api import chat, deps
from app.connectors.gmail_connector import GmailConnector
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.utils.encryption import encrypt


@pytest.mark.asyncio
async def test_chat_general_question_fetches_quickbooks_sources_concurrently():
    """Customers, invoices, net sales, and inventory must run in parallel, not one by one."""
    async def slow_customers():
        await asyncio.sleep(0.08)
        return [SimpleNamespace(qb_id="c1", name="Acme Spirits", balance=Decimal("100"))]

    async def slow_invoices(_days):
        await asyncio.sleep(0.08)
        return [
            SimpleNamespace(
                qb_id="INV-1", customer_id="c1", customer_name="Acme Spirits",
                date=date.today(), total=Decimal("250"), status="open", line_items=[],
            )
        ]

    async def slow_sales_docs(_d1, _d2):
        await asyncio.sleep(0.08)
        return ([], [], [])

    async def slow_inventory():
        await asyncio.sleep(0.08)
        return [{"qb_id": "i1", "product_name": "Agave Blanco", "total_qty": 24, "weekly_sell_rate_observed": False}]

    class _FakeAdapter:
        async def get_all_customers(self):
            return await slow_customers()

        async def get_invoice_summaries_last_n_days(self, days: int):
            return await slow_invoices(days)

        async def get_sales_documents_between(self, d1, d2):
            return await slow_sales_docs(d1, d2)

        async def get_inventory_merged(self):
            return await slow_inventory()

    adapter = _FakeAdapter()
    started = time.monotonic()
    result = await chat._fetch_data_for_intent("general_question", "Give me a full business status", adapter)
    elapsed = time.monotonic() - started

    # Sequential execution would take >= 0.32s; parallel execution completes well under 0.24s.
    assert elapsed < 0.24
    assert len(result["accounts"]) == 1
    assert len(result["inventory"]) == 1


def test_get_adapter_defers_google_oauth_refresh_and_enables_qbo_recent_reads():
    """Non-email requests must never block on Google OAuth refresh during get_adapter."""
    secret = "test-only-secret-key-for-low-latency"
    fake_settings = SimpleNamespace(
        secret_key=secret,
        google_client_id="g-client",
        google_client_secret="g-secret",
        intuit_client_id="qbo-client",
        intuit_client_secret="qbo-secret",
        conductor_api_key="",
        ms_client_id="",
        ms_client_secret="",
    )
    company_row = {
        "id": "co-fast",
        "qb_type": "online",
        "qbo_realm_id": "realm-fast",
        "qbo_access_token": encrypt("qbo-access", secret),
        "qbo_refresh_token": encrypt("qbo-refresh", secret),
        "google_access_token": encrypt("google-access", secret),
        "google_refresh_token": encrypt("google-refresh", secret),
    }
    db = MagicMock()
    with patch.object(deps, "get_settings", return_value=fake_settings), \
         patch.object(deps, "_load_company", return_value=company_row), \
         patch("app.auth.oauth.refresh_google_token_if_needed") as google_refresh:
        adapter = deps.get_adapter(user={"company_id": "co-fast"}, db=db)
        google_refresh.assert_not_called()
        assert adapter.recent_reads_on is True


def test_gmail_connector_refreshes_token_lazily_on_first_service_build():
    """When Gmail is actually invoked, lazy token refresh runs and persists once."""
    persisted: list[str] = []
    creds = {
        "token": "old-access",
        "refresh_token": "refresh-tok",
        "client_id": "cid",
        "client_secret": "csec",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    connector = GmailConnector(credentials=creds, on_token_refresh=persisted.append)
    with patch(
        "app.auth.oauth.refresh_google_token_if_needed",
        return_value=({**creds, "token": "new-access"}, True),
    ) as refresh_fn, patch("app.connectors.gmail_connector.credentials_from", return_value="fake-creds"), \
         patch("googleapiclient.discovery.build", return_value="gmail-svc"):
        assert connector._get_service() == "gmail-svc"
        assert connector._get_service() == "gmail-svc"  # cached on instance
    refresh_fn.assert_called_once()
    assert persisted == ["new-access"]


@pytest.mark.asyncio
async def test_unified_adapter_caches_unread_count_and_evicts_on_mark_read():
    """Unread inbox badge uses tenant-scoped short Redis TTL and invalidates on mark_email_read."""
    store: dict[str, str] = {}

    class FakeRedis:
        def get(self, key: str):
            return store.get(key)

        def setex(self, key: str, _ttl: int, val: str):
            store[key] = val
            return True

        def delete(self, key: str):
            store.pop(key, None)
            return 1

    adapter = UnifiedDataAdapter({"id": "co-mail", "_qbo_only": True})
    adapter._gmail = SimpleNamespace(
        count_emails=AsyncMock(side_effect=[7, 6]),
        mark_as_read=AsyncMock(),
    )

    with patch("redis.from_url", return_value=FakeRedis()):
        assert await adapter.count_emails("is:unread", 50) == 7
        assert await adapter.count_emails("is:unread", 50) == 7  # served from Redis cache
        assert adapter._gmail.count_emails.await_count == 1

        await adapter.mark_email_read("msg-1")
        assert await adapter.count_emails("is:unread", 50) == 6  # refreshed after eviction
        assert adapter._gmail.count_emails.await_count == 2
