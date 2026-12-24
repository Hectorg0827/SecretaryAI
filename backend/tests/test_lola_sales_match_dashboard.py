"""Lola's sales figure is the dashboard's figure, and the Inbox shows real emails."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.ai.data_summarizer import build_query_context
from app.api.chat import _fetch_data_for_intent


class Books:
    async def get_all_customers(self):
        return []

    async def get_invoices(self, *_args, **_kwargs):
        return []

    get_orders_last_n_days = get_invoice_summaries = get_invoices

    async def get_sales_documents_between(self, start, end):
        row = {"date": date.today().isoformat(), "customer_id": "1", "customer_name": "Ana's Store"}
        return ([{**row, "qb_id": "i1", "total": "108.00", "tax": "8.00"}],
                [{**row, "qb_id": "r1", "total": "50.00"}],
                [{**row, "qb_id": "c1", "total": "30.00"}])


@pytest.mark.asyncio
async def test_lola_counts_receipts_and_returns_like_the_dashboard():
    data = await _fetch_data_for_intent("sales_report", "how are sales?", Books())
    assert data["sales_summary"]["net_sales"] == 120.0
    assert data["sales_summary"]["net_order_count"] == 2
    assert "$120" in build_query_context("sales_report", data)


@pytest.mark.asyncio
async def test_the_inbox_lists_mail_the_email_page_sorted():
    from app.api.inbox import get_inbox_feed

    asked = []

    class Query:
        def __init__(self, table):
            self.table = table

        def __getattr__(self, _name):
            return lambda *a, **k: self

        def execute(self):
            rows = [{"id": "t1", "from_name": "Bodega X", "subject": "Order", "priority": "high",
                     "created_at": "2026-12-24T10:00:00+00:00", "reviewed_at": None}]
            return SimpleNamespace(data=rows if self.table == "email_triage" else [])

    class DB:
        def table(self, name):
            asked.append(name)
            return Query(name)

    with patch("supabase.create_client", lambda *_: DB()):
        feed = await get_inbox_feed(filter_type="email", limit=50, user={"company_id": "c", "sub": "u", "role": "owner"})
    assert "emails" not in asked  # that table never existed
    assert [(i.id, i.title, i.is_read) for i in feed.items] == [("email:t1", "Bodega X", False)]
