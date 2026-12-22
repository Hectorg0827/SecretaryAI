"""
First registration with the desktop app's one-time code.

The desktop app starts the helper with SECRETARY_REGISTRATION_CODE. The helper
redeems it once at /api/connectors/register-with-code (no user token), keeps
the connector token, and never logs the code. A refused code stops the helper
instead of retrying forever. Offline: the cloud is an httpx MockTransport.
"""
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from connector import main as connector_main      # noqa: E402
from connector.config import ConnectorConfig      # noqa: E402

CODE = "lbrc_" + "A" * 43
COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith(("SECRETARY_", "CONDUCTOR_")):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SECRETARY_STATE_DIR", str(tmp_path / "SecretaryAI"))
    monkeypatch.setenv("SECRETARY_CLOUD_URL", "https://api.example.test")
    monkeypatch.setenv("SECRETARY_COMPANY_ID", COMPANY)
    monkeypatch.setenv("SECRETARY_REGISTRATION_CODE", CODE)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _cloud(monkeypatch, handler):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(
        connector_main, "_client",
        lambda cfg: httpx.AsyncClient(base_url=cfg.cloud_url, transport=httpx.MockTransport(record)),
    )
    return seen


def test_the_code_is_read_once_and_removed_from_the_environment(env):
    cfg = ConnectorConfig()
    assert cfg.registration_code == CODE
    assert "SECRETARY_REGISTRATION_CODE" not in os.environ


def test_first_registration_redeems_the_code_without_a_user_token(env, monkeypatch, caplog):
    seen = _cloud(monkeypatch, lambda r: httpx.Response(
        200, json={"registration_id": "reg-1", "connector_token": "tok-1"}))
    cfg = ConnectorConfig()
    with caplog.at_level(logging.DEBUG):
        asyncio.run(connector_main.Connector(cfg)._register_with_retry())

    (request,) = seen
    assert request.url.path == "/api/connectors/register-with-code"
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    assert body["registration_code"] == CODE and body["company_id"] == COMPANY
    assert "install_secret" not in body
    assert cfg.is_registered and cfg.registration_code == ""
    assert json.loads(cfg.state_file.read_text())["connector_token"] == "tok-1"
    assert CODE not in caplog.text


def test_a_refused_code_stops_instead_of_retrying_forever(env, monkeypatch, caplog):
    seen = _cloud(monkeypatch, lambda r: httpx.Response(403, json={"detail": "not valid"}))
    cfg = ConnectorConfig()
    with pytest.raises(connector_main.RegistrationRefused):
        asyncio.run(connector_main.Connector(cfg)._register_with_retry())
    assert len(seen) == 1
    assert not cfg.is_registered
    assert CODE not in caplog.text


def test_a_network_error_keeps_the_code_for_the_retry(env, monkeypatch):
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, json={"registration_id": "reg-2", "connector_token": "tok-2"})

    _cloud(monkeypatch, flaky)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(connector_main.asyncio, "sleep", no_sleep)
    cfg = ConnectorConfig()
    asyncio.run(connector_main.Connector(cfg)._register_with_retry())
    assert calls["n"] == 2 and cfg.is_registered


def test_an_already_registered_helper_does_not_spend_the_code(env, monkeypatch):
    seen = _cloud(monkeypatch, lambda r: httpx.Response(500))
    cfg = ConnectorConfig()
    cfg.save_token("tok-old", "reg-old")
    asyncio.run(connector_main.Connector(cfg)._register_with_retry())
    assert seen == []
