"""Answers "what does this company's confirmed rulebook say?" for other modules."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Callable, Optional

from .rulebook import Resolution, Rule, resolve
from .workflows import journey_reminder, upcoming_deadlines

RULES, JOURNEY = "compliance_rulebook_rules", "compliance_journey_items"


def read_own_rules(db, company_id: str) -> list[Rule]:
    """The company's own rules only. Shared starting values are never facts."""
    from app.intelligence.pricing.sources import read_all
    return [Rule.from_row(r) for r in read_all(db, RULES, "*", company_id, order="id")]


def lookup(rules: list[Rule], company_id: str, *, now: Optional[datetime] = None) -> Callable[[str, str, str], Resolution]:
    now = now or datetime.now(timezone.utc)
    return lambda key, state, category: resolve(rules, rule_key=key, jurisdiction_code=f"US-{state}",
                                                product_category=category, company_id=company_id, now=now)


def deadline_rules(rules: list[Rule], company_id: str, *, now: Optional[datetime] = None) -> list[Rule]:
    """Confirmed state return deadlines that set a day of the month."""
    now = now or datetime.now(timezone.utc)
    out = []
    for code in ("US-NY", "US-NJ", "US-FL"):
        found = resolve(rules, rule_key="excise_return.due_rule", jurisdiction_code=code, company_id=company_id, now=now)
        if found.usable and found.rule and found.rule.jurisdiction_code == code and found.rule.value_json.get("day_of_following_month"):
            out.append(found.rule)
    return out


def _alert(kind: str, item_id: str, name: str, when: date, today: date, message: str, action: str, state: str = "",
           url: Optional[str] = None) -> dict:
    days = (when - today).days
    return {"id": f"{kind}:{item_id}", "alert_type": kind, "priority": "critical" if days <= 14 else "warning" if days <= 60 else "info",
            "state_code": state, "item_name": name, "days_until": days, "message": message, "action_required": action,
            "estimated_fee": None, "expiry_date": when.isoformat(), "renewal_url": url}


def tracker_alerts(items: list[dict], today: date) -> list[dict]:
    """Expirations and due dates people entered in the product tracker."""
    out = []
    for item in items:
        if item.get("status") in ("not_applicable", "waived"):
            continue
        name, state = str(item.get("title") or "Tracked item"), str(item.get("jurisdiction_code") or "").removeprefix("US").strip("-")
        reminder = journey_reminder(item, today)
        if reminder:
            when = date.fromisoformat(reminder["expires_on"])
            text = f"{name} expired on {when}" if reminder["level"] == "expired" else f"{name} expires on {when}"
            out.append(_alert("tracker_expiry", str(item["id"]), name, when, today, text, "Renew it, then update the date in Compliance", state))
        due = item.get("due_on")
        if due and item.get("status") not in ("approved", "submitted"):
            when = date.fromisoformat(str(due)[:10])
            if (when - today).days <= 30:
                out.append(_alert("tracker_due", str(item["id"]), name, when, today, f"{name} is due on {when}", "Finish it or change the date", state))
    return out


def filing_alerts(rules: list[Rule], today: date, filed: set[tuple[str, str]], *, days: int = 21) -> list[dict]:
    """Tax returns due soon. ``filed`` holds (place, period end) already filed."""
    from datetime import timedelta
    out = []
    for rule in rules:
        for due, start, end in upcoming_deadlines(rule, today, today + timedelta(days=days)):
            if (rule.jurisdiction_code, end.isoformat()) in filed:
                continue
            state = rule.jurisdiction_code[3:]
            out.append(_alert("tax_return_due", f"{state}:{end}", f"{state} alcohol tax return", due, today,
                              f"{state} alcohol tax return for {start} to {end} is due on {due}",
                              "Open Compliance, review the tax report, then file it yourself", state, rule.source_url))
    return out
