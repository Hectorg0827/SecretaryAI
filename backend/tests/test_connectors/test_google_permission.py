"""The mailbox and spreadsheet connectors use only the permission that was approved.

Uses the real Google library against a stand-in that, like Google, refuses a
renewal naming a permission it did not grant.
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httplib2
import pytest
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

from app.auth.oauth import GOOGLE_SCOPES
from app.connectors.gmail_connector import GmailConnector
from app.connectors.google_access import failure_reason
from app.connectors.google_sheets import GoogleSheetsConnector

SAVED = {"token": "short", "refresh_token": "lasting", "client_id": "c", "client_secret": "s",
         "token_uri": "https://oauth2.googleapis.com/token"}


@pytest.fixture
def google(monkeypatch):
    state = SimpleNamespace(status=200, reason="", renewals=0)

    def answer(self, uri, method="GET", body=None, headers=None, **_):
        def reply(status, data):
            return httplib2.Response({"status": status, "content-type": "application/json"}), json.dumps(data).encode()
        if urlsplit(uri).hostname == "oauth2.googleapis.com":
            state.renewals += 1
            text = body.decode() if isinstance(body, bytes) else body
            asked = parse_qs(text).get("scope", [""])[0].split()
            if not set(asked) <= set(GOOGLE_SCOPES.split()):
                return reply(400, {"error": "invalid_scope", "error_description": "Bad Request"})
            return reply(200, {"access_token": "renewed", "expires_in": 3600, "scope": GOOGLE_SCOPES})
        if state.status != 200:
            return reply(state.status, {"error": {"code": state.status, "message": "for owner@example.com",
                                                  "errors": [{"reason": state.reason, "message": "private"}]}})
        if urlsplit(uri).hostname == "sheets.googleapis.com":
            return reply(200, {"values": [["a"]]})
        if "/messages/" in uri:
            return reply(200, {"id": "m1", "threadId": "t", "snippet": "Hi", "payload": {"headers": []}})
        return reply(200, {"messages": [{"id": "m1"}], "resultSizeEstimate": 1})
    monkeypatch.setattr(httplib2.Http, "request", answer)
    return state


@pytest.mark.asyncio
async def test_the_mailbox_opens_with_the_approved_permission(google):
    mail = await GmailConnector(SAVED).get_recent_emails("in:inbox", 5)
    assert [m["id"] for m in mail] == ["m1"] and google.renewals == 1


@pytest.mark.asyncio
async def test_a_spreadsheet_opens_with_the_approved_permission(google):
    assert await GoogleSheetsConnector(SAVED).read_range("sheet", "A1") == [["a"]]
    assert google.renewals == 1


@pytest.mark.asyncio
async def test_the_log_names_googles_reason_but_no_private_text(google, caplog):
    google.status, google.reason = 403, "accessNotConfigured"
    with caplog.at_level(logging.WARNING), pytest.raises(HttpError):
        await GmailConnector(SAVED).get_recent_emails("in:inbox", 5)
    assert "Gmail read failed: HttpError 403 accessNotConfigured" in caplog.text
    assert "owner@example.com" not in caplog.text and "private" not in caplog.text


def test_failure_reasons_are_codes_only():
    assert failure_reason(RefreshError("x: y", {"error": "invalid_grant"})) == "RefreshError invalid_grant"
    assert failure_reason(RefreshError("x", {"error": "text with spaces"})) == "RefreshError"
    assert failure_reason(ValueError("secret")) == "ValueError"
