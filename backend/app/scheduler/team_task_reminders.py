"""Team task reminders: in-app only, no email/SMS.

For each live task whose reminder time has passed, record a 'reminder'
event in the task's history (shown in "My tasks") and stamp
last_reminded_at so the same task is reminded at most once a day.
Tenant-safe: every write is filtered by the task's own company_id.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.intelligence.team.tasks import REMINDER_REPEAT, reminders_due

log = logging.getLogger(__name__)
BATCH = 500
MAX_BATCHES = 20
_COLUMNS = "id,company_id,assigned_to,title,status,due_at,remind_at,last_reminded_at"


def _eligible_batch(db, now: datetime, never_reminded: bool) -> list[dict]:
    """Only tasks that can be reminded now: the repeat-window cutoff is applied
    in the query, before the limit, so already-reminded tasks never fill a batch."""
    query = (db.table("team_tasks").select(_COLUMNS)
             .in_("status", ["open", "in_progress"]).lte("remind_at", now.isoformat()))
    if never_reminded:
        query = query.is_("last_reminded_at", "null")
    else:
        query = query.lt("last_reminded_at", (now - REMINDER_REPEAT).isoformat())
    rows = query.order("remind_at").limit(BATCH).execute().data
    return rows if isinstance(rows, list) else []


def send_due_reminders(db, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    summary = {"checked": 0, "reminded": 0, "errors": 0}
    for never_reminded in (True, False):
        for _ in range(MAX_BATCHES):
            try:
                rows = _eligible_batch(db, now, never_reminded)
            except Exception as exc:
                log.warning("Task reminder scan unavailable (%s)", type(exc).__name__)
                summary["errors"] += 1
                return summary
            summary["checked"] += len(rows)
            sent = _remind(db, rows, now, summary)
            # Reminded tasks leave the eligible set, so the next batch moves on.
            # Stop on a short batch, or if nothing could be reminded (no progress).
            if len(rows) < BATCH or sent == 0:
                break
    return summary


def _remind(db, rows: list[dict], now: datetime, summary: dict) -> int:
    sent = 0
    for decision in reminders_due(rows, now=now):
        try:
            updated = (db.table("team_tasks").update({"last_reminded_at": now.isoformat()})
                       .eq("id", decision.task_id).eq("company_id", decision.company_id)
                       .in_("status", ["open", "in_progress"]).execute().data)
            if not updated:
                continue  # finished or changed since the scan
            db.table("team_task_events").insert({
                "company_id": decision.company_id, "task_id": decision.task_id,
                "event_type": "reminder", "actor_id": None, "note": decision.message,
            }).execute()
            summary["reminded"] += 1
            sent += 1
        except Exception as exc:
            log.warning("Task reminder failed (%s)", type(exc).__name__)
            summary["errors"] += 1
    return sent
