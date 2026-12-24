"""
The AI switchboard: the only place in Lion BI that asks an AI model a question.
(Speech-to-text in app/api/chat.py is a separate service and is not covered.)

Every feature asks the switchboard, and the switchboard
  1. checks the company's monthly spending limit,
  2. picks the AI company that owns the chosen model,
  3. sends the request, and
  4. records what it cost.

Requests and replies keep the shape of Anthropic's Messages API. Adding another
AI company means adding one entry to _PROVIDERS whose client accepts and
returns that shape; no feature has to change.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

import anthropic

from app.ai import usage
from app.config import get_settings

log = logging.getLogger(__name__)

# Scheduled reports cost a fraction of a cent and customers rely on them, so a
# used-up allowance never stops them. Their cost is still recorded.
ALWAYS_ALLOWED = frozenset({"morning_briefing", "weekly_report"})


class UnsupportedModel(ValueError):
    """No AI company is set up for this model name."""


def _anthropic_client() -> Any:
    return anthropic.AsyncAnthropic(api_key=get_settings().anthropic_api_key)


# model-name prefix → (AI company, how to connect to it)
_PROVIDERS: dict[str, tuple[str, Callable[[], Any]]] = {
    "claude-": ("anthropic", _anthropic_client),
}


def provider_for(model: str) -> tuple[str, Callable[[], Any]]:
    for prefix, provider in _PROVIDERS.items():
        if model.startswith(prefix):
            return provider
    raise UnsupportedModel(f"No AI provider is set up for model '{model}'")


class _Stream:
    """Async context manager around a provider stream that records its cost."""

    def __init__(self, messages: "_Messages", task: str, kwargs: dict[str, Any]):
        self._messages, self._task, self._kwargs = messages, task, kwargs

    async def __aenter__(self) -> Any:
        self._company, self._provider, client = await self._messages.prepare(self._task, self._kwargs["model"])
        self._manager = client.messages.stream(**self._kwargs)
        self._stream = await self._manager.__aenter__()
        return self._stream

    async def __aexit__(self, *exc_info: Any) -> Any:
        try:
            return await self._manager.__aexit__(*exc_info)
        finally:
            # Also reached when the person closes the chat mid-answer: what was
            # already generated has been paid for. (On an early exit the AI company
            # has not sent the final output count yet, so that part reads low.)
            try:
                raw = self._stream.current_message_snapshot.usage
            except Exception:
                raw = None
            if raw is not None:
                usage.record(company_id=self._company, user_id=self._messages.user_id(), task=self._task, provider=self._provider,
                             model=self._kwargs["model"], usage=usage.token_usage(raw))


class _Messages:
    def __init__(self, company_id: Optional[str], user_id: Optional[str], reuse_connection: bool):
        self._company_id, self._user_id = company_id, user_id
        self._reuse = reuse_connection
        self._clients: dict[str, Any] = {}

    def user_id(self) -> Optional[str]:
        return self._user_id or usage.current_user()

    async def prepare(self, task: str, model: str) -> tuple[Optional[str], str, Any]:
        company_id = self._company_id or usage.current_company()
        if task not in ALWAYS_ALLOWED:
            await usage.check_limit(company_id)
        name, connect = provider_for(model)
        if not self._reuse:
            return company_id, name, connect()
        if name not in self._clients:
            self._clients[name] = connect()
        return company_id, name, self._clients[name]

    async def create(self, *, task: str, **kwargs: Any) -> Any:
        company_id, provider, client = await self.prepare(task, kwargs["model"])
        response = await client.messages.create(**kwargs)
        usage.record(company_id=company_id, user_id=self.user_id(), task=task, provider=provider, model=kwargs["model"],
                     usage=usage.token_usage(getattr(response, "usage", None)))
        return response

    def stream(self, *, task: str, **kwargs: Any) -> _Stream:
        return _Stream(self, task, kwargs)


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
