"""Office helpers: fill document templates and suggest calendar slots."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from app.intelligence.team.tasks import LIVE_STATUSES, parse_ts

_PLACEHOLDER = re.compile(r"\{\{\s*([a-z][a-z0-9_]{0,40})\s*\}\}")
MAX_VALUE = 500


def placeholders(body: str) -> list[str]:
    return list(dict.fromkeys(_PLACEHOLDER.findall(body or "")))


def render(body: str, values: dict[str, str]) -> dict:
    """Plain-text substitution only (no code, no formatting language).
    Missing values stay visible as [[name]] so nothing is silently invented."""
    clean = {}
    for key, value in (values or {}).items():
        if not isinstance(value, str) or len(value) > MAX_VALUE:
            raise ValueError(f"Value for {key} must be text up to {MAX_VALUE} characters")
        clean[key] = value
    missing = [name for name in placeholders(body) if not clean.get(name, "").strip()]

    def fill(match: re.Match) -> str:
        name = match.group(1)
        return clean[name] if clean.get(name, "").strip() else f"[[{name}]]"

    return {"text": _PLACEHOLDER.sub(fill, body), "missing": missing}


def suggest_schedule(tasks: list[dict], *, today: date, days: int = 5,
                     day_start: int = 9, day_end: int = 17, block_hours: int = 1) -> list[dict]:
    """Suggest one work block per live task, earliest due date first, on
    weekdays before the due date when possible. A suggestion, not a booking."""
    live = [t for t in tasks if t.get("status") in LIVE_STATUSES]
    def order(task: dict):
        due = parse_ts(task.get("due_at"))
        rank = {"high": 0, "normal": 1, "low": 2}.get(task.get("priority"), 1)
        return (due is None, due.timestamp() if due else 0.0, rank)

    live.sort(key=order)
    slots: list[datetime] = []
    cursor, workdays = today, 0
    while workdays < days:
        if cursor.weekday() < 5:
            workdays += 1
            slots.extend(datetime.combine(cursor, time(hour))
                         for hour in range(day_start, day_end, block_hours))
        cursor += timedelta(days=1)
    out = []
    for task, slot in zip(live, slots):
        due = parse_ts(task.get("due_at"))
        out.append({
            "task_id": str(task["id"]), "title": task.get("title", ""),
            "suggested_start": slot.isoformat(), "duration_minutes": block_hours * 60,
            "due_at": due.isoformat() if due else None,
            "after_due": bool(due and slot.date() > due.date()),
        })
    return out
