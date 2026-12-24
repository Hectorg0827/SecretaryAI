"""Lola's live chat uses the company's chosen industry package (PR #277 review).

The selection is read for the token company only, carries no credentials,
and a failed lookup falls back to the default module without breaking chat.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.api.chat import ChatRequest, _industry_config, send_message
from test_lola_conversation_contract import ConversationDB, ConversationQuery


class CompanyQuery:
    def __init__(self, db):
        self.db, self.filters = db, []

    def select(self, columns):
        self.db.company_selects.append(columns)
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def limit(self, _count):
        return self

    def execute(self):
        if self.db.company_error:
            raise RuntimeError("companies unavailable")
        return SimpleNamespace(data=[
            row for row in self.db.companies
            if all(row.get(f) == v for f, v in self.filters)
        ])


class ChatDB(ConversationDB):
    def __init__(self, companies, company_error=False):
        super().__init__()
        self.companies, self.company_error, self.company_selects = companies, company_error, []

    def table(self, name):
        if name == "companies":
            return CompanyQuery(self)
        assert name == "conversations"
        return ConversationQuery(self)


COMPANIES = [
    {"id": "company-a", "industry_module": "food_import", "qbo_access_token": "enc-secret"},
    {"id": "company-b", "industry_module": "wholesale_distribution"},
]


async def _run(db, user):
    seen = {}

    async def fake_stream(*args):
        seen["stream_args"] = args
        yield "ok"

    classifier = AsyncMock(return_value="general_question")
    with patch("app.api.chat.classify_intent", new=classifier), \
         patch("app.api.chat._fetch_data_for_intent", new=AsyncMock(return_value={})), \
         patch("app.api.chat.build_query_context", return_value=""), \
         patch("app.api.chat.load_recent_summaries", return_value=[]), \
         patch("app.api.chat.load_account_memory", return_value=[]), \
         patch("app.api.chat.stream_chat", side_effect=fake_stream), \
         patch("app.api.chat.detect_action_in_response", return_value=None):
        response = await send_message(ChatRequest(message="How many cartons left?"),
                                      user=user, adapter=None, db=db)
        parts = [p async for p in response.body_iterator]
    body = "".join(p.decode() if isinstance(p, bytes) else p for p in parts)
    return classifier, seen, body


@pytest.mark.asyncio
async def test_chat_passes_the_token_companys_package_to_lola():
    db = ChatDB(COMPANIES)
    classifier, seen, body = await _run(db, {"sub": "alice", "company_id": "company-a", "role": "owner"})
    assert classifier.call_args.kwargs["company_config"] == {"industry_module": "food_import"}
    assert seen["stream_args"][4] == {"industry_module": "food_import"}
    # Only named, non-secret columns are read (the package, once, and the
    # reply language): never "*" or a token column, so no tokens reach the AI layer.
    assert db.company_selects.count("industry_module") == 1
    assert set(db.company_selects) <= {"industry_module", "preferred_language", "id,name,timezone"}
    assert '"done": true' in body


@pytest.mark.asyncio
async def test_other_tenant_gets_its_own_package():
    _, seen, _ = await _run(ChatDB(COMPANIES), {"sub": "bob", "company_id": "company-b", "role": "owner"})
    assert seen["stream_args"][4] == {"industry_module": "wholesale_distribution"}


@pytest.mark.asyncio
async def test_lookup_failure_falls_back_to_default_and_chat_still_answers():
    classifier, seen, body = await _run(ChatDB(COMPANIES, company_error=True),
                                        {"sub": "alice", "company_id": "company-a", "role": "owner"})
    assert classifier.call_args.kwargs["company_config"] is None
    assert seen["stream_args"][4] is None
    assert '"done": true' in body


def test_industry_config_ignores_missing_or_odd_rows():
    assert _industry_config(ChatDB([]), "company-z") is None
    assert _industry_config(ChatDB([{"id": "c", "industry_module": None}]), "c") is None
    assert _industry_config(ChatDB([{"id": "c", "industry_module": 7}]), "c") is None


def test_secretary_uses_the_selected_module():
    from app.ai.secretary import _get_module
    assert type(_get_module({"industry_module": "food_import"})).__name__ == "FoodImportModule"
    assert type(_get_module(None)).__name__ == "WholesaleDistributionModule"
