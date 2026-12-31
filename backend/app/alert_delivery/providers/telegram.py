"""Telegram Bot API adapter (plain text only, never a markup parse mode)."""
from __future__ import annotations

import hmac
import logging
from typing import Any

import httpx

from app.alert_delivery.providers import SendResult, classify_status, http_client

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/sendMessage"


async def send_message(
    settings: Any,
    *,
    chat_id: str,
    text: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SendResult:
    token = (settings.telegram_bot_token or "").strip()
    if not token:
        return SendResult(ok=False, error_code="provider_not_configured")
    try:
        async with http_client(transport) as client:
            response = await client.post(
                API.format(token=token),
                json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            )
    except httpx.HTTPError:
        # The URL contains the bot token: never log the exception text.
        log.warning("Telegram request failed (network)")
        return SendResult(ok=False, retryable=True, error_code="network_error")
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    result = payload.get("result") if isinstance(payload, dict) else None
    if response.status_code == 200 and payload.get("ok") and isinstance(result, dict):
        return SendResult(ok=True, provider_message_id=str(result.get("message_id", "")))
    return SendResult(
        ok=False,
        retryable=classify_status(response.status_code),
        error_code=f"http_{response.status_code}",
        # 403: the user blocked the bot or deleted the chat.
        recipient_opted_out=response.status_code == 403,
    )


def verify_secret(configured: str, header: str | None) -> bool:
    if not configured or not header:
        return False
    return hmac.compare_digest(configured, header)
