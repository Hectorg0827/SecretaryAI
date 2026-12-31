"""When Claude fails, OpenAI answers. OpenAI is simulated; nothing here goes online."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import httpx
import pytest

from app.ai import openai_backup, switchboard, usage
from app.ai.model_prices import TokenUsage, cost_micro_usd
from app.ai.secretary import stream_chat
from app.ai.switchboard import AIUnavailable, Switchboard

SONNET, HAIKU = "claude-sonnet-4-6", "claude-haiku-4-5-20251001"
ASK = {"max_tokens": 100, "messages": [{"role": "user", "content": "How are sales?"}]}
USAGE = {"input_tokens": 1000, "output_tokens": 50, "input_tokens_details": {"cached_tokens": 400}}
SECRET = "sk-very-secret"


def message(text):
    return {"type": "message", "id": "msg_1", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


def answer(*output, status="completed"):
    return {"status": status, "output": list(output), "usage": USAGE}


class OpenAI:
    """Replies in order. A reply is a finished answer, an HTTP error number or an exception."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request):
        body = json.loads(request.content)
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        self.requests.append(body)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx.Response(reply, json={"error": {"message": "How are sales? leaked"}})
        if not body.get("stream"):
            return httpx.Response(200, json=reply)
        texts = [p["text"] for item in reply["output"] if item["type"] == "message" for p in item["content"]]
        events = [{"type": "response.created"}]
        events += [{"type": "response.output_text.delta", "delta": piece} for t in texts for piece in (t[:3], t[3:])]
        events.append({"type": f"response.{reply['status']}", "response": reply})
        return httpx.Response(200, text="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events))


@pytest.fixture
def setup(monkeypatch):
    def start(openai, **overrides):
        settings = SimpleNamespace(**{**dict(
            anthropic_api_key="x", openai_api_key=SECRET, ai_backup_enabled=True, ai_backup_drill=False,
            ai_backup_small_model="gpt-6-luna", ai_backup_strong_model="gpt-6.2-sol", claude_model=SONNET), **overrides})
        monkeypatch.setattr(switchboard, "get_settings", lambda: settings)
        real = openai_backup.OpenAIBackup
        monkeypatch.setattr(switchboard, "OpenAIBackup", lambda key: real(key, httpx.MockTransport(openai)))
        monkeypatch.setattr(switchboard, "_resting_until", {})
        costs = []
        monkeypatch.setattr(usage, "record", lambda **row: costs.append(row))
        return costs
    return start


def http_error(status):
    request = httpx.Request("POST", "https://api.anthropic.com")
    kind = {400: anthropic.BadRequestError, 401: anthropic.AuthenticationError, 429: anthropic.RateLimitError}.get(
        status, anthropic.InternalServerError)
    return kind("How are sales?", response=httpx.Response(status, request=request), body=None)


def claude(error=None, text="From Claude"):
    client = MagicMock()
    reply = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn",
                            usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    client.messages.create = AsyncMock(side_effect=error, return_value=reply)
    return client


def claude_stream(*pieces, error=None, final=None, stall=False):
    class Manager:
        async def __aenter__(self):
            async def text():
                for piece in pieces:
                    yield piece
                if stall:
                    await asyncio.sleep(30)
                if error:
                    raise error
            return SimpleNamespace(text_stream=text(), get_final_message=AsyncMock(return_value=final),
                                   current_message_snapshot=SimpleNamespace(usage=SimpleNamespace(input_tokens=7, output_tokens=3)))

        async def __aexit__(self, *_):
            return None

    client = MagicMock()
    client.messages.stream = MagicMock(side_effect=lambda **_: Manager())
    return client


def using(client):
    return patch("anthropic.AsyncAnthropic", return_value=client)


# ─── Whole answers ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("error", [http_error(500), http_error(429), http_error(401), http_error(400),
                                   anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))])
async def test_openai_answers_when_claude_fails(setup, error, caplog):
    openai = OpenAI(answer(message("From OpenAI")))
    costs = setup(openai)
    with using(claude(error)):
        reply = await Switchboard("c1", "u1").messages.create(task="weekly_report", model=SONNET, system="Be Lola", **ASK)
    assert reply.content[0].text == "From OpenAI" and reply.stop_reason == "end_turn"
    sent = openai.requests[0]
    assert (sent["model"], sent["instructions"], sent["store"]) == ("gpt-6.2-sol", "Be Lola", False)
    assert sent["input"] == [{"role": "user", "content": "How are sales?"}]
    row, = costs
    assert (row["company_id"], row["user_id"], row["provider"], row["model"]) == ("c1", "u1", "openai", "gpt-6.2-sol")
    assert row["usage"] == TokenUsage(600, 50, 0, 400)
    assert "sales" not in caplog.text and SECRET not in caplog.text


@pytest.mark.asyncio
async def test_small_jobs_use_the_small_model_without_thinking(setup):
    openai = OpenAI(answer(message("sales_report")))
    setup(openai)
    with using(claude(http_error(500))):
        await Switchboard().messages.create(task="classify_intent", model=HAIKU, max_tokens=5, messages=ASK["messages"])
    sent = openai.requests[0]
    assert (sent["model"], sent["reasoning"], sent["max_output_tokens"]) == ("gpt-6-luna", {"effort": "none"}, 16)


@pytest.mark.asyncio
async def test_claude_is_used_when_it_works(setup):
    openai = OpenAI()
    costs = setup(openai)
    with using(claude()):
        reply = await Switchboard().messages.create(task="chat", model=SONNET, **ASK)
    assert reply.content[0].text == "From Claude" and openai.requests == [] and costs[0]["provider"] == "anthropic"


@pytest.mark.asyncio
async def test_a_slow_claude_is_not_waited_for(setup, monkeypatch):
    setup(OpenAI(answer(message("ok"))))
    monkeypatch.setitem(switchboard.QUICK_ANSWER_SECONDS, "classify_intent", 0.05)
    client = claude()

    async def slow(**_):
        await asyncio.sleep(30)
    client.messages.create = slow
    with using(client):
        reply = await Switchboard().messages.create(task="classify_intent", model=HAIKU, **ASK)
    assert reply.content[0].text == "ok"


@pytest.mark.asyncio
async def test_a_failing_claude_rests_then_is_tried_again(setup):
    openai = OpenAI(*[answer(message("ok"))] * 2)
    setup(openai)
    client = claude(http_error(500))
    with using(client):
        for _ in range(2):
            await Switchboard().messages.create(task="chat", model=SONNET, **ASK)
        assert client.messages.create.await_count == 1
        switchboard._resting_until["anthropic"] = 0
        client.messages.create.side_effect = None
        reply = await Switchboard().messages.create(task="chat", model=SONNET, **ASK)
    assert reply.content[0].text == "From Claude" and len(openai.requests) == 2


@pytest.mark.asyncio
async def test_a_refused_request_does_not_rest_claude(setup):
    setup(OpenAI(answer(message("ok"))))
    with using(claude(http_error(400))):
        await Switchboard().messages.create(task="chat", model=SONNET, **ASK)
    assert switchboard._resting_until == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [500, httpx.ConnectError("down"), answer(), answer(message("x"), status="failed")])
async def test_both_down_is_one_clear_error(setup, second):
    costs = setup(OpenAI(second))
    with using(claude(http_error(500))), pytest.raises(AIUnavailable):
        await Switchboard().messages.create(task="chat", model=SONNET, **ASK)
    assert costs == []


@pytest.mark.asyncio
@pytest.mark.parametrize("off", [{"openai_api_key": ""}, {"ai_backup_enabled": False}])
async def test_without_a_backup_everything_works_as_before(setup, off):
    openai = OpenAI()
    setup(openai, **off)
    with using(claude(http_error(500))), pytest.raises(anthropic.InternalServerError):
        await Switchboard().messages.create(task="chat", model=SONNET, **ASK)
    assert openai.requests == []


@pytest.mark.asyncio
async def test_screen_control_never_goes_to_openai(setup):
    openai = OpenAI()
    setup(openai, ai_backup_drill=True)
    with using(claude()):
        await Switchboard().messages.create(task="computer_use", model=SONNET, max_tokens=9, messages=ASK["messages"],
                                            tools=[{"type": "computer_20241022", "name": "computer"}])
    assert openai.requests == []


@pytest.mark.asyncio
async def test_practice_run_uses_only_openai(setup):
    setup(OpenAI(answer(message("drill"))), ai_backup_drill=True)
    client = claude()
    with using(client):
        reply = await Switchboard().messages.create(task="chat", model=SONNET, **ASK)
    assert reply.content[0].text == "drill"
    client.messages.create.assert_not_awaited()


# ─── Lola's live chat ─────────────────────────────────────────────────────────

THINKING = {"type": "reasoning", "id": "rs_1", "encrypted_content": "abc", "summary": []}
LOOKUP = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "find_stock", "arguments": '{"sku": "A"}'}


class Tools:
    def __init__(self):
        self.calls = []

    def tool_schemas(self):
        return [{"name": "find_stock", "description": "Stock", "input_schema": {"type": "object", "properties": {}}}]

    async def execute(self, name, arguments):
        self.calls.append((name, arguments))
        return "42 cases"


async def lola(client, tools=None):
    with patch("app.ai.secretary._client", Switchboard("c1")), using(client):
        return "".join([piece async for piece in stream_chat("Stock?", [], "", {}, tool_runtime=tools)])


@pytest.mark.asyncio
async def test_lola_looks_things_up_through_openai(setup):
    openai = OpenAI(answer(THINKING, message("Checking."), LOOKUP), answer(message("You have 42 cases.")))
    costs, tools = setup(openai), Tools()
    assert await lola(claude_stream(error=http_error(500)), tools) == "Checking.\n\nYou have 42 cases."
    assert tools.calls == [("find_stock", {"sku": "A"})]
    first, second = openai.requests
    assert first["tools"][0] == {"type": "function", "name": "find_stock", "description": "Stock",
                                 "parameters": {"type": "object", "properties": {}}, "strict": False}
    assert first["include"] == ["reasoning.encrypted_content"]
    # OpenAI gets its own items back untouched, then the result.
    assert second["input"][1:4] == [THINKING, message("Checking."), LOOKUP]
    assert second["input"][4]["call_id"] == "call_1" and "42 cases" in second["input"][4]["output"]
    assert [c["provider"] for c in costs if c["provider"] == "openai"] == ["openai", "openai"]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["error", "stall", "line dropped", "closed quietly"])
async def test_an_answer_cut_off_midway_is_continued_not_restarted(setup, monkeypatch, how):
    openai = OpenAI(answer(message(" and Macorix is up 5%.")))
    costs = setup(openai)
    monkeypatch.setattr(switchboard, "NEXT_WORD_SECONDS", 0.05)
    cut = claude_stream(
        "Sales are up", stall=how == "stall",
        error={"error": http_error(500), "line dropped": httpx.ReadError("gone")}.get(how),
        final=SimpleNamespace(content=[], stop_reason=None) if how == "closed quietly" else None)
    assert await lola(cut) == "Sales are up and Macorix is up 5%."
    partial, note = openai.requests[0]["input"][-2:]
    assert partial == {"role": "assistant", "content": "Sales are up"} and "exactly where it stopped" in note["content"]
    # Both the part Claude wrote and OpenAI's part are paid for.
    assert [c["provider"] for c in costs] == ["anthropic", "openai"]


@pytest.mark.asyncio
async def test_claude_can_finish_a_question_openai_started(setup):
    openai = OpenAI(answer(THINKING, message("Checking."), LOOKUP), 500)
    setup(openai)
    calls = []
    working = claude_stream("You have 42 cases.", final=SimpleNamespace(content=[], stop_reason="end_turn"))
    failing = claude_stream(error=http_error(500))

    def stream(**kwargs):
        calls.append(kwargs)
        return (failing if len(calls) == 1 else working).messages.stream()
    client = MagicMock()
    client.messages.stream = stream
    assert await lola(client, Tools()) == "Checking.\n\nYou have 42 cases."
    assert calls[1]["messages"][1]["content"] == [
        {"type": "text", "text": "Checking."},
        {"type": "tool_use", "id": "call_1", "name": "find_stock", "input": {"sku": "A"}}]
    json.dumps(calls[1]["messages"])


@pytest.mark.asyncio
async def test_text_from_both_ais_stays_in_the_conversation(setup):
    openai = OpenAI(answer(message(" your stock."), LOOKUP), answer(message("42.")))
    setup(openai)
    await lola(claude_stream("Let me check", error=http_error(500)), Tools())
    assert openai.requests[1]["input"][1:4] == [
        {"role": "assistant", "content": "Let me check"}, message(" your stock."), LOOKUP]


@pytest.mark.asyncio
async def test_closing_the_chat_early_stops_and_records_claude(setup):
    costs = setup(OpenAI())
    with using(claude_stream("a", "b", "c")):
        async with Switchboard("c1").messages.stream(task="chat", model=SONNET, **ASK) as stream:
            async for _ in stream.text_stream:
                break
    assert [c["provider"] for c in costs] == ["anthropic"]


@pytest.mark.asyncio
async def test_a_stream_that_ends_without_finishing_is_a_failure(setup):
    def broken(_):
        return httpx.Response(200, text='data: {"type": "response.created"}\n\n')
    setup(broken)
    with using(claude_stream(error=http_error(500))), pytest.raises(AIUnavailable):
        async with Switchboard().messages.stream(task="chat", model=SONNET, **ASK) as stream:
            async for _ in stream.text_stream:
                pass


# ─── What people see, and cost ────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("language,words", [("English", "aren't responding"), ("Spanish", "no responden")])
async def test_chat_explains_when_no_ai_answers(language, words):
    from app.api import chat

    user = {"company_id": "c1", "sub": "u1", "role": "owner"}
    with patch.object(chat, "classify_intent", AsyncMock(side_effect=AIUnavailable())), \
         patch.object(chat, "_load_history", return_value=[]), patch.object(chat, "_industry_config", return_value={}), \
         patch.object(chat, "resolve_user_language", return_value=language):
        response = await chat.send_message(chat.ChatRequest(message="Hi"), user=user, adapter=MagicMock(), db=MagicMock())
        body = "".join([p if isinstance(p, str) else p.decode() async for p in response.body_iterator])
    assert words in json.loads(body.split("\n\n")[0][6:])["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize("written", [[], ["Sales are"]])
async def test_both_ais_failing_during_the_answer_does_not_break_the_chat(written):
    from app.api import chat

    async def fails(*_, **__):
        for piece in written:
            yield piece
        raise AIUnavailable()

    user = {"company_id": "c1", "sub": "u1", "role": "owner"}
    save = MagicMock()
    with patch.object(chat, "classify_intent", AsyncMock(return_value="general_question")), \
         patch.object(chat, "_load_history", return_value=[]), patch.object(chat, "_industry_config", return_value={}), \
         patch.object(chat, "resolve_user_language", return_value="English"), \
         patch.object(chat, "_fetch_data_for_intent", AsyncMock(return_value={})), \
         patch.object(chat, "build_query_context", return_value=""), \
         patch.object(chat, "load_account_memory", return_value=""), \
         patch.object(chat, "load_recent_summaries", return_value=""), \
         patch.object(chat, "stream_chat", fails), patch.object(chat, "_save_turn", save), \
         patch("app.team_link.chat_hook.team_link_chat_suggestion", return_value=None):
        response = await chat.send_message(chat.ChatRequest(message="Hi"), user=user, adapter=MagicMock(), db=MagicMock())
        body = "".join([p if isinstance(p, str) else p.decode() async for p in response.body_iterator])
    events = [json.loads(e[6:]) for e in body.split("\n\n") if e.startswith("data: ")]
    assert "aren't responding" in "".join(e.get("text", "") for e in events) and events[-1].get("done") is True
    if written:
        assert save.call_args.args[5].startswith("Sales are\n\nI can't answer")
    else:
        # Nothing was saved, so no conversation id may be handed out.
        save.assert_not_called()
        assert all("conversation_id" not in e for e in events)


@pytest.mark.parametrize("model,tokens,expected", [
    ("gpt-6.2-sol", TokenUsage(600, 50, 0, 400), 1740),
    ("gpt-6-luna", TokenUsage(1000, 20), 110),
    ("gpt-6.2-sol", TokenUsage(272_001, 10), 1_088_154),
])
def test_openai_cost_is_exact(model, tokens, expected):
    assert cost_micro_usd(model, tokens) == expected
