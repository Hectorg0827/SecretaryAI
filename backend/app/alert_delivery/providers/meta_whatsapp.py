"""Meta WhatsApp Cloud API adapter.

Business-initiated WhatsApp messages must use a Meta-approved template, so
this adapter only sends template messages. The alert template is expected to
have two body variables: {{1}} title, {{2}} details.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

import httpx

from app.alert_delivery.providers import SendResult, classify_status, http_client

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com/{version}/{phone_number_id}/messages"
# 131050: user stopped marketing messages; 131047: re-engagement window closed is NOT opt-out.
OPT_OUT_CODES = {131050}
_LANG = {"en": "en_US", "es": "es"}


async def send_template(
    settings: Any,
    *,
    to: str,
    template: str,
    language: str,
    parameters: list[str],
    transport: httpx.AsyncBaseTransport | None = None,
) -> SendResult:
    token = (settings.meta_whatsapp_access_token or "").strip()
    phone_id = (settings.meta_whatsapp_phone_number_id or "").strip()
    if not token or not phone_id:
        return SendResult(ok=False, error_code="provider_not_configured")
    if not template.strip():
        return SendResult(ok=False, error_code="template_not_configured")
    body = {
        "messaging_product": "whatsapp",
        "to": to.lstrip("+"),
        "type": "template",
        "template": {
            "name": template.strip(),
            "language": {"code": _LANG.get(language, "en_US")},
            "components": [{
                "type": "body",
                "parameters": [{"type": "text", "text": p} for p in parameters],
            }],
        },
    }
    url = GRAPH.format(version=settings.meta_whatsapp_graph_version or "v21.0", phone_number_id=phone_id)
    try:
        async with http_client(transport) as client:
            response = await client.post(url, json=body, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        log.warning("Meta WhatsApp request failed (network)")
        return SendResult(ok=False, retryable=True, error_code="network_error")
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if response.status_code == 200 and isinstance(messages, list) and messages and messages[0].get("id"):
        return SendResult(ok=True, provider_message_id=str(messages[0]["id"]))
    error = payload.get("error") if isinstance(payload, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return SendResult(
        ok=False,
        retryable=classify_status(response.status_code),
        error_code=f"meta_{code}" if code else f"http_{response.status_code}",
        recipient_opted_out=code in OPT_OUT_CODES,
    )


def verify_signature(app_secret: str, raw_body: bytes, header: str | None) -> bool:
    """X-Hub-Signature-256: 'sha256=' + HMAC-SHA256(app_secret, raw body)."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):])


def inbound_texts(payload: Any) -> list[tuple[str, str]]:
    """[(E.164 sender, text)] from a Cloud API webhook payload. Text is untrusted."""
    found: list[tuple[str, str]] = []
    if not isinstance(payload, dict):
        return found
    for entry in payload.get("entry") or []:
        for change in (entry or {}).get("changes") or []:
            value = (change or {}).get("value") or {}
            for message in value.get("messages") or []:
                if not isinstance(message, dict):
                    continue
                sender = str(message.get("from") or "")
                if message.get("type") == "text":
                    text = str((message.get("text") or {}).get("body") or "")
                elif message.get("type") == "button":
                    text = str((message.get("button") or {}).get("text") or "")
                else:
                    continue
                if sender.isdigit():
                    found.append(("+" + sender, text))
    return found
