"""Quiet hours and urgency routing for Lola's alert pushes.

Per user (``lola_alert_preferences``): a time zone, an optional nightly quiet
window (for example 20:00-07:00, may cross midnight) and optional quiet
weekends. During quiet time:

* urgent alerts go out right away;
* routine alerts are stored in ``lola_deferred_alerts`` and released when the
  user's quiet time ends (and listed in the next morning briefing).

Urgent means (deterministic, see ``classify_urgency``):
* a late container / delayed shipment;
* a stockout now or within ``STOCKOUT_URGENT_DAYS`` days;
* a deadline (license, permit, filing, payment) within ``DEADLINE_URGENT_HOURS``;
* anything explicitly marked severity/priority "critical".

Safety: a user with no saved preferences, an unreadable preference store or a
failed deferral write always gets the alert immediately. The safe failure is
"too loud", never "lost".
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger(__name__)

STOCKOUT_URGENT_DAYS = Decimal("7")
DEADLINE_URGENT_HOURS = 48
URGENT_TYPES = frozenset({
    "container_late", "shipment_delayed", "logistics_late", "late_container",
    "stockout", "out_of_stock", "inventory_out_of_stock",
})


@dataclass(frozen=True)
class QuietHours:
    timezone: str = "UTC"
    enabled: bool = False
    start: time = time(20, 0)
    end: time = time(7, 0)
    weekends: bool = False

    @property
    def zone(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("UTC")

    @property
    def active(self) -> bool:
        return self.enabled or self.weekends


def _parse_clock(raw, default: time) -> time:
    if isinstance(raw, time):
        return raw.replace(tzinfo=None)
    if isinstance(raw, str):
        try:
            return time.fromisoformat(raw[:8])
        except ValueError:
            return default
    return default


def prefs_from_row(row: dict | None) -> QuietHours:
    if not isinstance(row, dict):
        return QuietHours()
    tz = row.get("timezone") if isinstance(row.get("timezone"), str) else "UTC"
    return QuietHours(
        timezone=tz or "UTC",
        enabled=row.get("quiet_hours_enabled") is True,
        start=_parse_clock(row.get("quiet_start"), time(20, 0)),
        end=_parse_clock(row.get("quiet_end"), time(7, 0)),
        weekends=row.get("quiet_weekends") is True,
    )


def valid_timezone(name) -> bool:
    if not isinstance(name, str) or not name or len(name) > 64:
        return False
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def _in_window(clock: time, start: time, end: time) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= clock < end
    return clock >= start or clock < end  # crosses midnight


def is_quiet(prefs: QuietHours, now: datetime) -> bool:
    if not prefs.active:
        return False
    local = now.astimezone(prefs.zone)
    if prefs.weekends and local.weekday() >= 5:
        return True
    return prefs.enabled and _in_window(local.time(), prefs.start, prefs.end)


def next_release(prefs: QuietHours, now: datetime) -> datetime:
    """First moment at or after ``now`` that is not quiet (minute resolution).

    Release happens at the user's local ``end`` time (their morning)."""
    if not is_quiet(prefs, now):
        return now
    zone = prefs.zone
    local = now.astimezone(zone)
    morning = prefs.end if prefs.enabled else time(0, 0)
    for offset in range(0, 9):
        day: date = local.date() + timedelta(days=offset)
        candidate = datetime.combine(day, morning, tzinfo=zone)
        if candidate <= local:
            continue
        if not is_quiet(prefs, candidate.astimezone(timezone.utc)):
            return candidate.astimezone(timezone.utc)
    return now + timedelta(days=1)  # unreachable with sane prefs; never hold forever


def _decimal(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _parse_dt(raw) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def classify_urgency(alert_type: str, data: dict | None, *, now: datetime) -> tuple[str, str]:
    """Return ``("urgent" | "routine", plain-language reason)``."""
    data = data if isinstance(data, dict) else {}
    alert_type = str(alert_type or "").lower()
    if alert_type in URGENT_TYPES:
        return "urgent", "late shipment or stockout"
    if str(data.get("severity", "")).lower() == "critical" or \
            str(data.get("priority", "")).lower() == "critical":
        return "urgent", "marked critical"
    critical = data.get("critical")
    if isinstance(critical, int) and not isinstance(critical, bool) and critical > 0:
        return "urgent", "critical items included"
    if str(data.get("stock_status", "")).lower() == "out_of_stock":
        return "urgent", "out of stock"
    days_cover = _decimal(data.get("days_of_cover"))
    if days_cover is None:
        weeks = _decimal(data.get("weeks_remaining"))
        days_cover = weeks * 7 if weeks is not None else None
    if days_cover is not None and days_cover <= STOCKOUT_URGENT_DAYS:
        return "urgent", f"stockout expected within {STOCKOUT_URGENT_DAYS} days"
    for key in ("deadline_at", "due_at", "expiry_date", "due_date"):
        due = _parse_dt(data.get(key))
        if due is not None and due - now <= timedelta(hours=DEADLINE_URGENT_HOURS):
            return "urgent", f"deadline within {DEADLINE_URGENT_HOURS} hours"
    days_until = data.get("days_until")
    if isinstance(days_until, int) and not isinstance(days_until, bool) and days_until <= 2:
        return "urgent", f"deadline within {DEADLINE_URGENT_HOURS} hours"
    if data.get("delay_days") is not None and (_decimal(data.get("delay_days")) or 0) > 0 \
            and ("container" in alert_type or "shipment" in alert_type):
        return "urgent", "late shipment"
    return "routine", "routine update"


def load_preferences(db, company_id: str, user_ids: list[str]) -> dict[str, QuietHours] | None:
    """Preferences per user, or None when the store cannot be read."""
    if not user_ids:
        return {}
    try:
        result = (
            db.table("lola_alert_preferences")
            .select("user_id,timezone,quiet_hours_enabled,quiet_start,quiet_end,quiet_weekends")
            .eq("company_id", company_id)
            .in_("user_id", list(user_ids))
            .execute()
        )
        rows = getattr(result, "data", None)
        if not isinstance(rows, list):
            return None
    except Exception:
        log.warning("Alert routing: preferences unavailable; sending immediately")
        return None
    return {str(r.get("user_id")): prefs_from_row(r) for r in rows if isinstance(r, dict)}


def route_recipients(
    db, company_id: str, user_ids: list[str], *, title: str, body: str,
    data: dict | None, alert_type: str, now: datetime | None = None,
) -> dict:
    """Split recipients into send-now and deferred. Deferred rows are written here.

    Returns ``{"immediate": [...], "deferred": [...], "urgency": str, "reason": str}``.
    """
    now = now or datetime.now(timezone.utc)
    urgency, reason = classify_urgency(alert_type, data, now=now)
    result = {"immediate": list(user_ids), "deferred": [], "urgency": urgency, "reason": reason}
    if urgency == "urgent" or not user_ids:
        return result
    prefs = load_preferences(db, company_id, user_ids)
    if not prefs:
        return result
    immediate, deferred = [], []
    for uid in user_ids:
        p = prefs.get(str(uid))
        if p is None or not is_quiet(p, now):
            immediate.append(uid)
            continue
        try:
            written = db.table("lola_deferred_alerts").insert({
                "company_id": company_id,
                "user_id": uid,
                "alert_type": str(alert_type or "alert")[:100],
                "title": str(title)[:200],
                "body": str(body)[:1000],
                "data": data or {},
                "urgency": "routine",
                "release_at": next_release(p, now).isoformat(),
            }).execute()
            if not getattr(written, "data", None):
                raise ValueError("deferral not confirmed")
            deferred.append(uid)
        except Exception:
            log.warning("Alert routing: deferral write failed; sending immediately")
            immediate.append(uid)
    result["immediate"], result["deferred"] = immediate, deferred
    return result


def company_has_quiet_hours(db, company_id: str) -> bool:
    try:
        result = (
            db.table("lola_alert_preferences").select("user_id")
            .eq("company_id", company_id)
            .or_("quiet_hours_enabled.eq.true,quiet_weekends.eq.true")
            .limit(1).execute()
        )
        return bool(getattr(result, "data", None))
    except Exception:
        return False


async def dispatch_company_alert(
    db, company_id: str, *, title: str, body: str, data: dict | None,
    alert_type: str, now: datetime | None = None,
) -> dict:
    """Company-wide push that honours each user's quiet hours.

    If nobody in the company uses quiet hours the call is exactly the previous
    company-wide push (``user_ids=None``)."""
    from app.api.notifications import send_push_notifications

    if not company_has_quiet_hours(db, company_id):
        sent = await send_push_notifications(db=db, company_id=company_id, title=title,
                                             body=body, data=data)
        return {"sent": sent, "immediate": None, "deferred": []}
    try:
        users = (db.table("users").select("id").eq("company_id", company_id)
                 .eq("is_active", True).execute()).data or []
        user_ids = [str(u["id"]) for u in users if u.get("id")]
    except Exception:
        sent = await send_push_notifications(db=db, company_id=company_id, title=title,
                                             body=body, data=data)
        return {"sent": sent, "immediate": None, "deferred": []}
    routed = route_recipients(db, company_id, user_ids, title=title, body=body,
                              data=data, alert_type=alert_type, now=now)
    sent = False
    if routed["immediate"]:
        sent = await send_push_notifications(db=db, company_id=company_id, title=title,
                                             body=body, data=data, user_ids=routed["immediate"])
    return {"sent": sent, **routed}


def held_alerts_for_briefing(db, company_id: str, *, now: datetime, limit: int = 20) -> list[dict]:
    """Routine alerts held overnight that are due now (for the morning briefing)."""
    try:
        result = (
            db.table("lola_deferred_alerts")
            .select("id,user_id,alert_type,title,body,release_at")
            .eq("company_id", company_id)
            .is_("released_at", "null")
            .lte("release_at", now.isoformat())
            .order("release_at")
            .limit(limit)
            .execute()
        )
        rows = list(getattr(result, "data", None) or [])
    except Exception:
        return []
    # Held SMS / WhatsApp copies of the briefing or a stock alert are sent by
    # release_due_alerts; they are not listed in the briefing as well.
    return [r for r in rows if not str((r or {}).get("alert_type") or "").startswith("text.")]


def held_alerts_to_text(rows: list[dict]) -> str:
    if not rows:
        return ""
    seen, lines = set(), ["Held during quiet hours (routine, not urgent):"]
    for row in rows:
        key = (row.get("alert_type"), row.get("title"))
        if key in seen:
            continue
        seen.add(key)
        title = " ".join(str(row.get("title") or "").split())[:120]
        lines.append(f"- {title}")
    return "\n".join(lines)


async def release_due_alerts(db, *, now: datetime | None = None, limit: int = 500) -> dict:
    """Push held routine alerts whose quiet time has ended, one summary per user.

    Each row is claimed with a conditional update (``released_at IS NULL``) so
    two workers can never send the same held alert twice. A claim is final only
    when the push service accepts the message: if the push fails or raises, the
    claim is undone so the alert is retried on the next run and still appears
    in the morning briefing. While push delivery is switched off no push is
    claimed at all. Held SMS / WhatsApp texts (alert_type ``text.*``) are sent
    through the alert delivery dispatcher instead, whatever the push switch."""
    from app.api.notifications import send_push_notifications
    from app.config import get_settings

    now = now or datetime.now(timezone.utc)
    claim_mark = now.isoformat()
    summary = {"due": 0, "released": 0, "users_notified": 0, "returned_for_retry": 0}
    push_on = bool(get_settings().secretaryai_push_delivery_enabled)
    try:
        due = (
            db.table("lola_deferred_alerts")
            .select("id,company_id,user_id,alert_type,title,body,data")
            .is_("released_at", "null")
            .lte("release_at", claim_mark)
            .order("release_at")
            .limit(limit)
            .execute()
        ).data or []
    except Exception:
        log.warning("Alert release: held alerts unavailable")
        return summary
    from app.alert_delivery.company_alerts import is_held_text

    texts = [r for r in due if is_held_text(r)]
    due = [r for r in due if not is_held_text(r)]
    if texts:
        summary["texts"] = await _release_held_texts(db, texts, claim_mark)
    if not push_on:
        summary["push_disabled"] = True
        return summary
    summary["due"] = len(due)
    per_user: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for row in due:
        try:
            claimed = (
                db.table("lola_deferred_alerts").update({"released_at": claim_mark})
                .eq("id", row["id"]).eq("company_id", row["company_id"])
                .is_("released_at", "null").execute()
            )
        except Exception:
            continue
        if not getattr(claimed, "data", None):
            continue
        per_user.setdefault((str(row["company_id"]), str(row["user_id"])), []).append(
            (str(row["id"]), str(row.get("title") or "")))
    for (company_id, user_id), claimed_rows in per_user.items():
        titles = [title for _, title in claimed_rows]
        body = (titles[0] if len(titles) == 1 else
                f"{len(titles)} updates while you were off. First: {titles[0]}")[:300]
        try:
            accepted = await send_push_notifications(
                db=db, company_id=company_id, title="Lola: while you were off", body=body,
                data={"type": "held_alerts", "count": len(titles)}, user_ids=[user_id])
        except Exception:
            log.warning("Alert release: push failed")
            accepted = False
        if accepted:
            summary["released"] += len(claimed_rows)
            summary["users_notified"] += 1
            continue
        # Undo only our own claim so the alert is not lost.
        for alert_id, _ in claimed_rows:
            try:
                db.table("lola_deferred_alerts").update({"released_at": None}) \
                    .eq("id", alert_id).eq("company_id", company_id) \
                    .eq("released_at", claim_mark).execute()
                summary["returned_for_retry"] += 1
            except Exception:
                log.warning("Alert release: could not return a held alert for retry")
    return summary


async def _release_held_texts(db, rows: list[dict], claim_mark: str) -> dict:
    """Send held SMS / WhatsApp texts (see alert_delivery.company_alerts).

    Same claim rule as pushes: a row is claimed with a conditional update so
    two workers never send it twice. Once the delivery ran, its result is in
    alert_deliveries and the claim stays (the original delivery key also
    stops a second send). Only an unexpected error returns the row for retry.
    """
    from app.alert_delivery.company_alerts import release_held_text

    out = {"due": len(rows), "released": 0, "sent": 0, "returned_for_retry": 0}
    for row in rows:
        try:
            claimed = (
                db.table("lola_deferred_alerts").update({"released_at": claim_mark})
                .eq("id", row["id"]).eq("company_id", row["company_id"])
                .is_("released_at", "null").execute()
            )
        except Exception:
            continue
        if not getattr(claimed, "data", None):
            continue
        try:
            result = await release_held_text(db, row)
        except Exception:
            log.warning("Alert release: held text failed; returned for retry")
            try:
                db.table("lola_deferred_alerts").update({"released_at": None}) \
                    .eq("id", row["id"]).eq("company_id", row["company_id"]) \
                    .eq("released_at", claim_mark).execute()
                out["returned_for_retry"] += 1
            except Exception:
                log.warning("Alert release: could not return a held text for retry")
            continue
        out["released"] += 1
        out["sent"] += int(result.get("sent") or 0)
    return out
