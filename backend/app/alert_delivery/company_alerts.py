"""Send the morning briefing summary and stock alerts by SMS and WhatsApp.

Scheduled tasks call these helpers *in addition to* what they already do
(briefing email, dashboard snapshot). Everything goes through
``dispatcher.dispatch_alert``, so the existing safety rules apply unchanged:

* recipients are the company's active owners/managers, re-read by company_id;
* a text is sent only on a channel the person chose for that severity, to a
  contact point they consented to and verified (status ``active``);
* channel switches, rate limits, idempotency keys and the delivery log.

Added here:

* WhatsApp is a plan feature (entitlement ``whatsapp``). When billing is on
  and the company's plan does not include it, WhatsApp is not used and the
  person gets the alert by verified SMS instead, or else by app push. A plan
  that cannot be read counts as "not included" (fail closed); SMS is allowed
  on every plan. With billing off, everything is allowed.
* Quiet hours (``lola_alert_preferences``): a routine text for a person in
  quiet time is held in ``lola_deferred_alerts`` and sent when their quiet
  time ends (``alert_routing.release_due_alerts``). Urgent alerts go now.
* Text follows each person's alert language (English or Spanish).

The callers already skip companies whose automation is paused (kill switch).
These helpers never raise: a failure is logged and reported as not sent.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from typing import Any, Callable, Optional

from app.alert_delivery import store
from app.alert_delivery.channels import PUSH, SMS, WHATSAPP, clean_text

log = logging.getLogger(__name__)

TEXT_CHANNELS = (SMS, WHATSAPP)
WHATSAPP_FEATURE = "whatsapp"
_LANGUAGE_NAMES = {"en": "English", "es": "Spanish"}
_MAX_NAMES = 3


def whatsapp_allowed(db, company_id: str, settings: Any) -> bool:
    """Does the company's plan include WhatsApp? Same rules as require_entitlement."""
    if not getattr(settings, "billing_enabled", True):
        return True
    from app.services.entitlements import company_plan_id, has_feature

    try:
        plan_id = company_plan_id(company_id, db)
    except Exception:
        log.warning("Text alerts: plan unavailable; WhatsApp not used")
        return False
    return has_feature(plan_id, WHATSAPP_FEATURE)


HELD_TEXT_PREFIX = "text."  # lola_deferred_alerts.alert_type of a held SMS / WhatsApp text


def is_held_text(row: dict) -> bool:
    return str((row or {}).get("alert_type") or "").startswith(HELD_TEXT_PREFIX)


def _quiet_prefs(db, company_id: str, user_ids: list[str], now: datetime) -> dict:
    """{user_id: QuietHours} for people in quiet time right now."""
    from app.scheduler.alert_routing import is_quiet, load_preferences

    prefs = load_preferences(db, company_id, user_ids)
    if not prefs:  # none saved, or unreadable: nobody is treated as quiet
        return {}
    return {uid: prefs[uid] for uid in user_ids if prefs.get(uid) is not None and is_quiet(prefs[uid], now)}


def _hold_text(db, company_id: str, user_id: str, *, alert_type: str, idempotency_key: str,
               title: str, body: str, release_at: datetime) -> bool:
    """Hold a routine text until the person's quiet time ends.

    The row lives in ``lola_deferred_alerts``, which every signed-in user of
    the company can read, so it holds only the short message text and the
    delivery key: never a phone number, contact id or token. The release task
    (``alert_routing.release_due_alerts``, every 15 minutes) sends it.
    """
    try:
        written = db.table("lola_deferred_alerts").insert({
            "company_id": company_id,
            "user_id": user_id,
            "alert_type": f"{HELD_TEXT_PREFIX}{alert_type}"[:100],
            "title": clean_text(title, 200),
            "body": clean_text(body, 1000),
            "data": {"delivery": "text", "alert_type": alert_type,
                     "idempotency_key": idempotency_key},
            "urgency": "routine",
            "release_at": release_at.isoformat(),
        }).execute()
        return bool(getattr(written, "data", None))
    except Exception:
        log.warning("Text alerts: hold for quiet hours failed; sending now")
        return False


async def send_company_text_alert(
    db,
    *,
    company_id: str,
    alert_type: str,
    severity: str,
    idempotency_key: str,
    build_text: Callable[[str], tuple[str, str]],
    settings: Any = None,
    senders: Optional[dict] = None,
    sleep=None,
    now: Optional[datetime] = None,
) -> dict:
    """Send one alert by SMS / WhatsApp. ``build_text(language)`` returns (title, body).

    Returns ``{"sent": int, "outcomes": [...], "whatsapp_allowed": bool, "held": [user ids]}``.
    """
    from app.alert_delivery import dispatcher

    summary: dict = {"sent": 0, "outcomes": [], "whatsapp_allowed": False, "held": []}
    try:
        if settings is None:
            from app.config import get_settings
            settings = get_settings()
        now = now or store.utcnow()
        leaders = dispatcher._resolve_recipients(db, company_id, None)
        by_language: dict[str, list[str]] = {}
        for user in leaders:
            user_id = str(user["id"])
            prefs = store.get_preferences(db, company_id, user_id)
            chosen = prefs["urgent_channels"] if severity == "urgent" else prefs["routine_channels"]
            if any(c in TEXT_CHANNELS for c in chosen):
                by_language.setdefault(prefs["language"], []).append(user_id)
        if not by_language:
            return summary
        if severity != "urgent":
            # Routine texts wait until the person's quiet time ends; they are
            # never dropped. If holding fails, send now ("too loud", not lost).
            from app.scheduler.alert_routing import next_release

            everyone = [uid for ids in by_language.values() for uid in ids]
            quiet = _quiet_prefs(db, company_id, everyone, now)
            held: list[str] = []
            for language, ids in by_language.items():
                for uid in [u for u in ids if u in quiet]:
                    title, body = build_text(_LANGUAGE_NAMES.get(language, "English"))
                    if _hold_text(db, company_id, uid, alert_type=alert_type,
                                  idempotency_key=idempotency_key, title=title, body=body,
                                  release_at=next_release(quiet[uid], now)):
                        held.append(uid)
            summary["held"] = held
            by_language = {lang: [u for u in ids if u not in held] for lang, ids in by_language.items()}
            by_language = {lang: ids for lang, ids in by_language.items() if ids}
            if not by_language:
                return summary

        allowed = whatsapp_allowed(db, company_id, settings)
        summary["whatsapp_allowed"] = allowed
        extra = {} if sleep is None else {"sleep": sleep}
        for language, user_ids in by_language.items():
            title, body = build_text(_LANGUAGE_NAMES.get(language, "English"))
            report = await dispatcher.dispatch_alert(
                db, company_id=company_id, alert_type=alert_type, severity=severity,
                title=title, body=body, idempotency_key=idempotency_key,
                user_ids=user_ids, settings=settings, senders=senders, now=now,
                only_channels=TEXT_CHANNELS,
                plan_excluded=() if allowed else (WHATSAPP,),
                fallback_channels=(SMS, PUSH),
                **extra,
            )
            summary["sent"] += report.sent
            summary["outcomes"] += [o.__dict__ for o in report.outcomes]
    except Exception as exc:
        log.warning("Text alert %s not sent: %s", alert_type, type(exc).__name__)
    return summary


async def release_held_text(db, row: dict, *, settings: Any = None, senders: Optional[dict] = None,
                            sleep=None, now: Optional[datetime] = None) -> dict:
    """Send one held text now that the person's quiet time is over.

    Uses the original delivery key, so a text already sent (for example the
    same stock alert held twice in one night) is a ``duplicate`` and is not
    sent again. The person's current channel choice, verified contacts and
    plan are checked again at release time. Raises on an unexpected error so
    the caller can return the held row for a retry.
    """
    from app.alert_delivery import dispatcher

    data = row.get("data") if isinstance(row.get("data"), dict) else {}
    alert_type = str(data.get("alert_type") or "")
    key = str(data.get("idempotency_key") or "")
    company_id, user_id = str(row["company_id"]), str(row["user_id"])
    if settings is None:
        from app.config import get_settings
        settings = get_settings()
    allowed = whatsapp_allowed(db, company_id, settings)
    extra = {} if sleep is None else {"sleep": sleep}
    report = await dispatcher.dispatch_alert(
        db, company_id=company_id, alert_type=alert_type, severity="routine",
        title=str(row.get("title") or ""), body=str(row.get("body") or ""),
        idempotency_key=key, user_ids=[user_id], settings=settings, senders=senders, now=now,
        only_channels=TEXT_CHANNELS, plan_excluded=() if allowed else (WHATSAPP,),
        fallback_channels=(SMS, PUSH), **extra,
    )
    return {"sent": report.sent, "outcomes": [o.__dict__ for o in report.outcomes]}


# ── Message builders ─────────────────────────────────────────────────────────

def briefing_text_builder(alert_result: Optional[dict]) -> Callable[[str], tuple[str, str]]:
    """Short briefing summary: counts only, the full briefing stays in the app/email."""
    from app.i18n import t

    def build(language: str) -> tuple[str, str]:
        title = t("text.briefing.title", language)
        if not isinstance(alert_result, dict):
            return title, t("text.briefing.body_plain", language)
        new = len(alert_result.get("new") or [])
        ongoing = len(alert_result.get("ongoing") or [])
        return title, t("text.briefing.body", language, new=new, ongoing=ongoing)

    return build


def stock_text_builder(critical: list, low: list) -> Callable[[str], tuple[str, str]]:
    from app.i18n import t

    names = [clean_text(n, 40) for n in list(critical) + list(low) if clean_text(n, 40)]

    def build(language: str) -> tuple[str, str]:
        shown = ", ".join(names[:_MAX_NAMES])
        if len(names) > _MAX_NAMES:
            shown = f"{shown} {t('text.stock.more', language, count=len(names) - _MAX_NAMES)}"
        body = t("text.stock.body", language, critical=len(critical), low=len(low), names=shown)
        return t("text.stock.title", language), clean_text(body, 300)

    return build


def stock_alert_key(critical: list, low: list, now: datetime) -> str:
    """Same products on the same day -> same key, so a 6-hourly check texts once."""
    names = "|".join(sorted(str(n) for n in critical)) + "#" + "|".join(sorted(str(n) for n in low))
    digest = hashlib.sha256(names.encode("utf-8")).hexdigest()[:16]
    return f"inventory_alert:{now.date().isoformat()}:{digest}"


def briefing_key(now: datetime) -> str:
    return f"morning_briefing:{now.date().isoformat()}"
