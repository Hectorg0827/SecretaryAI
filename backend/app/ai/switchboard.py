"""
The AI switchboard: the only place in Lion BI that asks an AI model a question.
(Speech-to-text in app/api/chat.py is a separate service and is not covered.)

Every feature asks the switchboard, and the switchboard
  1. checks the company's monthly spending limit,
  2. sends the request to Claude,
  3. if Claude fails or is too slow, sends it to OpenAI instead, and
  4. records what it cost and who answered.

Requests and replies keep the shape of Anthropic's Messages API; no feature
knows which company answered. The backup is on when OPENAI_API_KEY is set and
AI_BACKUP_ENABLED is true. Screen control has no backup: only Claude can do it.
"""
from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace
from typing import Any, AsyncIterator, Optional

import anthropic
import httpx

from app.ai import usage
from app.ai.openai_backup import NO_CREDIT, OpenAIBackup, OpenAIFailed, TextBlock, can_translate, to_anthropic_messages, to_openai
from app.config import get_settings

log = logging.getLogger(__name__)

# Scheduled reports cost a fraction of a cent and customers rely on them, so a
# used-up allowance never stops them. Their cost is still recorded.
ALWAYS_ALLOWED = frozenset({"morning_briefing", "weekly_report"})

CLAUDE, OPENAI = "anthropic", "openai"

# How long an AI may take before the other one is asked.
ANSWER_SECONDS = 60.0
QUICK_ANSWER_SECONDS = {"classify_intent": 10.0}
FIRST_WORD_SECONDS = 25.0
NEXT_WORD_SECONDS = 30.0
# After a failure the other AI goes first for this long, so people do not wait
# for the broken one on every question.
REST_SECONDS = 60.0

_CONTINUE = (
    "[System note] Your reply above was cut off by a connection problem. Continue it from exactly where it stopped. "
    "Do not repeat anything, do not start over and do not mention the interruption."
)


class UnsupportedModel(ValueError):
    """The switchboard does not know which AI company owns this model."""


class AIUnavailable(Exception):
    """Neither AI company could answer."""


class CutOff(Exception):
    """The connection closed before Claude said it was finished."""


_resting_until: dict[str, float] = {}


def _failure(exc: BaseException) -> tuple[str, bool]:
    """(safe description, whether the AI itself is unhealthy). Never logs text."""
    status = getattr(exc, "status_code", None)
    # These mean "I do not accept this request", not "I am down".
    healthy = status in (400, 413, 422)
    # OpenAIFailed carries only a short reason that we wrote or checked.
    reason = f" ({exc})" if isinstance(exc, OpenAIFailed) else ""
    return f"{type(exc).__name__}{f' {status}' if status else ''}{reason}", not healthy


def _failed(provider: str, task: str, exc: BaseException) -> None:
    reason, unhealthy = _failure(exc)
    if unhealthy:
        _resting_until[provider] = time.monotonic() + REST_SECONDS
    log.warning("AI provider %s failed for task %s: %s", provider, task, reason)
    if NO_CREDIT in reason:
        log.error("OpenAI has no credit left, so Lola has NO BACKUP. Add credit at platform.openai.com > Billing.")


# httpx errors reach us unwrapped when a stream breaks halfway.
_FAILURES = (anthropic.APIError, httpx.HTTPError, OpenAIFailed, asyncio.TimeoutError, CutOff)


def _backup_model(model: str) -> tuple[str, str]:
    """(OpenAI model, how much it thinks) that stands in for a Claude model."""
    settings = get_settings()
    if model.startswith("claude-haiku"):
        return settings.ai_backup_small_model, "none"
    return settings.ai_backup_strong_model, "low"


def _backup_is_on(settings: Any) -> bool:
    return bool(getattr(settings, "ai_backup_enabled", False) and getattr(settings, "openai_api_key", ""))


def ai_companies() -> list[str]:
    """The AI companies that may answer on this server, for telling people."""
    return ["Anthropic (Claude)", *(["OpenAI (GPT)"] if _backup_is_on(get_settings()) else [])]


# Work whose pictures (an order form somebody sent) the backup may read too.
PICTURES_MAY_USE_BACKUP = frozenset({"read_order"})


def _order(kwargs: dict[str, Any], task: str = "") -> list[str]:
    """Which AI to ask first, and which second."""
    if not kwargs["model"].startswith("claude-"):
        raise UnsupportedModel(f"No AI provider is set up for model '{kwargs['model']}'")
    settings = get_settings()
    if not (_backup_is_on(settings) and can_translate(kwargs, pictures=task in PICTURES_MAY_USE_BACKUP)):
        return [CLAUDE]
    if settings.ai_backup_drill:
        return [OPENAI]
    now = time.monotonic()
    # sorted() keeps Claude first when both are healthy or both are resting.
    return sorted((CLAUDE, OPENAI), key=lambda p: _resting_until.get(p, 0) > now)


class _Messages:
    def __init__(self, company_id: Optional[str], user_id: Optional[str], reuse_connection: bool):
        self._company_id, self._user_id = company_id, user_id
        self._reuse, self._claude = reuse_connection, None

    def claude(self) -> Any:
        if self._claude is not None:
            return self._claude
        client = anthropic.AsyncAnthropic(api_key=get_settings().anthropic_api_key)
        if self._reuse:
            self._claude = client
        return client

    async def begin(self, task: str) -> dict[str, Any]:
        """Check the limit, and return who pays."""
        company_id = self._company_id or usage.current_company()
        if task not in ALWAYS_ALLOWED:
            await usage.check_limit(company_id)
        return {"company_id": company_id, "user_id": self._user_id or usage.current_user(), "task": task}

    async def create(self, *, task: str, **kwargs: Any) -> Any:
        who = await self.begin(task)
        order = _order(kwargs, task)
        limit = None if order == [CLAUDE] else QUICK_ANSWER_SECONDS.get(task, ANSWER_SECONDS)
        for position, provider in enumerate(order):
            try:
                if provider == CLAUDE:
                    model = kwargs["model"]
                    call = self.claude().messages.create(**_for_claude(kwargs, task))
                else:
                    model, effort = _backup_model(kwargs["model"])
                    call = OpenAIBackup(get_settings().openai_api_key).create(to_openai(kwargs, model, effort))
                response = await asyncio.wait_for(call, limit)
            except _FAILURES as exc:
                if order == [CLAUDE]:
                    raise
                _failed(provider, task, exc)
                if position == len(order) - 1:
                    raise AIUnavailable() from exc
                continue
            usage.record(**who, provider=provider, model=model,
                         usage=usage.token_usage(getattr(response, "usage", None)))
            return response

    def stream(self, *, task: str, **kwargs: Any) -> "_Stream":
        return _Stream(self, task, kwargs)


# Work that sends the same long instructions again and again. Claude keeps them
# for 5 minutes: the first question pays 25% more for them, later ones 90% less.
REPEATED_INSTRUCTIONS = frozenset({"chat"})
_KEEP = {"cache_control": {"type": "ephemeral"}}


def _for_claude(kwargs: dict[str, Any], task: str) -> dict[str, Any]:
    out = dict(kwargs)
    if "messages" in out:
        out["messages"] = to_anthropic_messages(out["messages"])
    if task in REPEATED_INSTRUCTIONS and getattr(get_settings(), "ai_prompt_cache_enabled", False) is True:
        # Tools are marked separately: they stay the same when the company, role
        # or date in the instructions changes. OpenAI does all this by itself.
        if out.get("tools"):
            out["tools"] = [*out["tools"][:-1], {**out["tools"][-1], **_KEEP}]
        if isinstance(out.get("system"), str) and out["system"]:
            out["system"] = [{"type": "text", "text": out["system"], **_KEEP}]
    return out


class _Stream:
    """``async with`` a streamed answer: read text_stream, then get_final_message()."""

    def __init__(self, messages: _Messages, task: str, kwargs: dict[str, Any]):
        self._messages, self._task, self._kwargs = messages, task, kwargs
        self._final: Any = None

    async def __aenter__(self) -> "_Stream":
        self._who = await self._messages.begin(self._task)
        self._providers = _order(self._kwargs, self._task)
        self.text_stream = self._text()
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        # Closes the connection when the person leaves mid-answer.
        await self.text_stream.aclose()

    async def get_final_message(self) -> Any:
        async for _ in self.text_stream:
            pass
        return self._final

    async def _text(self) -> AsyncIterator[str]:
        written: list[str] = []
        for position, provider in enumerate(self._providers):
            kwargs = self._kwargs
            if written:
                # The person has already read this part, so the other AI
                # carries on from it instead of starting again.
                kwargs = {**kwargs, "messages": [*kwargs["messages"],
                                                 {"role": "assistant", "content": "".join(written).rstrip()},
                                                 {"role": "user", "content": _CONTINUE}]}
            earlier = "".join(written)
            source = self._from_claude(kwargs) if provider == CLAUDE else self._from_openai(kwargs)
            try:
                wait = None if self._providers == [CLAUDE] else FIRST_WORD_SECONDS
                while True:
                    try:
                        text = await asyncio.wait_for(anext(source), wait)
                    except StopAsyncIteration:
                        if wait is not None and getattr(self._final, "stop_reason", "none given") is None:
                            raise CutOff() from None
                        break
                    if wait is not None:
                        wait = NEXT_WORD_SECONDS
                    if text:
                        written.append(text)
                    yield text
            except _FAILURES as exc:
                if self._providers == [CLAUDE]:
                    raise
                _failed(provider, self._task, exc)
                if position == len(self._providers) - 1:
                    raise AIUnavailable() from exc
                continue
            finally:
                await source.aclose()
            if earlier.strip() and self._final is not None:
                self._final = SimpleNamespace(
                    content=[TextBlock(earlier, earlier=True), *self._final.content],
                    stop_reason=self._final.stop_reason, usage=self._final.usage)
            return

    async def _from_claude(self, kwargs: dict[str, Any]) -> AsyncIterator[str]:
        stream = None
        try:
            async with self._messages.claude().messages.stream(**_for_claude(kwargs, self._task)) as stream:
                async for text in stream.text_stream:
                    yield text
                final = getattr(stream, "get_final_message", None)
                self._final = await final() if callable(final) else None
        finally:
            # Also reached when the answer stops early: what was already
            # generated has been paid for. (The final output count has not
            # arrived then, so that part reads low.)
            try:
                raw = stream.current_message_snapshot.usage
            except Exception:
                raw = None
            if raw is not None:
                usage.record(**self._who, provider=CLAUDE, model=kwargs["model"], usage=usage.token_usage(raw))

    async def _from_openai(self, kwargs: dict[str, Any]) -> AsyncIterator[str]:
        model, effort = _backup_model(kwargs["model"])
        source = OpenAIBackup(get_settings().openai_api_key).stream(to_openai(kwargs, model, effort))
        try:
            async for part in source:
                if isinstance(part, str):
                    yield part
                else:
                    self._final = part
                    usage.record(**self._who, provider=OPENAI, model=model, usage=usage.token_usage(part.usage))
        finally:
            await source.aclose()


class Switchboard:
    """
    company_id: who pays. Leave it out inside a ``with ai_company(...)`` block.
    user_id: who asked, when a person did. Only used for their own meter.
    reuse_connection: keep one connection open. Only for code that always runs
    on the web server's event loop; scheduled jobs start a new loop each time.
    """

    def __init__(self, company_id: Optional[str] = None, user_id: Optional[str] = None, *,
                 reuse_connection: bool = False):
        self.messages = _Messages(str(company_id) if company_id else None,
                                  str(user_id) if user_id else None, reuse_connection)
