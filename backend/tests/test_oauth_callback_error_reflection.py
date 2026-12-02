"""
A provider error code in an OAuth callback is never copied into our redirect
address or our logs as typed.

Ported from PR #108 (commit 098b971). Anyone can open
/auth/qbo/callback?error=... or /auth/gmail/callback?error=... . The value
used to be pasted into the redirect to the web app and into the log, so a
crafted link could add its own parameters to the Settings page address (for
example "qbo=connected") or forge extra log lines. It is now only a lookup key
into a fixed list of standard OAuth error codes; anything else becomes "error".
"""
from __future__ import annotations

import logging
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.main import app

CALLBACKS = [("/auth/qbo/callback", "qbo"), ("/auth/gmail/callback", "gmail")]


def _redirect_query(path: str, error: str) -> dict:
    response = TestClient(app, follow_redirects=False).get(path, params={"error": error})
    assert response.status_code in (302, 307), response.text
    return parse_qs(urlsplit(response.headers["location"]).query)


@pytest.mark.parametrize("path,flag", CALLBACKS)
def test_crafted_error_cannot_add_parameters_to_the_redirect(path, flag):
    query = _redirect_query(path, f"access_denied&{flag}=connected&next=https://evil.example")
    assert query[flag] == ["error"]
    assert query["reason"] == ["error"]
    assert "next" not in query


@pytest.mark.parametrize("path,flag", CALLBACKS)
def test_a_standard_error_code_is_still_passed_on(path, flag):
    query = _redirect_query(path, "access_denied")
    assert query[flag] == ["error"]
    assert query["reason"] == ["access_denied"]


@pytest.mark.parametrize("path,flag", CALLBACKS)
def test_crafted_error_text_never_reaches_the_log(path, flag, caplog):
    with caplog.at_level(logging.DEBUG):
        _redirect_query(path, "denied\nCRITICAL forged audit line")
    assert "forged audit line" not in caplog.text
