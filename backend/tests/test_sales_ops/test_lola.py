"""Lola: reps can ask about their own accounts/orders; nothing wider leaks."""
from __future__ import annotations

import json
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.sales_ops import lola

from .fakes import FakeAdapter, FakeDB
from .test_api import BASE, INVOICES

REP = {"sub": "user-sales_rep", "company_id": "tenant-a", "role": "sales_rep"}
OWNER = {"sub": "user-owner", "company_id": "tenant-a", "role": "owner"}
ORDERS = [
    {"company_id": "tenant-a", "id": "o1", "account_name": "Bar Mine", "status": "scheduled",
     "delivery_date": "2026-12-24", "assigned_rep_id": "user-sales_rep", "lines": []},
    {"company_id": "tenant-a", "id": "o2", "account_name": "Other Pub", "status": "on_hold",
     "assigned_rep_id": "rep-2", "lines": []},
]


def test_cues():
    assert lola.is_own_scope_question("How are my accounts doing?")
    assert lola.is_own_scope_question("Where is the order for Bar Mine?")
    assert not lola.is_own_scope_question("What is our company-wide revenue?")
    assert lola.is_order_status_question("where's my order")
    assert not lola.is_order_status_question("show my accounts")


@pytest.mark.asyncio
async def test_rep_context_contains_only_own_accounts_and_orders():
    db = FakeDB({**BASE, "order_queue": ORDERS})
    adapter = FakeAdapter(invoices=INVOICES, items={"i1": {"brand": "Vino"}, "i2": {"brand": "Hops"}})
    ctx = await lola.rep_scoped_chat_context(REP, adapter, db, "Where is my order for Other Pub and Bar Mine?")
    payload = json.loads(ctx.split("[Your accounts]\n", 1)[1].split("\n\n", 1)[0])
    assert [a["account"] for a in payload["top_accounts_last_90_days"]] == ["c1"]
    assert "Bar Mine" in ctx and "scheduled" in ctx
    assert "Other Pub" not in ctx.split("[Order queue", 1)[1]


@pytest.mark.asyncio
async def test_rep_context_reports_outage_without_numbers():
    db = FakeDB({**BASE, "order_queue": ORDERS}, fail={"order_queue"})
    adapter = FakeAdapter(fail={"sales"})
    ctx = await lola.rep_scoped_chat_context(REP, adapter, db, "where is my order for Bar Mine")
    assert "unavailable" in ctx.lower() and "do not guess" in ctx


def test_owner_order_status_sees_all():
    db = FakeDB({"order_queue": ORDERS})
    ctx = lola.order_status_chat_context(OWNER, db, "where is the order for other pub")
    assert "on hold" in ctx


@pytest.mark.asyncio
async def test_chat_rep_own_accounts_question_is_allowed_and_scoped():
    from app.api.chat import ChatRequest, send_message
    db = FakeDB()

    async def fake_stream(_msg, _hist, data_summary, _ctx, _industry_config=None):
        yield data_summary

    with patch("app.api.chat.classify_intent", new=AsyncMock(return_value="sales_report")), \
         patch("app.api.chat._fetch_data_for_intent", new=AsyncMock()) as company_fetch, \
         patch("app.api.sales_ops.lola.rep_scoped_chat_context",
               new=AsyncMock(return_value="[Your accounts] scoped")) as scoped, \
         patch("app.api.chat.stream_chat", side_effect=fake_stream), \
         patch("app.api.chat.detect_action_in_response", return_value=None):
        response = await send_message(ChatRequest(message="How are my accounts doing?"),
                                      user=REP, adapter=None, db=db)
        body = "".join(str(p) for p in [part async for part in response.body_iterator])
    assert "scoped" in body
    company_fetch.assert_not_awaited()
    scoped.assert_awaited_once()


@pytest.mark.asyncio
async def test_chat_rep_company_wide_question_still_refused():
    from app.api.chat import ChatRequest, send_message
    with patch("app.api.chat.classify_intent", new=AsyncMock(return_value="sales_report")):
        with pytest.raises(HTTPException) as exc:
            await send_message(ChatRequest(message="Show revenue for every rep"), user=REP,
                               adapter=None, db=FakeDB())
    assert exc.value.status_code == 403
