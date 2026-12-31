"""Inbound provider webhooks for alert channels: STOP / unsubscribe and Telegram linking.

Every request must carry a valid provider signature (fail closed when the
secret is not configured). Inbound message text is untrusted data: it is only
compared against a fixed keyword list, never logged, stored or sent to Lola.
"""
from __future__ import annotations

import hmac
import json
import logging
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response

from app.alert_delivery import consent as consent_mod
from app.alert_delivery.channels import TELEGRAM, normalize_phone
from app.alert_delivery.providers import meta_whatsapp, telegram, twilio
from app.alert_delivery.senders import send_direct_text
from app.alert_delivery.templates import text
from app.api.deps import get_db
from app.config import get_settings

log = logging.getLogger(__name__)
router = APIRouter()

_EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


def _public_url(request: Request) -> str:
    base = (get_settings().alert_webhook_base_url or "").strip().rstrip("/")
    if base:
        url = base + request.url.path
        return url + (f"?{request.url.query}" if request.url.query else "")
    return str(request.url)


@router.post("/twilio")
async def twilio_inbound(request: Request, db=Depends(get_db)):
    settings = get_settings()
    form = await request.form()
    params = [(k, str(v)) for k, v in form.multi_items()]
    if not twilio.verify_signature(settings.twilio_auth_token or "", _public_url(request), params,
                                   request.headers.get("X-Twilio-Signature")):
        raise HTTPException(status_code=403, detail="Invalid signature")
    sender = twilio.inbound_sender({k: v for k, v in params})
    if not sender:
        return Response(_EMPTY_TWIML, media_type="application/xml")
    channel, raw_number = sender
    number = normalize_phone(raw_number)
    if number and consent_mod.is_stop_message(dict(params).get("Body")):
        consent_mod.handle_inbound_stop(db, channel=channel, address=number)
        if channel == "whatsapp":
            # Carriers confirm SMS STOP themselves; WhatsApp needs our reply.
            reply = escape(text("stopped", "en") + " / " + text("stopped", "es"))
            return Response(
                f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{reply}</Message></Response>',
                media_type="application/xml",
            )
    return Response(_EMPTY_TWIML, media_type="application/xml")


@router.get("/meta-whatsapp")
async def meta_verify(request: Request):
    settings = get_settings()
    params = request.query_params
    expected = (settings.meta_whatsapp_verify_token or "").strip()
    if (
        expected
        and params.get("hub.mode") == "subscribe"
        and hmac.compare_digest(expected, params.get("hub.verify_token") or "")
    ):
        return PlainTextResponse(params.get("hub.challenge") or "")
    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/meta-whatsapp")
async def meta_inbound(request: Request, db=Depends(get_db)):
    settings = get_settings()
    raw = await request.body()
    if not meta_whatsapp.verify_signature(settings.meta_whatsapp_app_secret or "", raw,
                                          request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(status_code=403, detail="Invalid signature")
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON") from None
    revoked = 0
    for sender, body in meta_whatsapp.inbound_texts(payload):
        number = normalize_phone(sender)
        if number and consent_mod.is_stop_message(body):
            revoked += consent_mod.handle_inbound_stop(db, channel="whatsapp", address=number)
    return {"ok": True, "revoked": revoked}


@router.post("/telegram")
async def telegram_inbound(request: Request, db=Depends(get_db)):
    settings = get_settings()
    if not telegram.verify_secret((settings.telegram_webhook_secret or "").strip(),
                                  request.headers.get("X-Telegram-Bot-Api-Secret-Token")):
        raise HTTPException(status_code=403, detail="Invalid secret")
    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON") from None
    message = update.get("message") if isinstance(update, dict) else None
    if not isinstance(message, dict):
        return {"ok": True}
    chat = message.get("chat") or {}
    if chat.get("type") != "private" or chat.get("id") is None:
        return {"ok": True}  # never link group chats
    chat_id = str(chat["id"])
    words = str(message.get("text") or "").strip().split()
    if not words:
        return {"ok": True}
    command = words[0].split("@", 1)[0].lower()
    if command == "/start" and len(words) == 2:
        linked = consent_mod.link_telegram_chat(db, settings, code=words[1], chat_id=chat_id)
        await send_direct_text(settings, TELEGRAM, chat_id,
                               text("linked" if linked else "link_failed", "en"))
        return {"ok": True, "linked": bool(linked)}
    if command == "/stop" or consent_mod.is_stop_message(" ".join(words)):
        count = consent_mod.handle_inbound_stop(db, channel=TELEGRAM, address=chat_id)
        if count:
            await send_direct_text(settings, TELEGRAM, chat_id, text("stopped", "en"))
        return {"ok": True, "revoked": count}
    return {"ok": True}
