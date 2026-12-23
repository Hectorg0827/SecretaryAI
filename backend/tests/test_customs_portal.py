"""Owners connect a customs portal; the browser only signs in and reads."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import customs_portal
from app.api.deps import get_db
from app.auth.jwt import create_access_token
from app.config import get_settings
from app.connectors.customs_portal_login import clean_portal_url, opened
from app.main import app
from app.middleware import module_guard
from app.playwright_runner import public_only_proxy, runner
from app.playwright_runner.submit_guard import SubmitGuard
from app.playwright_runner.workflows.customs_portal import CustomsPortalWorkflow
from app.safety.kill_switch import AutomationPausedError
from app.utils.public_host import is_public_address, is_public_host
from lola_alert_fakes import FakeDB

URL = "/api/logistics/customs-portal"
BODY = {"name": "Broker", "url": "https://portal.example.test/login", "username": "synthetic-user",
        "password": "synthetic-password"}


def _auth(role="owner", company="tenant-a"):
    token = create_access_token({"sub": f"user-{role}", "company_id": company, "role": role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def db():
    return FakeDB(companies=[{"id": "tenant-a"}, {"id": "tenant-b"}])


@pytest.fixture
def client(db, monkeypatch):
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr("app.utils.rate_limiter.RedisRateLimiter.is_allowed", lambda *a: True)
    monkeypatch.setattr(customs_portal, "is_public_host", lambda host: True)
    real = module_guard.get_settings()
    monkeypatch.setattr(module_guard, "get_settings",
                        lambda: SimpleNamespace(**{**real.__dict__, "logistics_enabled": True}))
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


def test_save_check_and_disconnect(client, db, monkeypatch):
    seen = []

    async def read(company, login):
        seen.append((company["id"], login))
        return {"shipments": [{"Container": "MSCU1", "Status": "Released"}], "signed_in": True}

    monkeypatch.setattr(customs_portal, "_read_portal", read)
    assert client.post(f"{URL}/check", headers=_auth()).status_code == 409
    assert client.put(URL, headers=_auth(), json=BODY).status_code == 200
    assert "synthetic-" not in json.dumps(db.tables)
    status = client.get(URL, headers=_auth("back_office"))
    assert status.json() == {"connected": True, "name": "Broker", "host": "portal.example.test"}
    assert client.get(URL, headers=_auth(company="tenant-b")).json()["connected"] is False

    result = client.post(f"{URL}/check", headers=_auth("back_office")).json()
    assert result == {"signed_in": True, "rows": [{"Container": "MSCU1", "Status": "Released"}]}
    assert seen == [("tenant-a", {"portal_url": BODY["url"], "username": BODY["username"],
                                  "password": BODY["password"]})]
    assert client.delete(URL, headers=_auth()).status_code == 200
    assert client.get(URL, headers=_auth()).json()["connected"] is False


@pytest.mark.parametrize("error,status", [(RuntimeError("https://portal/secret"), 502),
                                          (AutomationPausedError("tenant-a", "browser", "company"), 423)])
def test_a_failed_check_is_an_error_not_an_empty_list(client, monkeypatch, error, status):
    async def read(*_a):
        raise error

    monkeypatch.setattr(customs_portal, "_read_portal", read)
    client.put(URL, headers=_auth(), json=BODY)
    reply = client.post(f"{URL}/check", headers=_auth())
    assert reply.status_code == status and "secret" not in reply.text


@pytest.mark.parametrize("role", ["manager", "back_office", "sales_rep", "viewer"])
def test_only_the_owner_connects(client, db, role):
    assert client.put(URL, headers=_auth(role), json=BODY).status_code == 403
    assert client.delete(URL, headers=_auth(role)).status_code == 403
    assert db.tables["companies"][0] == {"id": "tenant-a"}


@pytest.mark.parametrize("url", [
    "http://portal.example.com", "https://localhost/x", "https://api.railway.internal/x",
    "https://169.254.169.254/latest", "https://[::1]/", "https://user:pw@portal.example.com",
    "https://portal.example.com:8443/", "file:///etc/passwd", "portal.example.com"])
def test_unsafe_portal_addresses_are_refused(client, db, url):
    assert client.put(URL, headers=_auth(), json={**BODY, "url": url}).status_code == 422
    assert db.tables["companies"][0] == {"id": "tenant-a"}


def test_a_name_that_leads_to_a_private_address_is_refused(client, monkeypatch):
    monkeypatch.setattr(customs_portal, "is_public_host", lambda host: False)
    assert client.put(URL, headers=_auth(), json=BODY).status_code == 422


def test_public_address_rule(monkeypatch):
    assert is_public_address("8.8.8.8")
    for private in ("10.0.0.1", "127.0.0.1", "169.254.169.254", "100.64.0.1", "fd12::1", "::1", "x"):
        assert not is_public_address(private)
    monkeypatch.setattr("app.utils.public_host.socket.getaddrinfo",
                        lambda *a, **k: [(0, 0, 0, "", ("8.8.8.8", 443)), (0, 0, 0, "", ("10.0.0.1", 443))])
    assert not is_public_host("mixed.example.com")


def test_saved_login_must_be_readable():
    with pytest.raises(ValueError):
        opened({"customs_portal_url": BODY["url"], "customs_portal_password": "plain"}, get_settings().secret_key)
    assert clean_portal_url(" https://portal.example.com/a ") == "https://portal.example.com/a"


async def _ask_proxy(request: str) -> bytes:
    server, url = await public_only_proxy.start_public_only_proxy()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", int(url.rsplit(":", 1)[1]))
        writer.write(f"{request}\r\nHost: x\r\n\r\n".encode() + b"hello")
        reply = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        if b" 200 " in reply:
            reply += await asyncio.wait_for(reader.readexactly(5), 5)
        writer.close()
        return reply
    finally:
        server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("request_line,resolved", [
    ("CONNECT redis.example.com:443 HTTP/1.1", ["10.0.0.5"]),
    ("CONNECT mixed.example.com:443 HTTP/1.1", ["8.8.8.8", "169.254.169.254"]),
    ("CONNECT site.example.com:6379 HTTP/1.1", ["8.8.8.8"]),
    ("GET http://site.example.com/ HTTP/1.1", ["8.8.8.8"]),
    ("nonsense", ["8.8.8.8"])])
async def test_browser_connections_to_anything_but_public_https_are_refused(monkeypatch, request_line, resolved):
    async def lookup(*_a, **_k):
        return [(0, 0, 0, "", (address, 443)) for address in resolved]

    real, contacted = asyncio.open_connection, []

    async def connect(host, port, **kw):
        if port == 443:
            contacted.append(host)
            raise AssertionError("must not connect")
        return await real(host, port, **kw)

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    monkeypatch.setattr(asyncio, "open_connection", connect)
    assert b" 403 " in await _ask_proxy(request_line)
    assert contacted == []


@pytest.mark.asyncio
async def test_browser_is_connected_to_the_exact_address_that_was_checked(monkeypatch):
    async def echo(reader, writer):
        writer.write(await reader.read(5))
        await writer.drain()

    site = await asyncio.start_server(echo, "127.0.0.1", 0)
    real, contacted = asyncio.open_connection, []

    async def lookup(*_a, **_k):
        return [(0, 0, 0, "", ("8.8.8.8", 443))]

    async def connect(host, port, **kw):
        if port != 443:
            return await real(host, port, **kw)
        contacted.append(host)
        return await real("127.0.0.1", site.sockets[0].getsockname()[1], **kw)

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    monkeypatch.setattr(asyncio, "open_connection", connect)
    assert (await _ask_proxy("CONNECT site.example.com:443 HTTP/1.1")).endswith(b"hello")
    assert contacted == ["8.8.8.8"]
    site.close()


@pytest.mark.asyncio
async def test_no_password_is_typed_on_an_insecure_page():
    class Page:
        url = "http://portal.example.com/"

        async def goto(self, *_a, **_k):
            return None

        async def wait_for_load_state(self, *_a, **_k):
            return None

        async def query_selector(self, *_a):
            raise AssertionError("the sign-in form must not be touched")

    with pytest.raises(RuntimeError):
        await CustomsPortalWorkflow().run(Page(), {"portal_url": "https://portal.example.com/", "username": "u",
                                                   "password": "p"})


def test_password_is_saved_exactly_as_typed(client, db):
    assert client.put(URL, headers=_auth(), json={**BODY, "name": " Broker ", "password": " spaced "}).status_code == 200
    row = db.tables["companies"][0]
    assert row["customs_portal_name"] == "Broker"
    assert opened(row, get_settings().secret_key)["password"] == " spaced "
    assert client.put(URL, headers=_auth(), json={**BODY, "name": "  "}).status_code == 422


def test_runner_uses_only_names_the_real_browser_package_has():
    """Other tests replace the package, which once hid an import that never worked."""
    pytest.importorskip("playwright")
    script = ("import re, pathlib, playwright.async_api as real\n"
              "text = pathlib.Path('app/playwright_runner/runner.py').read_text()\n"
              "names = re.findall(r'from playwright.async_api import (.+)', text)\n"
              "assert names\n"
              "missing = [n for line in names for n in re.split(r',\\s*', line.split('#')[0].strip()) if not hasattr(real, n)]\n"
              "assert not missing, missing\n")
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                          cwd=__file__.rsplit("/tests/", 1)[0])
    assert done.returncode == 0, done.stderr


@pytest.mark.asyncio
async def test_nothing_can_be_sent_once_the_sign_in_page_is_left():
    guard = SubmitGuard()
    async with guard.login_phase():
        assert guard.allows("POST")
        guard.login_page_left()
        assert not guard.allows("POST")
        assert guard.allows("GET")
    async with guard.login_phase():
        assert guard.allows("POST")


def test_disconnect_deletes_only_that_companys_saved_session(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path / "state")
    runner.STATE_DIR.mkdir()
    outside = tmp_path / "x.json"
    for path in (runner._state_file("a"), runner._state_file("b"), outside):
        path.write_text("{}")
    runner.forget_sign_in("../x")
    runner.forget_sign_in("a")
    assert outside.exists() and runner._state_file("b").exists() and not runner._state_file("a").exists()
