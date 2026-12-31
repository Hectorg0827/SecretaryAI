"""Settings and queue rows for order entry."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from app.intelligence.sales_ops.order_match import fold
from app.scheduler.briefing_schedule import company_zone

log = logging.getLogger(__name__)
DEFAULTS: dict[str, Any] = {
    "collect_on": False, "collect_times": ["13:00", "16:00"], "send_desk_orders": False, "send_rep_orders": False,
    "field_order_route": "queue", "field_order_email": "",
    "check_back_emails": False, "last_slot": "", "last_collected_at": None, "last_result": None, "last_error": "",
}
# If the servers were down at the set time, still gather until this much later.
CATCH_UP = timedelta(hours=2)
PAGE, MAX_OPEN = 500, 20_000
OPEN_STATES = ("none", "failed", "sending")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def rows(result: Any) -> list[dict]:
    data = getattr(result, "data", None)
    if not isinstance(data, list):
        raise ValueError("Source returned no row list")
    return [r for r in data if isinstance(r, dict)]


def read_settings(db, company_id: str) -> dict:
    found = rows(db.table("order_entry_settings").select("*").eq("company_id", company_id).execute())
    return {**DEFAULTS, **{k: v for k, v in (found[0] if found else {}).items() if k in DEFAULTS and v is not None}}


def save_settings(db, company_id: str, values: Mapping[str, Any]) -> None:
    written = rows(db.table("order_entry_settings").upsert(
        {**values, "company_id": company_id, "updated_at": now_iso()}, on_conflict="company_id").execute())
    if len(written) != 1:
        raise RuntimeError("Settings were not saved")


def clean_times(values: list[str]) -> list[str]:
    """Sorted, unique "HH:MM" times. Raises ValueError with a message safe to show."""
    out = set()
    for value in values:
        m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(value).strip())
        if not m:
            raise ValueError("Write each time like 13:00")
        out.add(f"{int(m.group(1)):02d}:{m.group(2)}")
    if not 1 <= len(out) <= 6:
        raise ValueError("Choose between 1 and 6 times")
    return sorted(out)


def due_slot(settings: Mapping[str, Any], company: Mapping[str, Any], now: datetime) -> Optional[str]:
    """"2026-12-30 13:00" when a set time has just passed and was not done yet."""
    if not settings.get("collect_on"):
        return None
    zone = company_zone(dict(company))
    local = now.astimezone(zone)
    for value in sorted(settings.get("collect_times") or [], reverse=True):
        hour, minute = map(int, value.split(":"))
        at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at <= local < at + CATCH_UP:
            slot = at.strftime("%Y-%m-%d %H:%M")
            return None if str(settings.get("last_slot") or "") >= slot else slot
    return None


def next_time(settings: Mapping[str, Any], company: Mapping[str, Any], now: datetime) -> Optional[str]:
    """The next set time as an ISO timestamp, for telling people when."""
    if not settings.get("collect_on"):
        return None
    local = now.astimezone(company_zone(dict(company)))
    for day in (0, 1):
        for value in sorted(settings.get("collect_times") or []):
            hour, minute = map(int, value.split(":"))
            at = (local + timedelta(days=day)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if at > local:
                return at.isoformat()
    return None


def open_orders(db, company_id: str, *, rep_id: Optional[str] = None) -> list[dict]:
    """Every order still waiting to be entered, newest first."""
    found: list[dict] = []
    for start in range(0, MAX_OPEN, PAGE):
        q = (db.table("order_queue").select("*").eq("company_id", company_id).in_("entry_state", OPEN_STATES)
             .in_("status", ("needs_review", "new", "checked", "on_hold")))
        if rep_id:
            q = q.eq("assigned_rep_id", rep_id)
        page = rows(q.order("created_at", desc=True).order("id").range(start, start + PAGE - 1).execute())
        found.extend(page)
        if len(page) < PAGE:
            return found
    raise ValueError("Too many waiting orders to read at once")


def recently_entered(db, company_id: str) -> list[dict]:
    return rows(db.table("order_queue").select("id,account_name,entry_state,entry_note,entered_at,qb_estimate_number,match_result")
                .eq("company_id", company_id).in_("entry_state", ("entered", "by_hand")).order("entered_at", desc=True).limit(10).execute())


def is_rep_order(order: Mapping[str, Any]) -> bool:
    return bool(order.get("assigned_rep_id")) or order.get("source") == "rep"


def remembered_words(db, company_id: str) -> dict[str, dict[str, str]]:
    """customer id -> {wording: product id}, from orders a person already entered.

    Wording whose size was worked out for that one order is left out: the next
    order may leave out a different size.
    """
    out: dict[str, dict[str, str]] = {}
    try:
        done = rows(db.table("order_queue").select("match_result,entered_at").eq("company_id", company_id)
                    .in_("entry_state", ("entered", "by_hand")).order("entered_at", desc=True).limit(500).execute())
    except Exception:
        log.warning("Earlier order wording unavailable")
        return out
    for order in done:
        match = order.get("match_result") or {}
        customer = str((match.get("customer") or {}).get("customer_id") or "")
        for line in match.get("lines") or []:
            words = fold(line.get("asked"))
            if customer and words and line.get("item_id") and not line.get("size_filled"):
                out.setdefault(customer, {}).setdefault(words, str(line["item_id"]))
    return out
