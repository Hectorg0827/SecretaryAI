"""Pay once: emails are read by the AI one time, and Claude keeps Lola's long instructions."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.ai import switchboard
from app.ai.openai_backup import to_openai
from app.api import dashboard
from app.communications import analysis_cache
from app.config import get_settings

A, B = "company-a", "company-b"
TOOLS = [{"name": "one", "description": "", "input_schema": {"type": "object"}},
         {"name": "two", "description": "", "input_schema": {"type": "object"}}]


class FakeRedis:
    def __init__(self):
        self.data, self.ttl = {}, {}

    def mget(self, keys):
        return [self.data.get(k) for k in keys]

    def pipeline(self, transaction=False):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def set(self, key, value, ex=None):
        self.data[key], self.ttl[key] = value, ex

    def execute(self):
        pass

    def close(self):
        pass


@pytest.fixture
def store(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(analysis_cache, "_redis", lambda: fake)
    return fake


def email(n, **changes):
    return {"id": f"m{n}", "from": "Ana <ana@x.com>", "subject": f"Subject {n}", "snippet": f"Text {n}", **changes}


@pytest.fixture
def ai(monkeypatch):
    """An AI that answers for exactly the emails it was sent."""
    async def create(**kw):
        prompt = kw["messages"][0]["content"]
        subjects = [line[9:] for line in prompt.splitlines() if line.startswith("Subject: ")]
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(
            [{"priority": "low", "summary": f"about {s}", "action_needed": "none"} for s in subjects]))])
    client = MagicMock()
    client.messages.create = AsyncMock(side_effect=create)
    monkeypatch.setattr(switchboard, "Switchboard", lambda *a, **k: client)
    return client.messages.create


@pytest.mark.asyncio
async def test_an_email_is_read_only_once(store, ai):
    first = await dashboard._ai_analyze_emails([email(1), email(2)], A)
    again = await dashboard._ai_analyze_emails([email(1), email(2)], A)
    assert first == again and ai.await_count == 1
    assert set(store.ttl.values()) == {analysis_cache.KEEP_SECONDS}


@pytest.mark.asyncio
async def test_only_new_emails_are_sent_and_order_is_kept(store, ai):
    await dashboard._ai_analyze_emails([email(1), email(3)], A)
    out = await dashboard._ai_analyze_emails([email(2), email(1), email(4), email(3)], A)
    assert [a["summary"] for a in out] == ["about Subject 2", "about Subject 1", "about Subject 4", "about Subject 3"]
    prompt = ai.await_args.kwargs["messages"][0]["content"]
    assert "Subject 2" in prompt and "Subject 4" in prompt
    assert "Subject 1" not in prompt and "Subject 3" not in prompt


@pytest.mark.asyncio
async def test_a_changed_email_or_another_company_is_read_again(store, ai):
    await dashboard._ai_analyze_emails([email(1)], A)
    await dashboard._ai_analyze_emails([email(1, snippet="Changed")], A)
    await dashboard._ai_analyze_emails([email(1)], B)
    assert ai.await_count == 3


@pytest.mark.asyncio
async def test_more_than_ten_new_emails_are_finished_next_time(store, ai):
    inbox = [email(n) for n in range(12)]
    out = await dashboard._ai_analyze_emails(inbox, A)
    assert len(out) == 12 and out[11]["summary"] == "Text 11"
    out = await dashboard._ai_analyze_emails(inbox, A)
    assert out[11]["summary"] == "about Subject 11" and ai.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [
    "not json", "{}", "[]",
    '[{"priority":"low","summary":"s","action_needed":"a"}]',                     # one answer for two emails
    '[{"priority":"low","summary":"s","action_needed":"a"},{"priority":"huge","summary":"s","action_needed":"a"}]',
])
async def test_a_bad_answer_is_never_shown_or_remembered(store, ai, answer):
    ai.side_effect = None
    ai.return_value = SimpleNamespace(content=[SimpleNamespace(text=answer)])
    out = await dashboard._ai_analyze_emails([email(1), email(2)], A)
    assert [a["summary"] for a in out] == ["Text 1", "Text 2"] and store.data == {}


@pytest.mark.asyncio
async def test_saved_summaries_are_encrypted(store, ai):
    # A short id such as "m1" can turn up in encrypted text by chance.
    message = email(1, id="message-id-in-plain-text")
    await dashboard._ai_analyze_emails([message], A)
    saved = json.dumps(store.data)
    assert store.data and "Subject" not in saved and message["id"] not in saved


@pytest.mark.asyncio
async def test_the_inbox_works_without_redis_or_with_damaged_entries(store, ai, monkeypatch):
    await dashboard._ai_analyze_emails([email(1)], A)
    store.data = {k: "damaged" for k in store.data}
    assert (await dashboard._ai_analyze_emails([email(1)], A))[0]["summary"] == "about Subject 1"
    monkeypatch.setattr(analysis_cache, "_redis", MagicMock(side_effect=ConnectionError))
    assert (await dashboard._ai_analyze_emails([email(1)], A))[0]["summary"] == "about Subject 1"
    assert ai.await_count == 3


# ─── Repeated instructions ────────────────────────────────────────────────────

def _sent(task, monkeypatch, on=True):
    monkeypatch.setattr(switchboard, "get_settings", lambda: SimpleNamespace(ai_prompt_cache_enabled=on))
    kwargs = {"system": "long", "tools": TOOLS, "messages": [{"role": "user", "content": "hi"}]}
    out = switchboard._for_claude(kwargs, task)
    assert kwargs["system"] == "long" and "cache_control" not in TOOLS[-1]  # OpenAI gets the originals
    return out


def test_chat_marks_tools_and_instructions_but_not_the_conversation(monkeypatch):
    out = _sent("chat", monkeypatch)
    keep = {"type": "ephemeral"}
    assert out["system"] == [{"type": "text", "text": "long", "cache_control": keep}]
    assert [t.get("cache_control") for t in out["tools"]] == [None, keep]
    assert "cache_control" not in json.dumps(out["messages"])


def test_other_work_and_the_off_switch_leave_the_request_alone(monkeypatch):
    for out in (_sent("classify_intent", monkeypatch), _sent("chat", monkeypatch, on=False)):
        assert out["system"] == "long" and out["tools"] == TOOLS


@pytest.mark.asyncio
async def test_the_mark_reaches_claude_and_the_discount_is_counted():
    """Through the real Anthropic library, so a dropped field would be noticed."""
    import anthropic

    seen = {}

    def answer(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-sonnet-4-6",
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 10,
                      "cache_creation_input_tokens": 7, "cache_read_input_tokens": 4000}})
    client = anthropic.AsyncAnthropic(api_key="x", http_client=httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    with patch("anthropic.AsyncAnthropic", return_value=client):
        reply = await switchboard.Switchboard().messages.create(
            task="chat", model="claude-sonnet-4-6", max_tokens=5, system="long", tools=TOOLS,
            messages=[{"role": "user", "content": "hi"}])
    assert seen["system"][0]["cache_control"] == seen["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    from app.ai.usage import token_usage
    counted = token_usage(reply.usage)
    assert (counted.cache_write_tokens, counted.cache_read_tokens) == (7, 4000)


def test_openai_is_told_to_answer_on_the_last_turn():
    base = {"messages": [{"role": "user", "content": "hi"}], "tools": TOOLS, "max_tokens": 5}
    assert to_openai({**base, "tool_choice": {"type": "none"}}, "gpt-6.2-sol", "low")["tool_choice"] == "none"
    assert "tool_choice" not in to_openai(base, "gpt-6.2-sol", "low")


def test_the_discount_is_on_by_default():
    assert get_settings().ai_prompt_cache_enabled is True
