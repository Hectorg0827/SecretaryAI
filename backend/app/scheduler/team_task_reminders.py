"""Team task reminders: in-app only, no email/SMS.

For each live task whose reminder time has passed, record a 'reminder'
event in the task's history (shown in "My tasks") and stamp
last_reminded_at so the same task is reminded at most once a day.
Tenant-safe: every write is filtered by the task's own company_id.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.intelligence.team.tasks import reminders_due

log = logging.getLogger(__name__)
BATCH = 500


def send_due_reminders(db, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    summary = {"checked": 0, "reminded": 0, "errors": 0}
    try:
        rows = (db.table("team_tasks")
                .select("id,company_id,assigned_to,title,status,due_at,remind_at,last_reminded_at")
                .in_("status", ["open", "in_progress"]).lte("remind_at", now.isoformat())
                .limit(BATCH).execute().data)
    except Exception as exc:
        log.warning("Task reminder scan unavailable (%s)", type(exc).__name__)
        summary["errors"] += 1
        return summary
    rows = rows if isinstance(rows, list) else []
    summary["checked"] = len(rows)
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
        except Exception as exc:
            log.warning("Task reminder failed (%s)", type(exc).__name__)
            summary["errors"] += 1
    return summary
