"""Twilio Programmable Messaging: SMS and WhatsApp Business (via Twilio)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from typing import Any, Iterable, Mapping

import httpx

from app.alert_delivery.providers import SendResult, classify_status, http_client

log = logging.getLogger(__name__)

TWILIO_API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
# Twilio error codes meaning the recipient has opted out. 63016 (WhatsApp
# message outside the 24-hour session without a template) is a delivery /
# configuration failure, NOT an opt-out, so it must never revoke consent.
OPT_OUT_CODES = {21610}


async def send_message(
    settings: Any,
    *,
    channel: str,
    to: str,
    body: str = "",
    content_sid: str | None = None,
    content_variables: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SendResult:
    """SMS sends free-form Body. WhatsApp sends ONLY an approved Content
    template (ContentSid + ContentVariables): business-initiated WhatsApp
    messages outside the 24-hour session are rejected otherwise (63016)."""
    sid = (settings.twilio_account_sid or "").strip()
    token = (settings.twilio_auth_token or "").strip()
    sender = (settings.twilio_whatsapp_from if channel == "whatsapp" else settings.twilio_sms_from) or ""
    if not sid or not token or not sender.strip():
        return SendResult(ok=False, error_code="provider_not_configured")
    prefix = "whatsapp:" if channel == "whatsapp" else ""
    data = {"To": f"{prefix}{to}", "From": f"{prefix}{sender.strip()}"}
    if channel == "whatsapp":
        if not (content_sid or "").strip():
            return SendResult(ok=False, error_code="template_not_configured")
        data["ContentSid"] = content_sid.strip()
        data["ContentVariables"] = json.dumps(content_variables or {})
    else:
        data["Body"] = body
    try:
        async with http_client(transport) as client:
            response = await client.post(TWILIO_API.format(sid=sid), data=data, auth=(sid, token))
    except httpx.HTTPError:
        log.warning("Twilio request failed (network)")
        return SendResult(ok=False, retryable=True, error_code="network_error")
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code in (200, 201) and isinstance(payload, dict) and payload.get("sid"):
        return SendResult(ok=True, provider_message_id=str(payload["sid"]))
    code = payload.get("code") if isinstance(payload, dict) else None
    return SendResult(
        ok=False,
        retryable=classify_status(response.status_code),
        error_code=f"twilio_{code}" if code else f"http_{response.status_code}",
        recipient_opted_out=code in OPT_OUT_CODES,
    )


def compute_signature(auth_token: str, url: str, params: Iterable[tuple[str, str]]) -> str:
    """Twilio request signature: base64(HMAC-SHA1(token, url + sorted key/values))."""
    payload = url + "".join(f"{k}{v}" for k, v in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def verify_signature(auth_token: str, url: str, params: Iterable[tuple[str, str]], signature: str | None) -> bool:
    if not auth_token or not signature:
        return False
    expected = compute_signature(auth_token, url, list(params))
    return hmac.compare_digest(expected, signature)


def inbound_sender(form: Mapping[str, str]) -> tuple[str, str] | None:
    """(channel, E.164 number) from an inbound Twilio form."""
    raw = (form.get("From") or "").strip()
    if raw.startswith("whatsapp:"):
        return "whatsapp", raw[len("whatsapp:"):]
    return ("sms", raw) if raw else None
