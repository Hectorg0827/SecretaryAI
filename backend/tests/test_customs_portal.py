"""Owners connect a customs portal; the browser only signs in and reads."""
from __future__ import annotations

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


@pytest.mark.asyncio
async def test_browser_cannot_reach_private_hosts():
    class Route:
        def __init__(self, url):
            self.request = SimpleNamespace(method="GET", url=url)
            self.result = None

        async def continue_(self):
            self.result = "sent"

        async def abort(self, _reason):
            self.result = "blocked"

    guard = SubmitGuard(host_allowed=lambda host: host == "portal.example.com")
    outside, inside = Route("https://portal.example.com/a"), Route("http://redis.internal:6379/")
    await guard.on_route(outside)
    await guard.on_route(inside)
    assert (outside.result, inside.result) == ("sent", "blocked")


@pytest.mark.asyncio
@pytest.mark.parametrize("landed", ["http://portal.example.com/", "https://inside.example.com/"])
async def test_no_password_is_typed_after_an_unsafe_redirect(landed):
    class Page:
        url = landed

        async def goto(self, *_a, **_k):
            return None

        async def wait_for_load_state(self, *_a, **_k):
            return None

        async def query_selector(self, *_a):
            raise AssertionError("the sign-in form must not be touched")

    workflow = CustomsPortalWorkflow()
    workflow.submit_guard = SubmitGuard(host_allowed=lambda host: host == "portal.example.com")
    with pytest.raises(RuntimeError):
        await workflow.run(Page(), {"portal_url": "https://portal.example.com/", "username": "u", "password": "p"})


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
