"""The AI switchboard: one way out to AI companies, exact cost, monthly limit."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai import usage
from app.ai.model_prices import TokenUsage, cost_micro_usd
from app.ai.switchboard import Switchboard, UnsupportedModel
from app.ai.usage import AISpendingLimitReached, ai_company

COMPANY = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
SONNET = "claude-sonnet-4-6"
APP = Path(__file__).resolve().parents[1] / "app"


class FakeDb:
    def __init__(self, spend=None, fail=False):
        self.spend, self.fail, self.saved, self.reads = spend or {}, fail, [], 0

    def rpc(self, name, params):
        if self.fail:
            raise RuntimeError("database down")
        if name == "record_ai_usage":
            self.saved.append(params)
            data = None
        else:
            self.reads += 1
            data = self.spend.get(params["p_company_id"], {"spent_micro_usd": 0, "monthly_limit_usd": None})
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=data))


@pytest.fixture
def track(monkeypatch):
    def start(db, limit="200"):
        # Records still being saved for the test before would otherwise land in this test's database.
        usage._pool().submit(lambda: None).result(5)
        settings = SimpleNamespace(ai_usage_tracking_enabled=True, ai_monthly_limit_usd=Decimal(limit),
                                   anthropic_api_key="test-x")
        monkeypatch.setattr(usage, "get_settings", lambda: settings)
        monkeypatch.setattr(usage, "_db", db)
        monkeypatch.setattr(usage, "_spend_cache", {})
        return db
    return start


def saved(db):
    usage._pool().submit(lambda: None).result(5)  # wait for the background thread
    return db.saved


def reply(inp=1000, out=200):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=inp, output_tokens=out,
                                                 cache_creation_input_tokens=0, cache_read_input_tokens=0))


def fake_ai(**kw):
    client = MagicMock()
    client.messages.create = AsyncMock(return_value=reply(), **kw)
    return client


# ─── One way out ──────────────────────────────────────────────────────────────

def test_only_the_switchboard_talks_to_anthropic():
    offenders = [str(p.relative_to(APP)) for p in APP.rglob("*.py")
                 if p.name != "switchboard.py"
                 and re.search(r"^\s*(import anthropic|from anthropic)", p.read_text(encoding="utf-8"), re.M)]
    assert offenders == []


@pytest.mark.asyncio
async def test_unknown_ai_company_is_refused():
    with pytest.raises(UnsupportedModel):
        await Switchboard().messages.create(task="chat", model="someone-elses-model", messages=[])


# ─── Exact cost ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("model,tokens,expected", [
    (SONNET, TokenUsage(1000, 200), 6000),
    ("claude-haiku-4-5-20251001", TokenUsage(1000, 200), 2000),
    ("claude-haiku-4-5", TokenUsage(1, 0, 1, 1), 3),                      # 2.35 rounds up
    ("claude-sonnet-5-6", TokenUsage(1000, 200, 100, 1000), 4350),
    ("claude-haiku-5-5", TokenUsage(100_000, 0), 10_000),
    ("claude-haiku-5-5", TokenUsage(100_001, 0), 50_001),                 # long-prompt price
    ("claude-haiku-5-5", TokenUsage(1, 0, 0, 100_000), 5001),             # cached text counts too
])
def test_cost_is_exact(model, tokens, expected):
    assert cost_micro_usd(model, tokens) == expected


def test_unlisted_model_never_looks_cheap():
    assert cost_micro_usd("claude-new-9", TokenUsage(100, 100)) > cost_micro_usd("claude-opus-5-6", TokenUsage(100, 100))


# ─── Recording ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_call_is_passed_on_unchanged_and_its_cost_saved_to_the_right_company(track):
    db, client = track(FakeDb()), fake_ai()
    with patch("anthropic.AsyncAnthropic", return_value=client):
        out = await Switchboard(COMPANY).messages.create(task="chat", model=SONNET, max_tokens=5, messages=[{"role": "user"}])
        with ai_company(OTHER, "u2"):
            await Switchboard().messages.create(task="classify_intent", model=SONNET, max_tokens=5, messages=[])
    assert out.content[0].text == "ok"
    assert client.messages.create.await_args_list[0].kwargs == {
        "model": SONNET, "max_tokens": 5, "messages": [{"role": "user"}]}
    rows = saved(db)
    assert [(r["p_company_id"], r["p_user_id"], r["p_task"], r["p_cost_micro_usd"]) for r in rows] == [
        (COMPANY, None, "chat", 6000), (OTHER, "u2", "classify_intent", 6000)]
    # Numbers and names only: nothing a person wrote or read.
    assert set(rows[0]) == {"p_company_id", "p_user_id", "p_task", "p_provider", "p_model", "p_input_tokens", "p_output_tokens",
                            "p_cache_write_tokens", "p_cache_read_tokens", "p_cost_micro_usd"}


def fake_stream(chunks=("a", "b")):
    async def text():
        for c in chunks:
            yield c

    class Manager:
        async def __aenter__(self):
            return SimpleNamespace(text_stream=text(), current_message_snapshot=reply(),
                                   get_final_message=AsyncMock(return_value=reply()))

        async def __aexit__(self, *_):
            return None

    client = MagicMock()
    client.messages.stream = MagicMock(return_value=Manager())
    return client


@pytest.mark.asyncio
@pytest.mark.parametrize("leave_early", [False, True])
async def test_streamed_answer_is_recorded_once_even_when_the_chat_is_closed_early(track, leave_early):
    db = track(FakeDb())
    with patch("anthropic.AsyncAnthropic", return_value=fake_stream()):
        try:
            async with Switchboard(COMPANY).messages.stream(task="chat", model=SONNET, messages=[]) as stream:
                async for _ in stream.text_stream:
                    if leave_early:
                        raise GeneratorExit
        except GeneratorExit:
            pass
    assert [r["p_cost_micro_usd"] for r in saved(db)] == [6000]


@pytest.mark.asyncio
async def test_database_down_never_stops_lola(track):
    track(FakeDb(fail=True))
    with patch("anthropic.AsyncAnthropic", return_value=fake_ai()):
        out = await Switchboard(COMPANY).messages.create(task="chat", model=SONNET, messages=[])
    assert out.content[0].text == "ok"
    saved(FakeDb())


# ─── Monthly limit ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_limit_stops_only_the_company_that_reached_it(track):
    db = track(FakeDb({COMPANY: {"spent_micro_usd": 200_000_000, "monthly_limit_usd": None}}))
    client = fake_ai()
    with patch("anthropic.AsyncAnthropic", return_value=client):
        for _ in range(3):
            with pytest.raises(AISpendingLimitReached):
                await Switchboard(COMPANY).messages.create(task="chat", model=SONNET, messages=[])
        client.messages.create.assert_not_awaited()
        assert db.reads == 1  # remembered for a minute
        await Switchboard(OTHER).messages.create(task="chat", model=SONNET, messages=[])
        # Scheduled reports still go out.
        await Switchboard(COMPANY).messages.create(task="morning_briefing", model=SONNET, messages=[])
    assert client.messages.create.await_count == 2


@pytest.mark.asyncio
async def test_an_answer_that_has_started_is_finished_and_still_recorded(track):
    db = track(FakeDb({COMPANY: {"spent_micro_usd": 1, "monthly_limit_usd": "0"}}))
    with patch("anthropic.AsyncAnthropic", return_value=fake_ai()):
        with ai_company(COMPANY, limit_checked=True):
            await Switchboard().messages.create(task="chat", model=SONNET, messages=[])
        with ai_company(COMPANY), pytest.raises(AISpendingLimitReached):
            await Switchboard().messages.create(task="chat", model=SONNET, messages=[])
    assert len(saved(db)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("own,default,spent,blocked", [
    ("5.00", "200", 5_000_000, True), ("5.00", "200", 4_999_999, False),
    ("500.00", "200", 300_000_000, False), (None, "0", 999_000_000, False), ("0", "200", 0, True),
])
async def test_a_companys_own_limit_wins(track, own, default, spent, blocked):
    track(FakeDb({COMPANY: {"spent_micro_usd": spent, "monthly_limit_usd": own}}), limit=default)
    if blocked:
        with pytest.raises(AISpendingLimitReached):
            await usage.check_limit(COMPANY)
    else:
        await usage.check_limit(COMPANY)


# ─── What people see ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("language,word", [("English", "allowance"), ("Spanish", "cuota")])
def test_limit_message_is_plain_and_gives_no_id_for_an_unsaved_chat(language, word):
    from app.api.chat import _notice_events

    first, last = [json.loads(e[6:]) for e in _notice_events(None, language)]
    assert word in first["text"] and last == {"done": True}
    assert json.loads(list(_notice_events("c1", language))[0][6:])["conversation_id"] == "c1"


@pytest.mark.asyncio
async def test_chat_says_so_instead_of_failing_when_the_allowance_is_used_up():
    from app.api import chat

    user = {"company_id": COMPANY, "sub": "u1", "role": "owner", "preferred_language": "English"}
    request = chat.ChatRequest(message="How are sales?")
    with patch.object(chat, "classify_intent", AsyncMock(side_effect=AISpendingLimitReached())), \
         patch.object(chat, "_load_history", return_value=[]), patch.object(chat, "_industry_config", return_value={}):
        response = await chat.send_message(request, user=user, adapter=MagicMock(), db=MagicMock())
        body = "".join([part if isinstance(part, str) else part.decode() async for part in response.body_iterator])
    assert "allowance for this month is used up" in body and '"done": true' in body


@pytest.mark.parametrize("spent,percent", [(0, 0), (1, 1), (50, 50), (999, 99), (1000, 100), (5000, 100)])
def test_percent_shows_any_use_but_says_full_only_when_full(spent, percent):
    scaled = usage.Spend(spent, 100 if spent <= 100 else 1000)
    assert scaled.percent_used == percent


def test_default_limit_is_175_dollars():
    from app.config import Settings
    assert Settings.model_fields["ai_monthly_limit_usd"].default == Decimal("175")


@pytest.mark.asyncio
async def test_everyone_sees_a_meter_with_their_own_share_and_no_amounts(track):
    from app.api.settings import get_ai_meter

    track(FakeDb())
    db = MagicMock()
    db.rpc.return_value.execute.return_value.data = {"spent_micro_usd": 50_000_000, "monthly_limit_usd": None}
    mine = db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq
    mine.return_value.execute.return_value.data = [{"cost_micro_usd": 9_000_000}]
    out = await get_ai_meter(user={"company_id": COMPANY, "sub": "u1", "role": "viewer"}, db=db)
    mine.assert_called_once_with("user_id", "u1")
    assert out.pop("resets_on").endswith("-01")
    assert out == {"percent_used": 25, "your_percent": 5, "limit_reached": False}


def test_limited_roles_can_load_the_meter():
    from app.middleware.department_role_boundary import DEPARTMENT_ROLES, department_endpoint_allowed
    from app.middleware.finance_role_boundary import FINANCE_EMPLOYEE_ROLES, finance_endpoint_allowed

    path = "/api/settings/ai-meter"
    assert all(department_endpoint_allowed(r, "GET", path) for r in DEPARTMENT_ROLES)
    assert all(finance_endpoint_allowed(r, "GET", path) for r in FINANCE_EMPLOYEE_ROLES)


def usage_db():
    db = MagicMock()
    db.rpc.return_value.execute.return_value.data = {"spent_micro_usd": 50_000_000, "monthly_limit_usd": None}
    db.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value.data = [
        {"task": "chat", "model": "a", "calls": 2, "cost_micro_usd": 30_000_000},
        {"task": "chat", "model": "b", "calls": 1, "cost_micro_usd": 19_000_000},
        {"task": "classify_intent", "model": "a", "calls": 3, "cost_micro_usd": 1_000_000}]
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize("visible", [False, True])
async def test_owner_sees_share_used_and_dollars_only_when_listed(track, monkeypatch, visible):
    from app.api import admin

    track(FakeDb())
    monkeypatch.setattr("app.config.get_settings",
                        lambda: SimpleNamespace(ai_cost_visible_company_ids=COMPANY if visible else OTHER))
    db = usage_db()
    out = await admin.get_ai_usage(user={"role": "owner", "company_id": COMPANY}, db=db)
    assert (out["percent_used"], out["calls"], out["limit_reached"]) == (25, 6, False)
    assert [(e["task"], e["calls"]) for e in out["tasks"]] == [("chat", 3), ("classify_intent", 3)]
    assert ("usd" in json.dumps(out)) is visible
    if visible:
        assert (out["cost_usd"], out["limit_usd"], out["tasks"][0]["cost_usd"]) == ("50.0000", "200.0000", "49.0000")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["manager", "sales_rep", "viewer"])
async def test_only_the_owner_sees_ai_usage(role):
    from fastapi import HTTPException
    from app.api import admin

    with pytest.raises(HTTPException) as exc:
        await admin.get_ai_usage(user={"role": role, "company_id": COMPANY}, db=MagicMock())
    assert exc.value.status_code == 403
