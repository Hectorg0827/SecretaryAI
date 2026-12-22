"""Per-user alert channel settings: preferences, phone verification, Telegram link, consent state.

Every endpoint acts only on the signed-in user in their own company; company_id
and user_id come from the verified token, never from the request body.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.alert_delivery import consent as consent_mod
from app.alert_delivery import store
from app.alert_delivery.channels import (
    ALL_CHANNELS, CONSENT_TEXT_VERSION, CONTACT_CHANNELS, channel_enabled, mask_address, provider_for,
)
from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.config import get_settings

router = APIRouter()

Channel = Literal["push", "email", "sms", "whatsapp", "telegram"]


class PreferencesIn(BaseModel):
    language: Literal["en", "es"] = "en"
    urgent_channels: list[Channel] = Field(default_factory=list, max_length=5)
    routine_channels: list[Channel] = Field(default_factory=list, max_length=5)


class PhoneStartIn(BaseModel):
    channel: Literal["sms", "whatsapp"]
    phone: str = Field(min_length=6, max_length=32)
    consent: bool


class PhoneVerifyIn(BaseModel):
    channel: Literal["sms", "whatsapp"]
    code: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")


def _ids(user: dict) -> tuple[str, str]:
    company_id, user_id = user.get("company_id"), user.get("sub")
    if not company_id or not user_id:
        raise HTTPException(status_code=401, detail="Invalid session")
    return str(company_id), str(user_id)


def _raise(exc: consent_mod.ConsentError):
    raise HTTPException(status_code=exc.status, detail=exc.detail) from None


@router.get("")
async def get_alert_channels(user: dict = Depends(get_current_user), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    settings = get_settings()
    contacts = {c.get("channel"): c for c in store.contact_points(db, company_id, user_id)}
    return {
        "consent_text_version": CONSENT_TEXT_VERSION,
        "preferences": store.get_preferences(db, company_id, user_id),
        "channels": [
            {
                "channel": channel,
                "available": channel_enabled(settings, channel),
                "provider": provider_for(settings, channel),
                "needs_consent": channel in CONTACT_CHANNELS,
                "consent": (
                    {
                        "status": contacts[channel].get("status"),
                        "address": mask_address(channel, contacts[channel].get("address")),
                        "consented_at": contacts[channel].get("consented_at"),
                        "verified_at": contacts[channel].get("verified_at"),
                        "revoked_at": contacts[channel].get("revoked_at"),
                        "revoked_via": contacts[channel].get("revoked_via"),
                    }
                    if channel in contacts else None
                ),
            }
            for channel in ALL_CHANNELS
        ],
        "recent_deliveries": store.recent_deliveries(db, company_id, user_id),
    }


@router.put("/preferences")
async def put_preferences(req: PreferencesIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    prefs = {
        "language": req.language,
        "urgent_channels": list(dict.fromkeys(req.urgent_channels)),
        "routine_channels": list(dict.fromkeys(req.routine_channels)),
    }
    store.save_preferences(db, company_id, user_id, prefs)
    return {"preferences": prefs}


@router.post("/phone/start")
async def start_phone(req: PhoneStartIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    language = store.get_preferences(db, company_id, user_id)["language"]
    try:
        return await consent_mod.start_phone_verification(
            db, get_settings(), company_id=company_id, user_id=user_id, channel=req.channel,
            phone=req.phone, consent=req.consent, language=language,
        )
    except consent_mod.ConsentError as exc:
        _raise(exc)


@router.post("/phone/verify")
async def verify_phone(req: PhoneVerifyIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return consent_mod.verify_phone_code(
            db, get_settings(), company_id=company_id, user_id=user_id, channel=req.channel, code=req.code,
        )
    except consent_mod.ConsentError as exc:
        _raise(exc)


@router.post("/telegram/link-code")
async def telegram_link_code(user: dict = Depends(get_current_user), db=Depends(get_db)):
    company_id, user_id = _ids(user)
    try:
        return consent_mod.create_telegram_link_code(db, get_settings(), company_id=company_id, user_id=user_id)
    except consent_mod.ConsentError as exc:
        _raise(exc)


@router.post("/{channel}/revoke")
async def revoke_channel(channel: str, user: dict = Depends(get_current_user), db=Depends(get_db)):
    if channel not in CONTACT_CHANNELS:
        raise HTTPException(status_code=404, detail="Unknown channel")
    company_id, user_id = _ids(user)
    store.revoke_contact(db, company_id, user_id, channel, "user")
    store.log_action(db, company_id, user_id, "alert_channel.consent_revoked", "executed",
                     {"channel": channel, "via": "user"})
    return {"status": "revoked", "channel": channel}
