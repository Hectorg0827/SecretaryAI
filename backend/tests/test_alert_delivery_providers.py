"""Provider adapters (httpx mocked), signatures, templates and channel flags."""
import base64
import hashlib
import hmac
import json

import httpx

from app.alert_delivery import channels
from app.alert_delivery.providers import meta_whatsapp, telegram, twilio
from app.alert_delivery.templates import render_alert
from alert_delivery_fakes import TELEGRAM_ON, TWILIO_ON, settings


def transport(status, payload, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=payload)
    return httpx.MockTransport(handler)


# ── flags: everything off by default ─────────────────────────────────────────

def test_real_config_defaults_keep_every_outside_channel_off(monkeypatch):
    from app.config import Settings
    for name in ("SMS_ALERTS_ENABLED", "WHATSAPP_ALERTS_ENABLED", "TELEGRAM_ALERTS_ENABLED", "EMAIL_ALERTS_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=None)
    assert (s.sms_alerts_enabled, s.whatsapp_alerts_enabled, s.telegram_alerts_enabled, s.email_alerts_enabled) \
        == (False, False, False, False)
    for channel in ("sms", "whatsapp", "telegram", "email"):
        assert channels.channel_enabled(s, channel) is False


def test_flag_alone_is_not_enough_without_provider_keys():
    assert not channels.channel_enabled(settings(sms_alerts_enabled=True), "sms")
    assert channels.channel_enabled(settings(**TWILIO_ON), "sms")
    meta = settings(whatsapp_alerts_enabled=True, whatsapp_alert_provider="meta",
                    meta_whatsapp_access_token="t", meta_whatsapp_phone_number_id="1",
                    meta_whatsapp_app_secret="s")
    assert not channels.channel_enabled(meta, "whatsapp")  # no approved template configured
    meta.meta_whatsapp_alert_template = "lion_alert"
    assert channels.channel_enabled(meta, "whatsapp")
    assert channels.channel_enabled(settings(**TELEGRAM_ON), "telegram")


def test_phone_normalization_and_masking():
    assert channels.normalize_phone("+1 (305) 555-0123") == "+13055550123"
    assert channels.normalize_phone("0034 600 123 456") == "+34600123456"
    assert channels.normalize_phone("3055550123") is None
    assert channels.normalize_phone("+1305555012x") is None
    assert channels.mask_address("sms", "+13055550123") == "+1•••0123"


def test_templates_are_bilingual_bounded_and_strip_control_characters():
    en = render_alert("sms", "en", "urgent", "Malta\u202e low", "x" * 2000)
    assert en["text"].startswith("Lion BI URGENT: Malta  low") or "URGENT" in en["text"]
    assert "\u202e" not in en["text"] and len(en["text"]) <= 480
    assert "Reply STOP" in en["text"]
    es = render_alert("whatsapp", "es", "routine", "Stock bajo", "Malta")
    assert "Aviso" in es["text"] and "STOP" in es["text"]


# ── Twilio ───────────────────────────────────────────────────────────────────

async def test_twilio_sms_success_uses_form_and_basic_auth():
    seen = []
    result = await twilio.send_message(settings(**TWILIO_ON), channel="sms", to="+13055550123", body="hi",
                                       transport=transport(201, {"sid": "SM1"}, seen))
    assert result.ok and result.provider_message_id == "SM1"
    form = dict(x.split("=") for x in seen[0].content.decode().split("&"))
    assert form["To"] == "%2B13055550123" and form["From"] == "%2B13055550100"
    assert seen[0].headers["Authorization"].startswith("Basic ")


async def test_twilio_whatsapp_prefix_and_opt_out_and_retry_classification():
    seen = []
    await twilio.send_message(settings(**TWILIO_ON), channel="whatsapp", to="+13055550123",
                              content_sid="HXalert", content_variables={"1": "t"},
                              transport=transport(201, {"sid": "SM2"}, seen))
    assert "whatsapp%3A%2B13055550123" in seen[0].content.decode()
    stopped = await twilio.send_message(settings(**TWILIO_ON), channel="sms", to="+1", body="x",
                                        transport=transport(400, {"code": 21610}))
    assert not stopped.ok and stopped.recipient_opted_out and not stopped.retryable
    busy = await twilio.send_message(settings(**TWILIO_ON), channel="sms", to="+1", body="x",
                                     transport=transport(503, {}))
    assert busy.retryable and busy.error_code == "http_503"


def test_twilio_signature_matches_documented_algorithm():
    url = "https://api.example.com/webhooks/alerts/twilio"
    params = [("From", "+13055550123"), ("Body", "STOP")]
    expected = base64.b64encode(hmac.new(b"tok", (url + "BodySTOPFrom+13055550123").encode(),
                                         hashlib.sha1).digest()).decode()
    assert twilio.compute_signature("tok", url, params) == expected
    assert twilio.verify_signature("tok", url, params, expected)
    assert not twilio.verify_signature("tok", url, params, "bad")
    assert not twilio.verify_signature("", url, params, expected)


# ── Meta WhatsApp Cloud API ──────────────────────────────────────────────────

async def test_meta_sends_only_approved_templates():
    s = settings(meta_whatsapp_access_token="tok", meta_whatsapp_phone_number_id="999")
    missing = await meta_whatsapp.send_template(s, to="+1305", template="", language="en", parameters=[])
    assert missing.error_code == "template_not_configured"
    seen = []
    ok = await meta_whatsapp.send_template(
        s, to="+13055550123", template="lion_alert", language="es", parameters=["T", "B"],
        transport=transport(200, {"messages": [{"id": "wamid.1"}]}, seen))
    assert ok.ok and ok.provider_message_id == "wamid.1"
    body = json.loads(seen[0].content)
    assert body["to"] == "13055550123" and body["type"] == "template"
    assert body["template"]["language"]["code"] == "es"
    assert seen[0].url.path == "/v21.0/999/messages"
    blocked = await meta_whatsapp.send_template(
        s, to="+1", template="t", language="en", parameters=[],
        transport=transport(400, {"error": {"code": 131050}}))
    assert blocked.recipient_opted_out


def test_meta_signature_and_inbound_parsing():
    raw = b'{"x":1}'
    sig = "sha256=" + hmac.new(b"secret", raw, hashlib.sha256).hexdigest()
    assert meta_whatsapp.verify_signature("secret", raw, sig)
    assert not meta_whatsapp.verify_signature("secret", raw + b" ", sig)
    assert not meta_whatsapp.verify_signature("", raw, sig)
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "13055550123", "type": "text", "text": {"body": "STOP"}},
        {"from": "bad", "type": "text", "text": {"body": "STOP"}},
        {"from": "13055550124", "type": "image"},
    ]}}]}]}
    assert meta_whatsapp.inbound_texts(payload) == [("+13055550123", "STOP")]


# ── Telegram ─────────────────────────────────────────────────────────────────

async def test_telegram_plain_text_and_blocked_bot():
    seen = []
    ok = await telegram.send_message(settings(**TELEGRAM_ON), chat_id="42", text="<b>x</b>",
                                     transport=transport(200, {"ok": True, "result": {"message_id": 7}}, seen))
    assert ok.ok and ok.provider_message_id == "7"
    sent = json.loads(seen[0].content)
    assert "parse_mode" not in sent and sent["chat_id"] == "42"
    blocked = await telegram.send_message(settings(**TELEGRAM_ON), chat_id="42", text="x",
                                          transport=transport(403, {"ok": False}))
    assert blocked.recipient_opted_out and not blocked.retryable
    assert telegram.verify_secret("s", "s") and not telegram.verify_secret("", "") and not telegram.verify_secret("s", "t")


# ── review fixes: WhatsApp templates via Twilio, 63016 is not an opt-out ─────

async def test_twilio_whatsapp_uses_only_approved_content_template():
    seen = []
    missing = await twilio.send_message(settings(**TWILIO_ON), channel="whatsapp", to="+13055550123",
                                        body="free text", transport=transport(201, {"sid": "SM"}, seen))
    assert not missing.ok and missing.error_code == "template_not_configured" and not missing.retryable
    assert seen == []  # nothing sent without a template
    await twilio.send_message(settings(**TWILIO_ON), channel="whatsapp", to="+13055550123",
                              content_sid="HXalert", content_variables={"1": "Malta", "2": "low"},
                              transport=transport(201, {"sid": "SM"}, seen))
    from urllib.parse import parse_qs
    form = parse_qs(seen[0].content.decode())
    assert form["ContentSid"] == ["HXalert"] and "Body" not in form
    assert json.loads(form["ContentVariables"][0]) == {"1": "Malta", "2": "low"}


async def test_twilio_63016_is_a_delivery_failure_not_an_opt_out():
    result = await twilio.send_message(settings(**TWILIO_ON), channel="sms", to="+1", body="x",
                                       transport=transport(400, {"code": 63016}))
    assert not result.ok and result.error_code == "twilio_63016"
    assert result.recipient_opted_out is False


def test_twilio_whatsapp_channel_needs_alert_content_template():
    s = settings(**TWILIO_ON)
    assert channels.channel_enabled(s, "whatsapp")
    s.twilio_whatsapp_alert_content_sid = ""
    assert not channels.channel_enabled(s, "whatsapp")
    assert channels.channel_enabled(s, "sms")


async def test_whatsapp_senders_pass_template_sids(monkeypatch):
    from app.alert_delivery import senders
    from app.alert_delivery.providers import SendResult
    calls = []

    async def fake(settings_, **kw):
        calls.append(kw)
        return SendResult(ok=True)

    monkeypatch.setattr(senders.twilio, "send_message", fake)
    s = settings(**TWILIO_ON)
    await senders.send_whatsapp(s, {"address": "+13055550123"}, {"text": "x", "subject": "y"},
                                title="Malta", body="low")
    assert calls[-1]["content_sid"] == "HXalert"
    assert calls[-1]["content_variables"] == {"1": "Malta", "2": "low"}
    await senders.send_direct_text(s, "whatsapp", "+13055550123", "code text", code="123456")
    assert calls[-1]["content_sid"] == "HXcode" and calls[-1]["content_variables"] == {"1": "123456"}
    refused = await senders.send_direct_text(s, "whatsapp", "+13055550123", "free text")
    assert not refused.ok and len(calls) == 2
