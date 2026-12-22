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
* Quiet hours (``lola_alert_preferences``): a routine text is not sent to a
  person who is in quiet time. Urgent alerts always go out.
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


def _quiet_user_ids(db, company_id: str, user_ids: list[str], now: datetime) -> set[str]:
    from app.scheduler.alert_routing import is_quiet, load_preferences

    prefs = load_preferences(db, company_id, user_ids)
    if not prefs:  # none saved, or unreadable: nobody is treated as quiet
        return set()
    return {uid for uid in user_ids if prefs.get(uid) is not None and is_quiet(prefs[uid], now)}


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

    Returns ``{"sent": int, "outcomes": [...], "whatsapp_allowed": bool}``.
    """
    from app.alert_delivery import dispatcher

    summary: dict = {"sent": 0, "outcomes": [], "whatsapp_allowed": False}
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
            everyone = [uid for ids in by_language.values() for uid in ids]
            quiet = _quiet_user_ids(db, company_id, everyone, now)
            by_language = {lang: [u for u in ids if u not in quiet] for lang, ids in by_language.items()}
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
