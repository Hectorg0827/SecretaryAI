"""Channel names, flags, phone handling and safe message text."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

PUSH, EMAIL, SMS, WHATSAPP, TELEGRAM = "push", "email", "sms", "whatsapp", "telegram"
ALL_CHANNELS: tuple[str, ...] = (PUSH, EMAIL, SMS, WHATSAPP, TELEGRAM)
# Channels that need a consented, verified contact point.
CONTACT_CHANNELS: tuple[str, ...] = (SMS, WHATSAPP, TELEGRAM)
PHONE_CHANNELS: tuple[str, ...] = (SMS, WHATSAPP)
SEVERITIES: tuple[str, ...] = ("urgent", "routine")
LANGUAGES: tuple[str, ...] = ("en", "es")

DEFAULT_PREFERENCES: dict[str, Any] = {
    "language": "en",
    "urgent_channels": [PUSH, EMAIL],
    "routine_channels": [PUSH],
}

# Bump when the opt-in wording in the UI / templates changes.
CONSENT_TEXT_VERSION = "alert-optin-2026-12-21"

_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")


def normalize_phone(raw: Any) -> str | None:
    """Return an E.164 number or None. Only formatting characters are removed."""
    if not isinstance(raw, str):
        return None
    cleaned = re.sub(r"[\s\-().]", "", raw.strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    return cleaned if _E164.fullmatch(cleaned) else None


def mask_address(channel: str, address: str | None) -> str:
    """Show only the last digits of a phone number / chat id."""
    if not address:
        return ""
    if channel in PHONE_CHANNELS:
        return f"{address[:2]}•••{address[-4:]}" if len(address) > 6 else "•••"
    return f"•••{address[-3:]}" if len(address) > 3 else "•••"


def channel_enabled(settings: Any, channel: str) -> bool:
    """Is the operator switch for this channel on AND its provider configured?"""
    if channel == PUSH:
        return bool(getattr(settings, "secretaryai_push_delivery_enabled", False))
    if channel == EMAIL:
        return bool(getattr(settings, "email_alerts_enabled", False)) and bool(
            (getattr(settings, "resend_api_key", "") or "").strip()
            or (getattr(settings, "sendgrid_api_key", "") or "").strip()
        )
    if channel == SMS:
        return bool(getattr(settings, "sms_alerts_enabled", False)) and _twilio_ready(
            settings, getattr(settings, "twilio_sms_from", "")
        )
    if channel == WHATSAPP:
        if not getattr(settings, "whatsapp_alerts_enabled", False):
            return False
        if whatsapp_provider(settings) == "meta":
            return all(
                (getattr(settings, name, "") or "").strip()
                for name in (
                    "meta_whatsapp_access_token",
                    "meta_whatsapp_phone_number_id",
                    "meta_whatsapp_app_secret",
                    "meta_whatsapp_alert_template",
                )
            )
        # Twilio WhatsApp needs an approved Content template (ContentSid).
        return _twilio_ready(settings, getattr(settings, "twilio_whatsapp_from", "")) and bool(
            (getattr(settings, "twilio_whatsapp_alert_content_sid", "") or "").strip()
        )
    if channel == TELEGRAM:
        return bool(getattr(settings, "telegram_alerts_enabled", False)) and all(
            (getattr(settings, name, "") or "").strip()
            for name in ("telegram_bot_token", "telegram_bot_username", "telegram_webhook_secret")
        )
    return False


def whatsapp_provider(settings: Any) -> str:
    value = (getattr(settings, "whatsapp_alert_provider", "twilio") or "twilio").strip().lower()
    return "meta" if value == "meta" else "twilio"


def provider_for(settings: Any, channel: str) -> str:
    if channel == SMS:
        return "twilio"
    if channel == WHATSAPP:
        return whatsapp_provider(settings)
    if channel == TELEGRAM:
        return "telegram"
    return channel


def _twilio_ready(settings: Any, sender: str) -> bool:
    return bool(
        (getattr(settings, "twilio_account_sid", "") or "").strip()
        and (getattr(settings, "twilio_auth_token", "") or "").strip()
        and normalize_phone(sender or "")
    )


_CONTROL = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def clean_text(value: Any, limit: int) -> str:
    """Plain, single-paragraph text: no control or bidi characters, bounded length.

    Alert text can quote outside data (customer or product names), so it is
    treated as data: no markup mode is ever used and it is length-bounded.
    """
    text = unicodedata.normalize("NFC", str(value or ""))
    text = _CONTROL.sub(" ", text)
    text = re.sub(r"[ \t]+", " ", text).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text
