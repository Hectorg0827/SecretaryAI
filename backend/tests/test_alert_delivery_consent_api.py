"""Consent, phone verification, Telegram linking, settings API and signed inbound webhooks."""
import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.alert_delivery import consent, senders, store
from app.alert_delivery.providers import SendResult, twilio
from app.api import alert_channels, alert_webhooks
from app.api.deps import get_db
from app.auth.rbac import get_current_user
from alert_delivery_fakes import TELEGRAM_ON, TWILIO_ON, FakeDB, settings

S = settings(**TWILIO_ON, **TELEGRAM_ON, meta_whatsapp_app_secret="meta-secret",
             meta_whatsapp_verify_token="verify-me")


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def fake_send(settings_, channel, address, text, **kw):
        calls.append({"channel": channel, "address": address, "text": text, **kw})
        return SendResult(ok=True, provider_message_id="x")

    for module in (consent, alert_webhooks):
        monkeypatch.setattr(module, "send_direct_text", fake_send)
    for module in (alert_channels, alert_webhooks):
        monkeypatch.setattr(module, "get_settings", lambda: S)
    return calls


def make_client(db, company="co-a", user="user-a"):
    app = FastAPI()
    app.include_router(alert_channels.router, prefix="/api/alert-channels")
    app.include_router(alert_webhooks.router, prefix="/webhooks/alerts")
    app.dependency_overrides[get_current_user] = lambda: {"company_id": company, "sub": user, "role": "owner"}
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def code_from(calls):
    return next(word.rstrip(".") for word in calls[-1]["text"].split() if word.rstrip(".").isdigit())


# ── phone verification flow ──────────────────────────────────────────────────

def test_full_sms_opt_in_flow_and_consent_state(sent):
    db = FakeDB()
    client = make_client(db)
    started = client.post("/api/alert-channels/phone/start",
                          json={"channel": "sms", "phone": "+1 305 555 0123", "consent": True})
    assert started.status_code == 200, started.text
    assert sent[-1]["address"] == "+13055550123"
    point = db.tables["alert_contact_points"][0]
    assert point["status"] == "pending_verification" and point["consented_at"] is None
    stored = db.tables["alert_verification_codes"][0]
    code = code_from(sent)
    assert code not in json.dumps(stored)  # only the keyed hash is stored

    wrong = client.post("/api/alert-channels/phone/verify", json={"channel": "sms", "code": "000000"
                                                                  if code != "000000" else "111111"})
    assert wrong.status_code == 400
    ok = client.post("/api/alert-channels/phone/verify", json={"channel": "sms", "code": code})
    assert ok.status_code == 200 and ok.json()["status"] == "active"

    state = client.get("/api/alert-channels").json()
    sms = next(c for c in state["channels"] if c["channel"] == "sms")
    assert sms["available"] and sms["consent"]["status"] == "active"
    assert sms["consent"]["address"] == "+1•••0123"  # masked
    assert "+13055550123" not in json.dumps(state)
    assert any(r["action_type"] == "alert_channel.consent_granted" for r in db.tables["action_log"])

    reused = client.post("/api/alert-channels/phone/verify", json={"channel": "sms", "code": code})
    assert reused.status_code == 400


def test_consent_is_required_and_flags_off_refuse(sent, monkeypatch):
    client = make_client(FakeDB())
    no = client.post("/api/alert-channels/phone/start",
                     json={"channel": "sms", "phone": "+13055550123", "consent": False})
    assert no.status_code == 400 and sent == []
    monkeypatch.setattr(alert_channels, "get_settings", lambda: settings())
    off = client.post("/api/alert-channels/phone/start",
                      json={"channel": "whatsapp", "phone": "+13055550123", "consent": True})
    assert off.status_code == 409
    assert client.post("/api/alert-channels/telegram/link-code").status_code == 409


def test_code_requests_and_wrong_guesses_are_limited(sent):
    db = FakeDB()
    client = make_client(db)
    for _ in range(consent.MAX_CODES_PER_HOUR):
        assert client.post("/api/alert-channels/phone/start",
                           json={"channel": "sms", "phone": "+13055550123", "consent": True}).status_code == 200
    assert client.post("/api/alert-channels/phone/start",
                       json={"channel": "sms", "phone": "+13055550123", "consent": True}).status_code == 429
    good = code_from(sent)
    bad = "123456" if good != "123456" else "654321"
    for _ in range(consent.MAX_CODE_ATTEMPTS):
        client.post("/api/alert-channels/phone/verify", json={"channel": "sms", "code": bad})
    locked = client.post("/api/alert-channels/phone/verify", json={"channel": "sms", "code": good})
    assert locked.status_code == 429


def test_expired_code_is_refused():
    db = FakeDB()
    past = store.utcnow() - timedelta(minutes=30)
    db.tables["alert_verification_codes"] = [{
        "id": "c1", "company_id": "co-a", "user_id": "user-a", "channel": "sms", "purpose": "verify_phone",
        "code_hash": consent.code_hash(S, "123456"), "address": "+13055550123", "attempts": 0,
        "expires_at": (past + consent.CODE_TTL).isoformat(), "created_at": past.isoformat(),
    }]
    with pytest.raises(consent.ConsentError):
        consent.verify_phone_code(db, S, company_id="co-a", user_id="user-a", channel="sms", code="123456")


def test_codes_are_scoped_to_the_signed_in_user(sent):
    db = FakeDB()
    make_client(db, user="user-a").post("/api/alert-channels/phone/start",
                                        json={"channel": "sms", "phone": "+13055550123", "consent": True})
    code = code_from(sent)
    other = make_client(db, company="co-b", user="user-b").post(
        "/api/alert-channels/phone/verify", json={"channel": "sms", "code": code})
    assert other.status_code == 400
    assert db.tables["alert_contact_points"][0]["status"] == "pending_verification"


def test_preferences_validate_channels_and_revoke(sent):
    db = FakeDB({"alert_contact_points": [{"company_id": "co-a", "user_id": "user-a", "channel": "sms",
                                           "status": "active", "address": "+13055550123"}]})
    client = make_client(db)
    bad = client.put("/api/alert-channels/preferences",
                     json={"language": "es", "urgent_channels": ["pager"], "routine_channels": []})
    assert bad.status_code == 422
    ok = client.put("/api/alert-channels/preferences",
                    json={"language": "es", "urgent_channels": ["sms", "sms", "push"], "routine_channels": ["push"]})
    assert ok.json()["preferences"]["urgent_channels"] == ["sms", "push"]
    assert db.tables["alert_channel_preferences"][0]["company_id"] == "co-a"
    assert client.post("/api/alert-channels/sms/revoke").json()["status"] == "revoked"
    assert db.tables["alert_contact_points"][0]["revoked_via"] == "user"
    assert client.post("/api/alert-channels/push/revoke").status_code == 404


# ── inbound webhooks ─────────────────────────────────────────────────────────

def twilio_post(client, params, token="twilio-token"):
    url = "http://testserver/webhooks/alerts/twilio"
    sig = twilio.compute_signature(token, url, list(params.items()))
    return client.post("/webhooks/alerts/twilio", data=params, headers={"X-Twilio-Signature": sig})


def active_points():
    return [
        {"id": "p1", "company_id": "co-a", "user_id": "user-a", "channel": "sms", "status": "active",
         "address": "+13055550123"},
        {"id": "p2", "company_id": "co-b", "user_id": "user-b", "channel": "sms", "status": "active",
         "address": "+13055550123"},
        {"id": "p3", "company_id": "co-a", "user_id": "user-a", "channel": "whatsapp", "status": "active",
         "address": "+13055550123"},
    ]


def test_twilio_stop_requires_valid_signature_and_revokes_that_channel(sent):
    db = FakeDB({"alert_contact_points": active_points()})
    client = make_client(db)
    forged = client.post("/webhooks/alerts/twilio", data={"From": "+13055550123", "Body": "STOP"},
                         headers={"X-Twilio-Signature": "forged"})
    assert forged.status_code == 403
    assert all(p["status"] == "active" for p in db.tables["alert_contact_points"])

    ok = twilio_post(client, {"From": "+13055550123", "Body": " Stop "})
    assert ok.status_code == 200 and "<Response>" in ok.text
    statuses = {p["id"]: p["status"] for p in db.tables["alert_contact_points"]}
    assert statuses == {"p1": "revoked", "p2": "revoked", "p3": "active"}

    whatsapp = twilio_post(client, {"From": "whatsapp:+13055550123", "Body": "BAJA"})
    assert "<Message>" in whatsapp.text
    assert db.tables["alert_contact_points"][2]["status"] == "revoked"


def test_twilio_non_stop_text_changes_nothing(sent):
    db = FakeDB({"alert_contact_points": active_points()})
    twilio_post(make_client(db), {"From": "+13055550123", "Body": "please stop the shipment"})
    assert all(p["status"] == "active" for p in db.tables["alert_contact_points"])


def test_meta_webhook_verification_and_signed_stop(sent):
    db = FakeDB({"alert_contact_points": active_points()})
    client = make_client(db)
    assert client.get("/webhooks/alerts/meta-whatsapp",
                      params={"hub.mode": "subscribe", "hub.verify_token": "verify-me",
                              "hub.challenge": "abc"}).text == "abc"
    assert client.get("/webhooks/alerts/meta-whatsapp",
                      params={"hub.mode": "subscribe", "hub.verify_token": "no", "hub.challenge": "x"}
                      ).status_code == 403
    body = json.dumps({"entry": [{"changes": [{"value": {"messages": [
        {"from": "13055550123", "type": "text", "text": {"body": "STOP"}}]}}]}]}).encode()
    bad = client.post("/webhooks/alerts/meta-whatsapp", content=body,
                      headers={"X-Hub-Signature-256": "sha256=00"})
    assert bad.status_code == 403
    sig = "sha256=" + hmac.new(b"meta-secret", body, hashlib.sha256).hexdigest()
    ok = client.post("/webhooks/alerts/meta-whatsapp", content=body, headers={"X-Hub-Signature-256": sig})
    assert ok.json()["revoked"] == 1
    assert db.tables["alert_contact_points"][2]["status"] == "revoked"


def test_telegram_link_code_onboarding_and_stop(sent):
    db = FakeDB()
    client = make_client(db)
    link = client.post("/api/alert-channels/telegram/link-code").json()
    assert link["deep_link"] == f"https://t.me/LionBIAlertsBot?start={link['code']}"

    def update(text, chat_type="private"):
        return {"message": {"chat": {"id": 4242, "type": chat_type}, "text": text}}

    headers = {"X-Telegram-Bot-Api-Secret-Token": "tg-secret"}
    assert client.post("/webhooks/alerts/telegram", json=update(f"/start {link['code']}"),
                       headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 403
    group = client.post("/webhooks/alerts/telegram", json=update(f"/start {link['code']}", "group"), headers=headers)
    assert group.json() == {"ok": True} and "alert_contact_points" not in db.tables

    linked = client.post("/webhooks/alerts/telegram", json=update(f"/start {link['code']}"), headers=headers)
    assert linked.json()["linked"] is True
    point = db.tables["alert_contact_points"][0]
    assert (point["company_id"], point["user_id"], point["address"], point["status"]) == \
        ("co-a", "user-a", "4242", "active")
    again = client.post("/webhooks/alerts/telegram", json=update(f"/start {link['code']}"), headers=headers)
    assert again.json()["linked"] is False  # single use

    stop = client.post("/webhooks/alerts/telegram", json=update("/stop"), headers=headers)
    assert stop.json()["revoked"] == 1 and db.tables["alert_contact_points"][0]["status"] == "revoked"


def test_stop_keywords():
    for word in ("STOP", "stop", "Unsubscribe", "BAJA", "cancelar", "Alto.", "stópall"):
        assert consent.is_stop_message(word), word
    for word in ("stop the order", "", None, "hello"):
        assert not consent.is_stop_message(word)


async def test_direct_text_uses_meta_code_template(monkeypatch):
    seen = {}

    async def fake_template(settings_, **kw):
        seen.update(kw)
        return SendResult(ok=True)

    monkeypatch.setattr(senders.meta_whatsapp, "send_template", fake_template)
    s = settings(whatsapp_alert_provider="meta", meta_whatsapp_code_template="lion_code")
    assert (await senders.send_direct_text(s, "whatsapp", "+13055550123", "x", code="123456")).ok
    assert seen["template"] == "lion_code" and seen["parameters"] == ["123456"]


# ── review fix: a revocation cannot be undone by an older code ────────────────

def test_inbound_stop_invalidates_an_outstanding_phone_code(sent):
    db = FakeDB()
    client = make_client(db)
    client.post("/api/alert-channels/phone/start",
                json={"channel": "sms", "phone": "+13055550123", "consent": True})
    code = code_from(sent)
    assert twilio_post(client, {"From": "+13055550123", "Body": "STOP"}).status_code == 200
    late = client.post("/api/alert-channels/phone/verify", json={"channel": "sms", "code": code})
    assert late.status_code == 400
    point = db.tables["alert_contact_points"][0]
    assert point["status"] == "revoked" and point["revoked_via"] == "inbound_stop"


def test_user_revoke_invalidates_an_outstanding_telegram_link_code(sent):
    db = FakeDB({"alert_contact_points": [{"company_id": "co-a", "user_id": "user-a", "channel": "telegram",
                                           "status": "active", "address": "4242"}]})
    client = make_client(db)
    link = client.post("/api/alert-channels/telegram/link-code").json()
    client.post("/api/alert-channels/telegram/revoke")
    headers = {"X-Telegram-Bot-Api-Secret-Token": "tg-secret"}
    linked = client.post("/webhooks/alerts/telegram", headers=headers,
                         json={"message": {"chat": {"id": 4242, "type": "private"}, "text": f"/start {link['code']}"}})
    assert linked.json()["linked"] is False
    assert db.tables["alert_contact_points"][0]["status"] == "revoked"


def test_revocation_leaves_already_consumed_codes_untouched(sent):
    db = FakeDB()
    client = make_client(db)
    client.post("/api/alert-channels/phone/start",
                json={"channel": "sms", "phone": "+13055550123", "consent": True})
    client.post("/api/alert-channels/phone/verify", json={"channel": "sms", "code": code_from(sent)})
    used_at = db.tables["alert_verification_codes"][0]["consumed_at"]
    client.post("/api/alert-channels/sms/revoke")
    assert db.tables["alert_verification_codes"][0]["consumed_at"] == used_at
