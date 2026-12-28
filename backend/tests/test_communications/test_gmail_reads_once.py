"""Google allows about 100 full emails a minute, so none is downloaded twice."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import httplib2
import pytest
from fastapi.testclient import TestClient
from googleapiclient.errors import HttpError

from app.api import communications
from app.api.deps import get_adapter, get_db
from app.auth.jwt import create_access_token
from app.connectors.gmail_connector import GmailConnector
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.main import app

from .test_communications_api import CO_A, OWNER_A, FakeDB

SAVED = {"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s",
         "token_uri": "https://oauth2.googleapis.com/token"}


@pytest.fixture
def gmail(monkeypatch):
    """A stand-in mailbox that counts what it is asked for."""
    box = SimpleNamespace(ids=[f"m{n}" for n in range(60)], full=[], lists=0, refusals=0)

    def answer(self, uri, method="GET", body=None, headers=None, **_):
        def reply(status, data):
            return httplib2.Response({"status": status, "content-type": "application/json"}), json.dumps(data).encode()
        url = urlsplit(uri)
        if url.hostname == "oauth2.googleapis.com":
            return reply(200, {"access_token": "new", "expires_in": 3600})
        if box.refusals:
            box.refusals -= 1
            return reply(403, {"error": {"code": 403, "message": "slow down", "errors": [{"reason": "rateLimitExceeded"}]}})
        if url.path.endswith("/messages"):
            box.lists += 1
            wanted = int(parse_qs(url.query)["maxResults"][0])
            found = box.ids[:wanted]
            return reply(200, {"messages": [{"id": i} for i in found]} if found else {"resultSizeEstimate": 0})
        message = url.path.rsplit("/", 1)[-1]
        box.full.append(message)
        return reply(200, {"id": message, "snippet": "Hi", "payload": {"headers": [
            {"name": "From", "value": "Ana <ana@x.com>"}, {"name": "Subject", "value": f"About {message}"}]}})
    monkeypatch.setattr(httplib2.Http, "request", answer)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    return box


@pytest.fixture
def env(gmail, monkeypatch):
    db = FakeDB()

    def adapter():   # a new one for every request, as in the app
        made = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
        made._gmail, made._outlook = GmailConnector(SAVED), None
        return made
    monkeypatch.setattr(communications, "get_ai_call", lambda *a, **k: None)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_adapter] = adapter
    token = create_access_token({"sub": OWNER_A, "company_id": CO_A, "role": "owner"})
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    yield SimpleNamespace(db=db, sync=lambda: client.post("/api/communications/triage/sync", json={"max_results": 25}))
    for dep in (get_db, get_adapter):
        app.dependency_overrides.pop(dep, None)


def test_checking_again_downloads_only_new_emails(env, gmail):
    assert [env.sync().json()["created"] for _ in range(4)] == [25, 25, 10, 0]
    assert sorted(gmail.full) == sorted(gmail.ids)                       # each one exactly once
    rows = env.db.tables["email_triage"]
    assert len(rows) == 60 and all(r["subject"] == f"About {r['provider_message_id']}" for r in rows)


def test_new_mail_arriving_between_old_mail_is_read_once(env, gmail):
    env.sync()
    gmail.full.clear()
    gmail.ids[3:3] = ["fresh1", "fresh2"]
    assert env.sync().json()["created"] == 25
    assert len(gmail.full) == len(set(gmail.full)) and {"fresh1", "fresh2"} <= set(gmail.full)
    assert not set(gmail.full) & {f"m{n}" for n in range(25)}


def test_a_short_slow_down_is_waited_out(env, gmail):
    gmail.refusals = 2
    assert env.sync().json()["created"] == 25


def test_a_long_slow_down_is_explained_and_saves_nothing(env, gmail):
    gmail.refusals = 99
    answer = env.sync()
    assert answer.status_code == 503 and "Wait a minute" in answer.json()["detail"]
    assert not env.db.tables.get("email_triage")


@pytest.mark.asyncio
async def test_counting_downloads_nothing(gmail):
    assert await GmailConnector(SAVED).count_emails("is:unread", 50) == 50
    gmail.ids.clear()
    assert await GmailConnector(SAVED).count_emails("is:unread", 50) == 0
    assert gmail.full == [] and gmail.lists == 2
    gmail.refusals = 99
    with pytest.raises(HttpError):
        await GmailConnector(SAVED).count_emails("is:unread", 50)


@pytest.mark.asyncio
@pytest.mark.parametrize("pages, up_to, expected", [
    ([{"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "n"}, {"messages": [{"id": "c"}]}], 50, 3),
    ([{"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "n"}, {"messages": [{"id": "c"}], "nextPageToken": "o"}], 3, 3),
    ([{"messages": [{"id": "a"}], "nextPageToken": "n"}, {"messages": [{"id": "a"}], "nextPageToken": "n"}], 5, None),
    ([{"error": "odd"}], 5, None),
])
async def test_counting_follows_every_page(pages, up_to, expected):
    service = MagicMock()
    service.users().messages().list().execute.side_effect = pages
    mail = GmailConnector(SAVED)
    mail._service = service
    if expected is None:
        with pytest.raises(ValueError):
            await mail.count_emails("is:unread", up_to)
    else:
        assert await mail.count_emails("is:unread", up_to) == expected
        assert service.users().messages().list.call_args.kwargs["pageToken"] == "n"
