"""Route one internal alert to each recipient's chosen channels.

Usage:
    report = await dispatch_alert(
        db, company_id=..., alert_type="low_stock", severity="urgent",
        title="Malta below reorder point", body="...",
        idempotency_key="low_stock:MALT-1:2026-12-21",
    )

Recipients are the company's active owners/managers unless `user_ids` is
given; either way they are re-read from the users table filtered by
company_id, so a foreign or inactive id is dropped. No outside address can be
passed in.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Awaitable, Callable, Collection, Optional, Sequence

from app.alert_delivery import store
from app.alert_delivery.channels import (
    CONTACT_CHANNELS, SEVERITIES, SMS, WHATSAPP, channel_enabled, provider_for,
)
from app.alert_delivery.providers import SendResult
from app.alert_delivery.senders import DEFAULT_SENDERS
from app.alert_delivery.templates import render_alert

log = logging.getLogger(__name__)

LEADERSHIP_ROLES = ("owner", "manager")
MAX_ATTEMPTS = 3
BASE_BACKOFF_SECONDS = 1.0
_KEY = re.compile(r"^[A-Za-z0-9:_.\-/]{1,200}$")
_TYPE = re.compile(r"^[a-z0-9_.\-]{1,80}$")


@dataclass
class Outcome:
    user_id: str
    channel: str
    # sent | failed | duplicate | rate_limited | channel_disabled | no_consent | plan_excluded
    status: str
    attempts: int = 0
    error_code: Optional[str] = None


@dataclass
class DispatchReport:
    alert_type: str
    severity: str
    idempotency_key: str
    outcomes: list[Outcome] = field(default_factory=list)

    @property
    def sent(self) -> int:
        return sum(1 for o in self.outcomes if o.status == "sent")

    def as_dict(self) -> dict:
        return {
            "alert_type": self.alert_type,
            "severity": self.severity,
            "idempotency_key": self.idempotency_key,
            "sent": self.sent,
            "outcomes": [o.__dict__ for o in self.outcomes],
        }


def _resolve_recipients(db, company_id: str, user_ids: Optional[list[str]]) -> list[dict]:
    query = db.table("users").select("id,email,role,is_active").eq("company_id", company_id).eq("is_active", True)
    if user_ids is None:
        query = query.in_("role", list(LEADERSHIP_ROLES))
    elif not user_ids:
        return []
    else:
        query = query.in_("id", [str(u) for u in user_ids])
    return [r for r in store.rows(query.execute()) if r.get("id")]


def _sent_in_last_hour(db, company_id: str, channel: str, since: str, user_id: str | None = None) -> int:
    query = (db.table("alert_deliveries").select("id")
             .eq("company_id", company_id).eq("channel", channel).eq("status", "sent")
             .gte("created_at", since))
    if user_id:
        query = query.eq("user_id", user_id)
    return len(store.rows(query.execute()))


async def dispatch_alert(
    db,
    *,
    company_id: str,
    alert_type: str,
    severity: str,
    title: str,
    body: str,
    idempotency_key: str,
    user_ids: Optional[list[str]] = None,
    settings: Any = None,
    senders: Optional[dict[str, Callable[..., Awaitable[SendResult]]]] = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    now=None,
    only_channels: Optional[Collection[str]] = None,
    plan_excluded: Collection[str] = (),
    fallback_channels: Sequence[str] = (),
) -> DispatchReport:
    """Send one alert to each recipient's chosen channels.

    ``only_channels`` keeps only these channels from each person's choice
    (for example just SMS and WhatsApp). ``plan_excluded`` lists channels the
    company's plan does not include: they are logged as ``plan_excluded`` and
    never sent. When one of a person's choices was plan-excluded, the first
    usable channel in ``fallback_channels`` (switched on, and for text
    channels a verified, consented contact) is used instead.
    """
    if severity not in SEVERITIES:
        raise ValueError("severity must be 'urgent' or 'routine'")
    if not _TYPE.fullmatch(alert_type or ""):
        raise ValueError("alert_type must be a short lowercase identifier")
    if not _KEY.fullmatch(idempotency_key or ""):
        raise ValueError("idempotency_key must be 1-200 safe characters")
    if settings is None:
        from app.config import get_settings
        settings = get_settings()
    senders = senders or DEFAULT_SENDERS
    now = now or store.utcnow()
    hour_ago = store.iso(now - timedelta(hours=1))
    report = DispatchReport(alert_type, severity, idempotency_key)

    for user in _resolve_recipients(db, company_id, user_ids):
        user_id = str(user["id"])
        prefs = store.get_preferences(db, company_id, user_id)
        chosen = prefs["urgent_channels"] if severity == "urgent" else prefs["routine_channels"]
        channels = list(dict.fromkeys(chosen))
        if only_channels is not None:
            channels = [c for c in channels if c in only_channels]
        excluded = [c for c in channels if c in plan_excluded]
        channels = [c for c in channels if c not in plan_excluded]
        for channel in excluded:
            report.outcomes.append(Outcome(user_id, channel, "plan_excluded"))
        if excluded:
            fallback = _first_usable_fallback(
                db, settings, senders, company_id, user_id,
                [c for c in fallback_channels if c not in plan_excluded],
            )
            # Already one of the person's channels: nothing extra to add.
            if fallback and fallback not in channels:
                channels.append(fallback)
        for channel in channels:
            outcome = await _deliver_one(
                db, settings, senders, sleep, now, hour_ago,
                company_id=company_id, user=user, channel=channel, language=prefs["language"],
                alert_type=alert_type, severity=severity, title=title, body=body,
                idempotency_key=idempotency_key,
            )
            report.outcomes.append(outcome)

    store.log_action(
        db, company_id, "ai", "alert_delivery",
        "executed" if report.sent else "blocked",
        {
            "alert_type": alert_type, "severity": severity, "idempotency_key": idempotency_key,
            "outcomes": [
                {"user_id": o.user_id, "channel": o.channel, "status": o.status,
                 "attempts": o.attempts, "error_code": o.error_code}
                for o in report.outcomes
            ],
        },
    )
    # A retried (duplicate) alert already produced its own feed entry, if any.
    if severity == "urgent" and not report.sent and not any(o.status == "duplicate" for o in report.outcomes):
        _feed_undelivered(db, company_id, alert_type, title)
    return report


async def _deliver_one(db, settings, senders, sleep, now, hour_ago, *, company_id, user, channel, language,
                       alert_type, severity, title, body, idempotency_key) -> Outcome:
    user_id = str(user["id"])
    if not channel_enabled(settings, channel) or channel not in senders:
        return Outcome(user_id, channel, "channel_disabled")
    recipient: dict = user
    if channel in CONTACT_CHANNELS:
        contact = store.active_contact(db, company_id, user_id, channel)
        if not contact:
            return Outcome(user_id, channel, "no_consent")
        recipient = contact

    row = {
        "company_id": company_id, "user_id": user_id, "channel": channel,
        "alert_type": alert_type, "severity": severity, "idempotency_key": idempotency_key,
        "status": "pending", "attempts": 0, "provider": provider_for(settings, channel),
        "created_at": store.iso(now), "updated_at": store.iso(now),
    }
    limited = _sent_in_last_hour(db, company_id, channel, hour_ago, user_id) >= int(
        settings.alert_user_channel_max_per_hour
    ) or (channel in (SMS, WHATSAPP) and _sent_in_last_hour(db, company_id, channel, hour_ago) >= int(
        settings.alert_company_text_max_per_hour
    ))
    if limited:
        row["status"] = "rate_limited"
    try:
        inserted = store.rows(db.table("alert_deliveries").insert(row).execute())
    except Exception as exc:
        if store.is_unique_violation(exc):
            return Outcome(user_id, channel, "duplicate")
        log.warning("alert delivery claim failed")
        return Outcome(user_id, channel, "failed", error_code="log_unavailable")
    if limited:
        return Outcome(user_id, channel, "rate_limited")
    delivery_id = inserted[0]["id"] if inserted and inserted[0].get("id") else None

    rendered = render_alert(channel, language, severity, title, body)
    attempts, result = 0, SendResult(ok=False, error_code="not_attempted")
    while attempts < MAX_ATTEMPTS:
        attempts += 1
        try:
            result = await senders[channel](
                settings, recipient, rendered, db=db, company_id=company_id,
                language=language, severity=severity, title=title, body=body,
            )
        except Exception:
            log.warning("alert sender raised for channel %s", channel)
            result = SendResult(ok=False, retryable=True, error_code="sender_exception")
        if result.ok or not result.retryable:
            break
        if attempts < MAX_ATTEMPTS:
            await sleep(BASE_BACKOFF_SECONDS * (2 ** (attempts - 1)))

    stamp = store.iso(store.utcnow())
    update = {
        "status": "sent" if result.ok else "failed", "attempts": attempts,
        "provider_message_id": result.provider_message_id, "error_code": result.error_code,
        "updated_at": stamp, "sent_at": stamp if result.ok else None,
    }
    query = db.table("alert_deliveries").update(update).eq("company_id", company_id)
    if delivery_id:
        query = query.eq("id", delivery_id)
    else:
        query = query.eq("user_id", user_id).eq("channel", channel).eq("idempotency_key", idempotency_key)
    query.execute()

    if result.recipient_opted_out and channel in CONTACT_CHANNELS:
        store.revoke_contact(db, company_id, user_id, channel, "provider_opt_out")
    return Outcome(user_id, channel, update["status"], attempts, result.error_code)


def _first_usable_fallback(db, settings, senders, company_id: str, user_id: str,
                           candidates: Sequence[str]) -> Optional[str]:
    for channel in candidates:
        if not channel_enabled(settings, channel) or channel not in senders:
            continue
        if channel in CONTACT_CHANNELS and not store.active_contact(db, company_id, user_id, channel):
            continue
        return channel
    return None


def _feed_undelivered(db, company_id: str, alert_type: str, title: str) -> None:
    from app.alert_delivery.channels import clean_text

    try:
        db.table("feed_events").insert({
            "company_id": company_id,
            "event_type": "alert_delivery_failed",
            "title": "An urgent alert could not be delivered",
            "body": f"Lola could not deliver the urgent alert \u201c{clean_text(title, 160)}\u201d "
                    "on any channel. Check Settings \u203a Alerts.",
            "priority": "high",
            "entity_id": alert_type,
        }).execute()
    except Exception:
        log.warning("alert delivery feed write failed")
