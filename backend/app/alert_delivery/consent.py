"""Opt-in consent, phone verification codes, Telegram link codes and STOP handling."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import unicodedata
from datetime import timedelta
from typing import Any

from app.alert_delivery import store
from app.alert_delivery.channels import (
    CONSENT_TEXT_VERSION, PHONE_CHANNELS, TELEGRAM, channel_enabled, normalize_phone, provider_for,
)
from app.alert_delivery.senders import send_direct_text
from app.alert_delivery.templates import text

CODE_TTL = timedelta(minutes=10)
LINK_TTL = timedelta(minutes=15)
MAX_CODE_ATTEMPTS = 5
MAX_CODES_PER_HOUR = 3

STOP_WORDS = frozenset({
    "stop", "stopall", "unsubscribe", "cancel", "end", "quit", "optout", "revoke",
    # Spanish
    "baja", "alto", "parar", "detener", "cancelar", "darsedebaja",
})


class ConsentError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def code_hash(settings: Any, code: str) -> str:
    key = (str(settings.secret_key) + ":alert-delivery-code").encode()
    return hmac.new(key, code.strip().upper().encode(), hashlib.sha256).hexdigest()


def is_stop_message(raw: Any) -> bool:
    """Exact keyword match on untrusted inbound text (never interpreted otherwise)."""
    if not isinstance(raw, str):
        return False
    folded = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode().lower()
    word = "".join(ch for ch in folded if ch.isalnum())
    return word in STOP_WORDS


def _recent_code_count(db, company_id, user_id, purpose, since) -> int:
    return len(store.rows(
        db.table("alert_verification_codes").select("id")
        .eq("company_id", company_id).eq("user_id", user_id).eq("purpose", purpose)
        .gte("created_at", store.iso(since)).execute()
    ))


async def start_phone_verification(db, settings, *, company_id: str, user_id: str, channel: str,
                                   phone: Any, consent: bool, language: str = "en", now=None) -> dict:
    now = now or store.utcnow()
    if channel not in PHONE_CHANNELS:
        raise ConsentError(400, "Phone verification is only for SMS or WhatsApp")
    if not channel_enabled(settings, channel):
        raise ConsentError(409, f"{channel} alerts are not switched on for this workspace")
    if consent is not True:
        raise ConsentError(400, "Explicit consent is required to receive text alerts")
    address = normalize_phone(phone)
    if not address:
        raise ConsentError(400, "Enter the phone number in international format, e.g. +13055550123")
    if _recent_code_count(db, company_id, user_id, "verify_phone", now - timedelta(hours=1)) >= MAX_CODES_PER_HOUR:
        raise ConsentError(429, "Too many codes requested. Try again in an hour.")

    code = f"{secrets.randbelow(1_000_000):06d}"
    db.table("alert_verification_codes").insert({
        "company_id": company_id, "user_id": user_id, "channel": channel,
        "purpose": "verify_phone", "code_hash": code_hash(settings, code), "address": address,
        "attempts": 0, "expires_at": store.iso(now + CODE_TTL), "created_at": store.iso(now),
    }).execute()

    existing = [c for c in store.contact_points(db, company_id, user_id) if c.get("channel") == channel]
    record = {
        "company_id": company_id, "user_id": user_id, "channel": channel,
        "provider": provider_for(settings, channel), "address": address,
        "status": "pending_verification", "consent_text_version": CONSENT_TEXT_VERSION,
        "consent_requested_at": store.iso(now), "consented_at": None, "verified_at": None,
        "revoked_at": None, "revoked_via": None, "updated_at": store.iso(now),
    }
    if existing:
        db.table("alert_contact_points").update(record).eq("company_id", company_id) \
            .eq("user_id", user_id).eq("channel", channel).execute()
    else:
        db.table("alert_contact_points").insert(record).execute()

    result = await send_direct_text(settings, channel, address, text("code", language, code=code),
                                    language=language, code=code)
    store.log_action(db, company_id, user_id, "alert_channel.verification_sent",
                     "executed" if result.ok else "blocked",
                     {"channel": channel, "provider": record["provider"], "ok": result.ok,
                      "error_code": result.error_code})
    if not result.ok:
        raise ConsentError(502, "The verification code could not be sent. Check the number and try again.")
    return {"status": "code_sent", "channel": channel, "expires_in_seconds": int(CODE_TTL.total_seconds())}


def verify_phone_code(db, settings, *, company_id: str, user_id: str, channel: str, code: Any, now=None) -> dict:
    now = now or store.utcnow()
    if channel not in PHONE_CHANNELS:
        raise ConsentError(400, "Phone verification is only for SMS or WhatsApp")
    candidates = store.rows(
        db.table("alert_verification_codes").select("*")
        .eq("company_id", company_id).eq("user_id", user_id).eq("channel", channel)
        .eq("purpose", "verify_phone").order("created_at", desc=True).limit(1).execute()
    )
    row = candidates[0] if candidates else None
    expires = store.parse_ts(row.get("expires_at")) if row else None
    if not row or row.get("consumed_at") or not expires or expires <= now:
        raise ConsentError(400, "The code expired. Request a new one.")
    if int(row.get("attempts") or 0) >= MAX_CODE_ATTEMPTS:
        raise ConsentError(429, "Too many wrong codes. Request a new one.")
    if not isinstance(code, str) or not hmac.compare_digest(code_hash(settings, code), row["code_hash"]):
        db.table("alert_verification_codes").update({"attempts": int(row.get("attempts") or 0) + 1}) \
            .eq("id", row["id"]).eq("company_id", company_id).execute()
        raise ConsentError(400, "That code is not correct.")

    db.table("alert_verification_codes").update({"consumed_at": store.iso(now)}) \
        .eq("id", row["id"]).eq("company_id", company_id).execute()
    stamp = store.iso(now)
    db.table("alert_contact_points").update({
        "address": row["address"], "status": "active", "consented_at": stamp, "verified_at": stamp,
        "revoked_at": None, "revoked_via": None, "updated_at": stamp,
    }).eq("company_id", company_id).eq("user_id", user_id).eq("channel", channel).execute()
    store.log_action(db, company_id, user_id, "alert_channel.consent_granted", "executed",
                     {"channel": channel, "consent_text_version": CONSENT_TEXT_VERSION})
    return {"status": "active", "channel": channel}


def create_telegram_link_code(db, settings, *, company_id: str, user_id: str, now=None) -> dict:
    now = now or store.utcnow()
    if not channel_enabled(settings, TELEGRAM):
        raise ConsentError(409, "Telegram alerts are not switched on for this workspace")
    if _recent_code_count(db, company_id, user_id, "telegram_link", now - timedelta(hours=1)) >= MAX_CODES_PER_HOUR:
        raise ConsentError(429, "Too many link codes requested. Try again in an hour.")
    code = secrets.token_hex(5).upper()
    db.table("alert_verification_codes").insert({
        "company_id": company_id, "user_id": user_id, "channel": TELEGRAM, "purpose": "telegram_link",
        "code_hash": code_hash(settings, code), "address": None, "attempts": 0,
        "expires_at": store.iso(now + LINK_TTL), "created_at": store.iso(now),
    }).execute()
    bot = settings.telegram_bot_username.strip().lstrip("@")
    return {"code": code, "deep_link": f"https://t.me/{bot}?start={code}",
            "expires_in_seconds": int(LINK_TTL.total_seconds())}


def link_telegram_chat(db, settings, *, code: str, chat_id: str, now=None) -> dict | None:
    """Called from the verified Telegram webhook on '/start CODE' in a private chat."""
    now = now or store.utcnow()
    if not code or len(code) > 64:
        return None
    found = store.rows(
        db.table("alert_verification_codes").select("*")
        .eq("code_hash", code_hash(settings, code)).eq("purpose", "telegram_link").execute()
    )
    row = found[0] if found else None
    expires = store.parse_ts(row.get("expires_at")) if row else None
    if not row or row.get("consumed_at") or not expires or expires <= now:
        return None
    company_id, user_id = row["company_id"], row["user_id"]
    stamp = store.iso(now)
    db.table("alert_verification_codes").update({"consumed_at": stamp}) \
        .eq("id", row["id"]).eq("company_id", company_id).execute()
    record = {
        "company_id": company_id, "user_id": user_id, "channel": TELEGRAM, "provider": "telegram",
        "address": str(chat_id), "status": "active", "consent_text_version": CONSENT_TEXT_VERSION,
        "consent_requested_at": row.get("created_at"), "consented_at": stamp, "verified_at": stamp,
        "revoked_at": None, "revoked_via": None, "updated_at": stamp,
    }
    if any(c.get("channel") == TELEGRAM for c in store.contact_points(db, company_id, user_id)):
        db.table("alert_contact_points").update(record).eq("company_id", company_id) \
            .eq("user_id", user_id).eq("channel", TELEGRAM).execute()
    else:
        db.table("alert_contact_points").insert(record).execute()
    store.log_action(db, company_id, user_id, "alert_channel.consent_granted", "executed",
                     {"channel": TELEGRAM, "consent_text_version": CONSENT_TEXT_VERSION})
    return {"company_id": company_id, "user_id": user_id}


def handle_inbound_stop(db, *, channel: str, address: str) -> int:
    """Revoke consent for a verified inbound STOP and audit it in each affected company."""
    revoked = store.revoke_by_address(db, channel, address, "inbound_stop")
    for company_id, user_id in revoked:
        store.log_action(db, company_id, user_id, "alert_channel.consent_revoked", "executed",
                         {"channel": channel, "via": "inbound_stop"})
    return len(revoked)
