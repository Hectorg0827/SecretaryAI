"""Owners connect Shopify and parcel carriers with their own keys. No real service is contacted."""
from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.auth.jwt import create_access_token
from app.config import get_settings
from app.connectors.saved_keys import open_saved_keys
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.main import app
from app.middleware import module_guard
from lola_alert_fakes import FakeDB

BASE = "/api/company-connections"
SECRET = "synthetic-secret-value"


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
    real = module_guard.get_settings()
    monkeypatch.setattr(module_guard, "get_settings",
                        lambda: SimpleNamespace(**{**real.__dict__, "logistics_enabled": True}))
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def outside(monkeypatch):
    """Answer every outside request from ``state.answers`` and record it."""
    state = SimpleNamespace(answers={}, seen=[])

    def handle(request: httpx.Request) -> httpx.Response:
        state.seen.append(request)
        answer = state.answers.get(f"{request.url.host}{request.url.path}")
        if answer is None:
            raise httpx.ConnectError("offline")
        status, body = answer
        return httpx.Response(status, json=body)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handle)}))
    return state


def _company(db, company="tenant-a"):
    return next(r for r in db.tables["companies"] if r["id"] == company)


SHOP = "test-store.myshopify.com"
SCOPES = f"{SHOP}/admin/oauth/access_scopes.json"


def test_shopify_id_and_secret_are_checked_saved_encrypted_and_used(client, db, outside):
    outside.answers = {f"{SHOP}/admin/oauth/access_token": (200, {"access_token": "day-pass"}),
                       SCOPES: (200, {"access_scopes": [{"handle": "read_orders"}]})}
    reply = client.put(f"{BASE}/shopify", headers=_auth(), json={
        "shop_domain": f"https://{SHOP}/", "client_id": "cid", "client_secret": SECRET})
    assert reply.status_code == 200, reply.text
    form = parse_qs(outside.seen[0].content.decode())
    assert form["grant_type"] == ["client_credentials"]
    assert outside.seen[1].headers["X-Shopify-Access-Token"] == "day-pass"

    row = _company(db)
    assert SECRET not in json.dumps(db.tables) and "day-pass" not in json.dumps(db.tables)
    assert _company(db, "tenant-b") == {"id": "tenant-b"}

    cfg = dict(row)
    open_saved_keys(cfg, get_settings().secret_key)
    adapter = UnifiedDataAdapter(cfg)
    assert adapter._shopify._client_secret == SECRET

    shown = client.get(BASE, headers=_auth("sales_rep")).json()
    assert shown["shopify"] == {"connected": True, "shop_domain": SHOP}
    assert SECRET not in json.dumps(shown)


def test_older_shopify_token_still_works(client, db, outside):
    outside.answers = {SCOPES: (200, {"access_scopes": [{"handle": "read_orders"}]})}
    assert client.put(f"{BASE}/shopify", headers=_auth(), json={
        "shop_domain": SHOP, "access_token": SECRET}).status_code == 200
    assert outside.seen[0].headers["X-Shopify-Access-Token"] == SECRET


@pytest.mark.parametrize("answer,status,words", [
    ((401, {}), 400, "did not accept"),
    ((404, {}), 400, "no store at that address"),
    ((200, {"access_scopes": [{"handle": "read_products"}]}), 400, "cannot read orders"),
    ((500, {}), 503, "Nothing was saved"),
    (None, 503, "Nothing was saved"),
])
def test_unusable_shopify_keys_are_not_saved(client, db, outside, answer, status, words):
    outside.answers = {SCOPES: answer} if answer else {}
    reply = client.put(f"{BASE}/shopify", headers=_auth(),
                       json={"shop_domain": SHOP, "access_token": SECRET})
    assert reply.status_code == status and words in reply.json()["detail"]
    assert SECRET not in reply.text
    assert _company(db) == {"id": "tenant-a"}


@pytest.mark.parametrize("shop", ["evil.example.com", "a.myshopify.com.evil.test", "127.0.0.1",
                                  "user@x.myshopify.com", "x.myshopify.com/../..", ""])
def test_keys_are_only_ever_sent_to_a_shopify_store(client, outside, shop):
    assert client.put(f"{BASE}/shopify", headers=_auth(),
                      json={"shop_domain": shop, "access_token": SECRET}).status_code == 422
    assert outside.seen == []


CARRIERS = [("fedex", "apis.fedex.com/oauth/token"),
            ("ups", "onlinetools.ups.com/security/v1/oauth/token"),
            ("dhl", "api-eu.dhl.com/track/shipments")]


@pytest.mark.parametrize("carrier,url", CARRIERS)
def test_carrier_keys_are_checked_saved_and_removed(client, db, outside, carrier, url):
    outside.answers = {url: (404 if carrier == "dhl" else 200, {"access_token": "t"})}
    assert client.put(f"{BASE}/{carrier}", headers=_auth(),
                      json={"client_id": "cid", "client_secret": SECRET}).status_code == 200
    assert client.get(BASE, headers=_auth()).json()[carrier] == {"connected": True}
    assert "cid" not in [v for v in _company(db).values()]
    assert client.delete(f"{BASE}/{carrier}", headers=_auth()).status_code == 200
    assert client.get(BASE, headers=_auth()).json()[carrier] == {"connected": False}


@pytest.mark.parametrize("carrier,url", CARRIERS)
def test_refused_carrier_keys_are_not_saved(client, db, outside, carrier, url):
    outside.answers = {url: (401, {})}
    assert client.put(f"{BASE}/{carrier}", headers=_auth(),
                      json={"client_id": "cid", "client_secret": SECRET}).status_code == 400
    assert _company(db) == {"id": "tenant-a"}


@pytest.mark.parametrize("role", ["manager", "back_office", "sales_rep", "viewer"])
def test_only_the_owner_connects_or_disconnects(client, outside, role):
    assert client.put(f"{BASE}/dhl", headers=_auth(role), json={"client_id": "x"}).status_code == 403
    assert client.delete(f"{BASE}/dhl", headers=_auth(role)).status_code == 403
    assert outside.seen == []


def test_fedex_parcel_shows_scans_place_and_delivery_date(client, outside):
    outside.answers = {
        "apis.fedex.com/oauth/token": (200, {"access_token": "t"}),
        "apis.fedex.com/track/v1/trackingnumbers": (200, {"output": {"completeTrackResults": [{"trackResults": [{
            "latestStatusDetail": {"code": "IT", "description": "In transit", "scanLocation": {"city": "MEMPHIS"}},
            "dateAndTimes": [{"type": "ACTUAL_PICKUP", "dateTime": "2026-12-20"},
                             {"type": "ESTIMATED_DELIVERY", "dateTime": "2026-12-24"}],
            "scanEvents": [{"date": "2026-12-21", "eventDescription": "Departed",
                            "scanLocation": {"city": "MIAMI"}}]}]}]}})}
    client.put(f"{BASE}/fedex", headers=_auth(), json={"client_id": "c", "client_secret": SECRET})
    reply = client.post(f"{BASE}/track", headers=_auth("back_office"), json={"tracking_number": "1234 5678 9012"})
    body = reply.json()
    assert (body["carrier"], body["description"], body["last_location"], body["estimated_delivery"]) == (
        "fedex", "In transit", "MEMPHIS", "2026-12-24")
    assert body["events"] == [{"timestamp": "2026-12-21", "location": "MIAMI", "description": "Departed"}]
    assert json.loads(outside.seen[-1].content)["includeDetailedScans"] is True


def test_tracking_without_keys_or_with_a_failure_never_invents_a_status(client, outside):
    ask = {"tracking_number": "1Z999AA10123456784"}
    assert client.post(f"{BASE}/track", headers=_auth(), json=ask).json()["status"] == "credentials_not_configured"
    outside.answers = {"onlinetools.ups.com/security/v1/oauth/token": (200, {"access_token": "t"})}
    client.put(f"{BASE}/ups", headers=_auth(), json={"client_id": "c", "client_secret": SECRET})
    failed = client.post(f"{BASE}/track", headers=_auth(), json=ask).json()
    assert failed["status"] == "error" and failed["events"] == []
    assert "http" not in failed["description"]


@pytest.mark.parametrize("number", ["1Z/../../x?y=1", "12345678&a=b", "ñññññññññ"])
def test_odd_tracking_numbers_are_refused(client, outside, number):
    assert client.post(f"{BASE}/track", headers=_auth(),
                       json={"tracking_number": number, "carrier": "ups"}).status_code == 422
    assert outside.seen == []


def test_an_unreadable_saved_key_counts_as_not_connected():
    cfg = {"shopify_shop_domain": SHOP, "shopify_access_token": "not-encrypted", "dhl_api_key": "bad"}
    open_saved_keys(cfg, get_settings().secret_key)
    assert UnifiedDataAdapter(cfg)._shopify is None
    assert cfg["dhl_api_key"] == ""


@pytest.mark.parametrize("role", ["warehouse", "sales_rep", "viewer"])
def test_roles_without_logistics_cannot_look_up_parcels(client, outside, role):
    assert client.post(f"{BASE}/track", headers=_auth(role),
                       json={"tracking_number": "123456789012"}).status_code == 403


def test_parcel_lookup_follows_the_logistics_switch(client, outside, monkeypatch):
    monkeypatch.setattr(module_guard, "get_settings", lambda: SimpleNamespace(logistics_enabled=False))
    assert client.post(f"{BASE}/track", headers=_auth(),
                       json={"tracking_number": "123456789012"}).status_code == 403
    assert client.get(BASE, headers=_auth()).status_code == 200  # connecting is not part of Logistics
