"""Lola finishes what she starts: retries, missing QuickBooks, full answers, saved drafts, Spanish."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.ai import draft_tools, secretary
from app.api import chat
from app.api.sales_ops.lola import is_order_status_question, is_own_scope_question
from test_lola_conversation_contract import ConversationDB

OWNER = {"sub": "alice", "company_id": "company-a", "role": "owner"}


async def _ask(db, conversation_id=None, *, answer="Hello", fail=False, adapter=None, intent="general_question", user=OWNER):
    seen = {}

    async def stream(message, history, data_summary, company_context, _config):
        seen.update(summary=data_summary, context=company_context, history=history)
        yield answer
        if fail:
            raise RuntimeError("provider dropped")

    with patch.object(chat, "classify_intent", new=AsyncMock(return_value=intent)), \
         patch.object(chat, "load_recent_summaries", return_value=""), patch.object(chat, "load_account_memory", return_value=""), \
         patch("app.ai.veteran_intelligence.enrich_cross_department_context", new=AsyncMock(return_value="")), \
         patch.object(chat, "stream_chat", side_effect=stream):
        response = await chat.send_message(chat.ChatRequest(message="Hola", conversation_id=conversation_id),
                                           user=user, adapter=adapter or SimpleNamespace(_qb=None), db=db)
        events = []
        try:
            async for part in response.body_iterator:
                events.append(json.loads(part.removeprefix("data: ")))
        except RuntimeError:
            pass
    return events, seen


class DB(ConversationDB):
    def table(self, name):
        return super().table(name) if name.startswith("conversation") else MagicMock()


@pytest.mark.asyncio
async def test_a_failed_first_answer_can_be_retried():
    db = DB()
    events, _ = await _ask(db, fail=True)
    conversation = events[0]["conversation_id"]
    listed = await chat.list_conversations(limit=50, offset=0, user=OWNER, db=db)
    assert listed["conversations"] == []            # nothing to open yet
    events, _ = await _ask(db, conversation)
    assert events[-1]["done"] is True
    assert [m["content"] for m in db.rows[0]["messages"]] == ["Hola", "Hello"]
    with pytest.raises(HTTPException):              # still private
        await _ask(db, conversation, user={**OWNER, "sub": "bob"})


@pytest.mark.asyncio
async def test_lola_talks_without_quickbooks_and_knows_the_date():
    events, seen = await _ask(DB())
    assert events[-1]["done"] is True
    assert "QuickBooks is not connected yet" in seen["summary"] and "Never invent" in seen["summary"]
    assert seen["context"]["today"] and seen["context"]["company_name"]


@pytest.mark.asyncio
@pytest.mark.parametrize("intent,word", [("compliance_check", "compliance"), ("customs_status", "logistics")])
async def test_a_part_that_is_switched_off_is_explained(intent, word):
    off = SimpleNamespace(compliance_enabled=False, logistics_enabled=False)
    with patch.object(chat, "get_settings", return_value=off):
        _, seen = await _ask(DB(), intent=intent)
    assert word in seen["summary"] and "not switched on" in seen["summary"]


@pytest.mark.asyncio
async def test_who_owes_me_money_reads_quickbooks_when_the_snapshot_is_old():
    old = HTTPException(status_code=503, detail="stale")
    runtime = MagicMock(authorized_tool_names=lambda: ["inspect_ar_aging_and_collections"],
                        execute=AsyncMock(return_value="Bodega owes $900"))
    with patch.object(chat, "_verified_finance_chat_context", side_effect=old), \
         patch("app.ai.veteran_intelligence.VeteranToolRuntime", return_value=runtime):
        assert "Bodega owes $900" in await chat._finance_chat_context(OWNER, SimpleNamespace(_qb=object()), MagicMock())
        with pytest.raises(HTTPException) as error:
            await chat._finance_chat_context(OWNER, SimpleNamespace(_qb=None), MagicMock())
    assert error.value.status_code == 503


@pytest.mark.parametrize("text", ["¿Cómo van mis cuentas?", "Muéstrame mis ventas de este mes", "mis clientes", "How are my accounts?"])
def test_rep_questions_work_in_both_languages(text):
    assert is_own_scope_question(text)


@pytest.mark.parametrize("text", ["¿Dónde está mi pedido?", "estado del pedido 123", "¿Cuándo llega la orden de Bodega?", "Where is my order?"])
def test_order_questions_work_in_both_languages(text):
    assert is_order_status_question(text)


def test_company_wide_questions_are_still_not_a_reps_own():
    assert not is_own_scope_question("¿Cuánto vendió la empresa?") and not is_own_scope_question("total de ventas de todos")


class _Stream:
    def __init__(self, texts, stop, content=()):
        self.text_stream = self._gen(texts)
        self.final = SimpleNamespace(stop_reason=stop, content=list(content))

    async def _gen(self, texts):
        for text in texts:
            yield text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def get_final_message(self):
        return self.final


async def _stream(streams, language="English"):
    calls = []

    def start(**kwargs):
        calls.append(kwargs)
        return streams[len(calls) - 1]

    runtime = MagicMock(tool_schemas=lambda: [{"name": "look"}], execute=AsyncMock(return_value="data"))
    client = MagicMock()
    client.messages.stream = start
    with patch.object(secretary, "_client", client):
        text = "".join([c async for c in secretary.stream_chat("q", [], "", {"preferred_language": language}, tool_runtime=runtime)])
    return text, calls


@pytest.mark.asyncio
async def test_the_last_round_must_answer_instead_of_looking_further():
    look = SimpleNamespace(type="tool_use", name="look", input={}, id="t")
    rounds = [_Stream([], "tool_use", [look]) for _ in range(secretary.MAX_TOOL_ROUNDS)] + [_Stream(["Final"], "end_turn")]
    text, calls = await _stream(rounds)
    assert text == "Final"
    assert calls[-1]["tool_choice"] == {"type": "none"} and all("tool_choice" not in c for c in calls[:-1])


@pytest.mark.asyncio
async def test_long_and_empty_answers_say_so():
    assert "continúa" in (await _stream([_Stream(["Largo"], "max_tokens")], "Spanish"))[0]
    assert "could not finish" in (await _stream([_Stream([], "end_turn")]))[0]


class Saver:
    saved: list = []

    def __init__(self, _db):
        pass

    async def process(self, action, payload, company, person):
        Saver.saved.append((action, payload, company, person))
        return {"draft_id": "d1"}


async def _items():
    return [{"product_name": "Rioja Red", "sku": "R1", "qb_id": "1"}, {"product_name": "Rioja White", "sku": "R2", "qb_id": "2"}]


@pytest.mark.asyncio
async def test_drafts_are_saved_for_approval_and_never_claimed_when_not():
    Saver.saved = []
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [{"name": "Lion"}]
    with patch("app.actions.engine.ActionEngine", Saver):
        run = lambda tool, **p: draft_tools.execute(tool, p, user=OWNER, db=db, inventory=_items)  # noqa: E731
        assert "NOT SENT" in await run(draft_tools.EMAIL, to="a@b.co", subject="Hi", body="Hello")
        order = await run(draft_tools.ORDER, product="rioja red", quantity=5)
        assert "SAVED FOR APPROVAL" in order and "recipient address" in order
        assert "Several products" in await run(draft_tools.ORDER, product="rioja")
        assert "NOT SAVED" in await run(draft_tools.ORDER, product="gin")
        assert "NOT SAVED" in await run(draft_tools.EMAIL, to="a@b.co, c@d.co", subject="Hi", body="x")
    assert [(a, c, p) for a, _, c, p in Saver.saved] == [("email_reply", "company-a", "alice"), ("purchase_order", "company-a", "alice")]
    assert Saver.saved[1][1]["qty"] == 5 and "Lion" in Saver.saved[1][1]["body"]


def test_only_people_who_may_draft_get_the_tools():
    assert set(draft_tools.authorized("owner", object())) == {draft_tools.EMAIL, draft_tools.ORDER}
    assert draft_tools.authorized("viewer", object()) == [] == draft_tools.authorized("sales_rep", object())
