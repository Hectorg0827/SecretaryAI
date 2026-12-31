"""Team task rules: status transitions, who may see/change what, reminders.

Pure functions only. The API layer loads rows already filtered by the
authenticated company_id and passes them here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

STATUSES = ("open", "in_progress", "done", "cancelled")
LIVE_STATUSES = frozenset({"open", "in_progress"})
PRIORITIES = ("low", "normal", "high")

# Allowed status moves. Reopening a finished task is a manager decision.
_TRANSITIONS = {
    "open": {"in_progress", "done", "cancelled"},
    "in_progress": {"open", "done", "cancelled"},
    "done": {"open"},
    "cancelled": {"open"},
}
_MANAGER_ONLY = {("done", "open"), ("cancelled", "open"), ("open", "cancelled"),
                 ("in_progress", "cancelled")}

DEFAULT_REMINDER_LEAD = timedelta(hours=24)
REMINDER_REPEAT = timedelta(hours=24)


class TaskRuleError(ValueError):
    """A requested change breaks a task rule (maps to HTTP 409/403)."""


def check_transition(current: str, target: str, *, is_manager: bool) -> None:
    if current not in _TRANSITIONS or target not in _TRANSITIONS:
        raise TaskRuleError("Unknown task status")
    if target == current:
        raise TaskRuleError("Task already has this status")
    if target not in _TRANSITIONS[current]:
        raise TaskRuleError(f"A task cannot move from {current} to {target}")
    if (current, target) in _MANAGER_ONLY and not is_manager:
        raise PermissionError("Only an owner or manager can cancel or reopen tasks")


def can_view(task: dict, *, user_id: str, is_manager: bool) -> bool:
    return is_manager or task.get("assigned_to") == user_id or task.get("created_by") == user_id


def can_update_status(task: dict, *, user_id: str, is_manager: bool) -> bool:
    return is_manager or task.get("assigned_to") == user_id


def default_remind_at(due_at: datetime | None) -> datetime | None:
    if due_at is None:
        return None
    return due_at - DEFAULT_REMINDER_LEAD


@dataclass(frozen=True)
class ReminderDecision:
    task_id: str
    company_id: str
    assigned_to: str
    overdue: bool
    message: str


def reminders_due(tasks: list[dict], *, now: datetime) -> list[ReminderDecision]:
    """Pick live tasks whose reminder time has passed and that were not
    reminded within the repeat window. Never reminds done/cancelled tasks."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    out: list[ReminderDecision] = []
    for task in tasks:
        if task.get("status") not in LIVE_STATUSES:
            continue
        remind_at = parse_ts(task.get("remind_at"))
        if remind_at is None or remind_at > now:
            continue
        last = parse_ts(task.get("last_reminded_at"))
        if last is not None and now - last < REMINDER_REPEAT:
            continue
        due = parse_ts(task.get("due_at"))
        overdue = due is not None and due < now
        when = "is overdue" if overdue else (
            f"is due {due.date().isoformat()}" if due else "needs attention")
        out.append(ReminderDecision(
            task_id=str(task["id"]), company_id=str(task["company_id"]),
            assigned_to=str(task["assigned_to"]), overdue=overdue,
            message=f"Reminder: \"{task.get('title', 'Task')}\" {when}.",
        ))
    return out


def parse_ts(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result


def summarize(tasks: list[dict], *, now: datetime) -> dict:
    live = [t for t in tasks if t.get("status") in LIVE_STATUSES]
    overdue = [t for t in live if (d := parse_ts(t.get("due_at"))) is not None and d < now]
    due_week = [t for t in live if (d := parse_ts(t.get("due_at"))) is not None
                and now <= d <= now + timedelta(days=7)]
    return {"open": len(live), "overdue": len(overdue), "due_this_week": len(due_week)}
