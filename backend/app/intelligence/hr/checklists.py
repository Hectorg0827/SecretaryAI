"""Onboarding checklist templates per role and progress per new hire.

Builds on intelligence/hr/onboarding.py: each checklist item becomes an
HRRequirement so the same overdue / due-soon rules apply. Completion is
recorded by a person in the app; nothing here makes personnel decisions.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from app.intelligence.hr.onboarding import HRRequirement, assess_hr_requirements

ITEM_KINDS = ("onboarding", "training", "license", "policy_ack")
_KEY = re.compile(r"^[a-z0-9][a-z0-9_]{0,79}$")

# Starter templates an owner can adopt and edit. Plain, generic steps only.
DEFAULT_TEMPLATES: dict[str, list[dict]] = {
    "_all": [
        {"key": "read_company_rules", "title": "Read the company rules", "kind": "policy_ack", "due_offset_days": 1},
        {"key": "set_password", "title": "Sign in and set your own password", "kind": "onboarding", "due_offset_days": 1},
        {"key": "meet_manager", "title": "First check-in with your manager", "kind": "onboarding", "due_offset_days": 3},
    ],
    "sales_rep": [
        {"key": "learn_portfolio", "title": "Learn the brand portfolio and price book", "kind": "training", "due_offset_days": 7},
        {"key": "account_handover", "title": "Review your assigned accounts", "kind": "onboarding", "due_offset_days": 5},
    ],
    "warehouse": [
        {"key": "receiving_process", "title": "Walk through the receiving process", "kind": "training", "due_offset_days": 2},
        {"key": "forklift_cert", "title": "Upload forklift certification (if you drive one)", "kind": "license", "due_offset_days": 14},
    ],
    "compliance": [
        {"key": "state_registration_process", "title": "Read how we do state registrations", "kind": "training", "due_offset_days": 5},
        {"key": "calendar_review", "title": "Review the compliance calendar", "kind": "onboarding", "due_offset_days": 3},
    ],
    "accounting": [
        {"key": "ar_ap_process", "title": "Learn our invoicing and bill-pay process", "kind": "training", "due_offset_days": 5},
    ],
    "back_office": [
        {"key": "office_templates", "title": "Review the office document templates", "kind": "training", "due_offset_days": 5},
    ],
    "manager": [
        {"key": "team_tasks", "title": "Set up your team's recurring tasks", "kind": "onboarding", "due_offset_days": 7},
    ],
}


def default_items(role: str) -> list[dict]:
    return [dict(item) for item in DEFAULT_TEMPLATES["_all"] + DEFAULT_TEMPLATES.get(role, [])]


def validate_items(items: list[dict]) -> list[dict]:
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise ValueError("A checklist needs 1 to 100 items")
    seen, clean = set(), []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each checklist item must be an object")
        key, title = item.get("key"), str(item.get("title", "")).strip()
        kind, offset = item.get("kind", "onboarding"), item.get("due_offset_days", 7)
        if not isinstance(key, str) or not _KEY.fullmatch(key) or key in seen:
            raise ValueError("Each item needs a unique lowercase key")
        if not 1 <= len(title) <= 200:
            raise ValueError("Each item needs a title up to 200 characters")
        if kind not in ITEM_KINDS:
            raise ValueError(f"Item kind must be one of {', '.join(ITEM_KINDS)}")
        if not isinstance(offset, int) or isinstance(offset, bool) or not 0 <= offset <= 365:
            raise ValueError("due_offset_days must be a whole number from 0 to 365")
        seen.add(key)
        clean.append({"key": key, "title": title, "kind": kind, "due_offset_days": offset})
    return clean


def progress(company_id: str, assignment: dict, completions: list[dict], *, as_of: date) -> dict:
    """Progress for one new hire. Completions come from the app (source record
    = completion row), so each completed item is documented."""
    start = assignment["start_date"]
    if isinstance(start, str):
        start = date.fromisoformat(start)
    done = {c["item_key"]: c for c in completions
            if c.get("company_id") == company_id and c.get("assignment_id") == assignment["id"]}
    requirements = []
    for item in assignment["items"]:
        completion = done.get(item["key"])
        completed_on = None
        if completion:
            completed_on = _as_date(completion.get("completed_at"))
            if completed_on and completed_on > as_of:
                completed_on = as_of
        requirements.append(HRRequirement(
            company_id=company_id, employee_ref=str(assignment["user_id"]),
            requirement_id=item["key"], requirement_kind=item["kind"],
            due_on=start + timedelta(days=item["due_offset_days"]),
            completed_on=completed_on,
            # Template items are company-authored records in Lion BI.
            source_record_id=str(assignment["id"]), source_revision=item["key"],
        ))
    statuses = assess_hr_requirements(company_id, tuple(requirements), as_of=as_of)
    by_key = {s.requirement_id: s for s in statuses}
    items = [{**item, "status": by_key[item["key"]].status,
              "due_on": by_key[item["key"]].due_on.isoformat()} for item in assignment["items"]]
    total = len(items)
    completed = sum(i["status"] == "completed" for i in items)
    return {
        "assignment_id": str(assignment["id"]), "user_id": str(assignment["user_id"]),
        "start_date": start.isoformat(), "items": items, "total": total,
        "completed": completed, "overdue": sum(i["status"] == "overdue" for i in items),
        "percent": (completed * 100) // total if total else 0,
    }


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
