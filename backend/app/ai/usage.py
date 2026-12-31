"""
AI cost tracking and the monthly spending limit, per company.

Two rules shape this file:
  * Tracking never slows or breaks Lola. Costs are saved by one background
    thread, and any failure is logged and ignored.
  * The limit is a safety net against runaway cost, not a billing meter. If the
    spend cannot be read, AI keeps working. A few calls already in progress may
    finish slightly over the limit.

No question, answer, email or customer text is ever stored here.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterator, Optional

from app.ai.model_prices import MICRO_USD, TokenUsage, cost_micro_usd
from app.config import get_settings
from app.utils.steady_db import steady

log = logging.getLogger(__name__)

SPEND_CACHE_SECONDS = 60
SPEND_READ_TIMEOUT_SECONDS = 2.0
DB_TIMEOUT_SECONDS = 5
NEAR_LIMIT_PERCENT = 80


class AISpendingLimitReached(Exception):
    """The company has used its AI allowance for this calendar month."""


@dataclass(frozen=True)
class Spend:
    spent_micro_usd: int
    # None means no limit.
    limit_micro_usd: Optional[int]

    @property
    def reached(self) -> bool:
        return self.limit_micro_usd is not None and self.spent_micro_usd >= self.limit_micro_usd

    @property
    def percent_used(self) -> Optional[int]:
        return self.percent_of_limit(self.spent_micro_usd)

    def percent_of_limit(self, micro_usd: int) -> Optional[int]:
        """Rounded up so any use shows, but 100 only when the limit is reached."""
        if self.limit_micro_usd is None:
            return None
        if micro_usd >= self.limit_micro_usd:
            return 100
        return min(99, -(-micro_usd * 100 // self.limit_micro_usd))


# ─── Which company is paying ──────────────────────────────────────────────────

_company: ContextVar[Optional[str]] = ContextVar("ai_company_id", default=None)
_user: ContextVar[Optional[str]] = ContextVar("ai_user_id", default=None)
_limit_checked: ContextVar[bool] = ContextVar("ai_limit_checked", default=False)


@contextmanager
def ai_company(company_id: Optional[str], user_id: Optional[str] = None, *,
               limit_checked: bool = False) -> Iterator[None]:
    """Charge every AI call inside this block to one company (and person, if known).

    limit_checked: the limit was already checked for this piece of work, so it
    may finish. Costs are still recorded.
    """
    company = _company.set(str(company_id) if company_id else None)
    user = _user.set(str(user_id) if user_id else None)
    checked = _limit_checked.set(limit_checked)
    try:
        yield
    finally:
        try:
            _limit_checked.reset(checked)
            _user.reset(user)
            _company.reset(company)
        except ValueError:
            # A closed stream can be cleaned up from another context.
            pass


def current_company() -> Optional[str]:
    return _company.get()


def current_user() -> Optional[str]:
    return _user.get()


# ─── Database access (own client, one background thread) ──────────────────────

_lock = threading.Lock()
_executor: Optional[ThreadPoolExecutor] = None
_db = None
_spend_cache: dict[str, tuple[float, Spend]] = {}


def _pool() -> ThreadPoolExecutor:
    # Created on first use so each worker process gets its own thread.
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ai-usage")
        return _executor


def _client():
    """Only called on the background thread, so the client is never shared."""
    global _db
    if _db is None:
        from supabase import create_client
        from supabase.lib.client_options import ClientOptions

        settings = get_settings()
        _db = steady(create_client(
            settings.supabase_url, settings.supabase_service_role_key,
            options=ClientOptions(postgrest_client_timeout=DB_TIMEOUT_SECONDS),
        ))
    return _db


def enabled() -> bool:
    return get_settings().ai_usage_tracking_enabled


def _default_limit_micro_usd() -> Optional[int]:
    limit = get_settings().ai_monthly_limit_usd
    return None if limit <= 0 else int(limit * MICRO_USD)


def spend_from_row(row: Any) -> Spend:
    """Turn the get_ai_spend() answer into a Spend. A company's own limit wins."""
    data = row if isinstance(row, dict) else {}
    own = data.get("monthly_limit_usd")
    limit = _default_limit_micro_usd()
    if own is not None:
        try:
            limit = int(Decimal(str(own)) * MICRO_USD)
        except InvalidOperation:
            log.warning("AI spending limit is not a number; using the default")
    return Spend(int(data.get("spent_micro_usd") or 0), limit)


def _read_spend(company_id: str) -> Spend:
    spend = spend_from_row(_client().rpc("get_ai_spend", {"p_company_id": company_id}).execute().data)
    _spend_cache[company_id] = (time.monotonic(), spend)
    if (spend.percent_used or 0) >= NEAR_LIMIT_PERCENT:
        log.warning("AI spend for company %s is at %s%% of its monthly limit", company_id, spend.percent_used)
    return spend


async def check_limit(company_id: Optional[str]) -> None:
    """Raise AISpendingLimitReached when the month's allowance is used up."""
    if not company_id or _limit_checked.get() or not enabled():
        return
    cached = _spend_cache.get(company_id)
    if cached and time.monotonic() - cached[0] < SPEND_CACHE_SECONDS:
        spend = cached[1]
    else:
        try:
            spend = await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(_pool(), _read_spend, company_id),
                timeout=SPEND_READ_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            log.warning("AI spend could not be read; allowing the call: %s", type(exc).__name__)
            # Wait before asking again, so a database problem does not add a
            # delay to every question.
            _spend_cache[company_id] = (time.monotonic(), Spend(0, None))
            return
    if spend.reached:
        raise AISpendingLimitReached()


def _save(params: dict) -> None:
    try:
        _client().rpc("record_ai_usage", params).execute()
    except Exception as exc:
        log.warning("AI usage was not saved: %s", type(exc).__name__)


def token_usage(raw: Any) -> TokenUsage:
    """Read Anthropic's usage block; cache fields are absent on older replies."""
    def count(name: str) -> int:
        value = getattr(raw, name, 0)
        return value if isinstance(value, int) and value > 0 else 0

    return TokenUsage(
        input_tokens=count("input_tokens"),
        output_tokens=count("output_tokens"),
        cache_write_tokens=count("cache_creation_input_tokens"),
        cache_read_tokens=count("cache_read_input_tokens"),
    )


def record(*, company_id: Optional[str], user_id: Optional[str] = None, task: str, provider: str, model: str, usage: TokenUsage) -> None:
    """Queue one call's cost for saving. Returns at once and never raises."""
    try:
        if not enabled():
            return
        if not company_id:
            log.warning("AI call has no company, so its cost is not tracked: task=%s", task)
            return
        _pool().submit(_save, {
            "p_company_id": company_id, "p_user_id": user_id, "p_task": task, "p_provider": provider, "p_model": model,
            "p_input_tokens": usage.input_tokens, "p_output_tokens": usage.output_tokens,
            "p_cache_write_tokens": usage.cache_write_tokens, "p_cache_read_tokens": usage.cache_read_tokens,
            "p_cost_micro_usd": cost_micro_usd(model, usage),
        })
    except Exception as exc:
        log.warning("AI usage was not queued: %s", type(exc).__name__)
