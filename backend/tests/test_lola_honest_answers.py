"""Lola says who she is, what she runs on and why records are missing, truthfully."""
from __future__ import annotations

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.ai import brand_portfolio_tools, switchboard
from app.ai.openai_backup import OpenAIBackup, OpenAIFailed
from app.ai.system_prompts import SECRETARY_SYSTEM_PROMPT, build_secretary_prompt
from app.connectors.errors import NOT_CONNECTED_FOR_LOLA, QuickBooksNotConnected, quickbooks_is_missing
from app.industry_modules.loader import get_module


def prompt(monkeypatch, role="owner", **settings):
    values = {"openai_api_key": "k", "ai_backup_enabled": True, **settings}
    monkeypatch.setattr(switchboard, "get_settings", lambda: SimpleNamespace(**values))
    return build_secretary_prompt({"company_name": "Acme", "user_role": role}, get_module("wholesale_distribution"))


@pytest.mark.parametrize("role", ["owner", "manager", "sales_rep", "warehouse"])
def test_lola_is_from_lion_bi_and_claims_no_career(monkeypatch, role):
    text = prompt(monkeypatch, role)
    assert "Lola, an AI assistant made by Lion BI" in text
    assert not re.search(r"35\+?[ -]year", text)
    assert "26+ years" in text and "It is their experience, not yours" in text
    # The old name appears once: in the rule against using it.
    assert text.count("SecretaryAI") == 1 and "Never call yourself or the product SecretaryAI" in text
    assert "SecretaryAI" not in SECRETARY_SYSTEM_PROMPT


@pytest.mark.parametrize("settings,named", [
    ({}, True), ({"openai_api_key": ""}, False), ({"ai_backup_enabled": False}, False)])
def test_lola_names_only_the_ai_companies_in_use(monkeypatch, settings, named):
    text = prompt(monkeypatch, **settings)
    assert "Anthropic (Claude)" in text and "answer honestly" in text
    assert ("OpenAI (GPT)" in text) is named


def test_a_missing_connection_is_recognised_behind_other_errors():
    try:
        try:
            raise QuickBooksNotConnected()
        except QuickBooksNotConnected as exc:
            raise RuntimeError("wrapped") from exc
    except RuntimeError as wrapped:
        assert quickbooks_is_missing(wrapped)
    assert not quickbooks_is_missing(RuntimeError("QuickBooks timed out"))
    assert "Settings, under Integrations" in NOT_CONNECTED_FOR_LOLA


@pytest.mark.asyncio
@pytest.mark.parametrize("error,missing", [(QuickBooksNotConnected(), True), (RuntimeError("down"), False)])
async def test_lookups_say_not_connected_instead_of_temporarily_unavailable(error, missing):
    from app.ai.veteran_intelligence import VeteranToolRuntime

    runtime = VeteranToolRuntime(user={"role": "owner"}, adapter=object(), db=None)
    with patch.object(VeteranToolRuntime, "authorized_tool_names", return_value=["inspect_pricing_and_margin_benchmarks"]), \
         patch.object(VeteranToolRuntime, "_tool_pricing_margins", AsyncMock(side_effect=error)):
        said = await runtime.execute("inspect_pricing_and_margin_benchmarks", {})
    with patch.object(brand_portfolio_tools, "authorized", return_value={"t"}), \
         patch.object(brand_portfolio_tools, "run", AsyncMock(side_effect=error)):
        also = await brand_portfolio_tools.execute("t", {}, user={"role": "owner"}, adapter=None, db=None)
    for answer in (said, also):
        assert (answer == NOT_CONNECTED_FOR_LOLA) is missing
        assert ("temporarily unavailable" in answer) is not missing


# ─── OpenAI's reason ──────────────────────────────────────────────────────────

QUESTION = "How is Macorix selling?"


def refused(code):
    return lambda _: httpx.Response(429, json={"error": {"code": code, "type": "x", "message": QUESTION}})


def stopped(_):
    return httpx.Response(200, text='data: {"type": "response.failed", "response": {"status": "failed", "error": '
                                    '{"code": "rate_limit_exceeded", "message": "%s"}}}\n\n' % QUESTION)


@pytest.mark.asyncio
@pytest.mark.parametrize("server,reason", [
    (refused("insufficient_quota"), "insufficient_quota"),
    (refused(QUESTION), "x"),  # anything that is not a plain code is left out
    (lambda _: httpx.Response(502, text="<html>"), "no code given"),
])
async def test_a_refusal_keeps_the_code_and_never_the_message(server, reason):
    backup = OpenAIBackup("k", httpx.MockTransport(server))
    with pytest.raises(OpenAIFailed) as whole:
        await backup.create({})
    with pytest.raises(OpenAIFailed) as streamed:
        async for _ in backup.stream({}):
            pass
    assert str(whole.value) == str(streamed.value) == reason


@pytest.mark.asyncio
async def test_an_answer_that_stops_says_why():
    with pytest.raises(OpenAIFailed, match="^the answer stopped: rate_limit_exceeded$"):
        async for _ in OpenAIBackup("k", httpx.MockTransport(stopped)).stream({}):
            pass


@pytest.mark.parametrize("code,warned", [("insufficient_quota", True), ("rate_limit_exceeded", False)])
def test_running_out_of_credit_is_called_out(monkeypatch, caplog, code, warned):
    monkeypatch.setattr(switchboard, "_resting_until", {})
    switchboard._failed("openai", "chat", OpenAIFailed(code, 429))
    assert f"OpenAIFailed 429 ({code})" in caplog.text
    assert ("NO BACKUP" in caplog.text) is warned
