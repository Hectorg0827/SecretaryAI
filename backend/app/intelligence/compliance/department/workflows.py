"""Status machines, checklists, trade-practice checks, recalls and the calendar.

Nothing here files, submits or sends anything. "submitted_externally" only
RECORDS that a person filed something themselves, with their reference.
Checklist items are prompts for a person to confirm against official
guidance, not statements of law.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable, Optional, Protocol

from .rulebook import Resolution, parse_decimal


class WorkflowError(ValueError):
    pass


def check_transition(machine: dict[str, set[str]], current: str, target: str) -> None:
    if target not in machine.get(current, set()):
        raise WorkflowError(f"Cannot move from '{current}' to '{target}'")


EXCISE_DRAFT_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"ready_for_review", "void"},
    "ready_for_review": {"draft", "approved_for_manual_filing", "void"},
    "approved_for_manual_filing": {"filed_externally", "void"},
    "filed_externally": set(),
    "void": set(),
}

PACKET_TYPES = (
    "ttb_excise_return_prep", "ttb_operations_report_prep", "state_excise_return_prep",
    "permit_application_prep", "permit_amendment_prep", "other",
)
PACKET_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"ready_for_review", "void"},
    "ready_for_review": {"draft", "signed_off", "void"},
    "signed_off": {"submitted_externally", "void"},
    "submitted_externally": {"accepted", "rejected"},
    "accepted": set(),
    "rejected": {"draft"},
    "void": set(),
}

# ─── Journey ─────────────────────────────────────────────────────────────────

JOURNEY_STAGES: dict[str, tuple[str, ...]] = {
    "licenses_permits": ("organic_certificate", "fsvp_program", "fda_prior_notice", "organic_import_certificate",
                         "ttb_importer_permit", "ttb_wholesaler_permit",
                         "state_importer_license", "state_wholesaler_license",
                         "fda_facility_registration", "export_license_or_certificate",
                         "other_license"),
    "product_approval": ("formula_approval", "lab_analysis", "hemp_coa"),
    "labels": ("cola_application", "cola_waiver", "label_checklist", "fda_food_label", "organic_label_review"),
    "brand_registration": ("brand_registration_intake", "state_brand_registration"),
}
JOURNEY_ITEM_TYPES = tuple(t for types in JOURNEY_STAGES.values() for t in types)
JOURNEY_STATUSES = ("not_started", "in_progress", "submitted", "approved", "rejected",
                    "expired", "waived", "not_applicable")
JOURNEY_TRANSITIONS: dict[str, set[str]] = {
    "not_started": {"in_progress", "not_applicable"},
    "in_progress": {"submitted", "not_started", "not_applicable", "waived"},
    "submitted": {"approved", "rejected", "in_progress"},
    "approved": {"expired", "in_progress"},
    "rejected": {"in_progress"},
    "expired": {"in_progress"},
    "waived": {"in_progress"},
    "not_applicable": {"not_started"},
}
# Product defaults (not legal facts): how early to remind before expiry.
DEFAULT_REMINDER_DAYS = 90
HEMP_COA_REMINDER_DAYS = 30

_CONFIRM = "Confirm against the official guidance link before relying on this item."
CHECKLIST_TEMPLATES: dict[str, list[str]] = {
    "label_checklist": [
        "Brand name shown as approved", "Class/type designation", "Alcohol content statement",
        "Net contents", "Name and address of importer/bottler",
        "Country of origin statement (imports)", "Government health warning statement",
        "Allergen/sulfite or other declarations, if any apply",
        "Matches the approved COLA (or the waiver applies)",
    ],
    "brand_registration_intake": [
        "Approved COLA or waiver on file", "Brand owner / supplier authorization letter",
        "Product specs: category, ABV, container sizes", "Label images (front/back)",
        "Price and distributor information if the state asks for it",
        "State registration fee confirmed in the rulebook (verified)",
    ],
    "hemp_coa": [
        "Lab is accredited for the test method", "Batch/lot on COA matches product lot",
        "Total THC result per serving and per container recorded",
        "COA date is within the re-check window", "State rule verified in the rulebook",
    ],
    "cola_application": [
        "Label artwork final", "Formula/lab analysis done if required",
        "Importer permit number recorded", "Application reference recorded",
    ],
    "formula_approval": ["Ingredient list", "Process description", "Reference number recorded"],
    "fda_facility_registration": [
        "Foreign producer's FDA registration number recorded", "U.S. warehouse registered if it stores food or drinks",
        "DUNS number on file", "Renewed in the last October-December window of an even year",
    ],
    "fda_prior_notice": [
        "Broker or filer chosen", "Producer's FDA registration number given to the broker",
        "Notice confirmation number saved for each shipment",
    ],
    "fsvp_program": [
        "Qualified person named", "Hazard analysis written for this product", "Supplier checked (audit, tests or records)",
        "FSVP importer name, email and DUNS given to the customs broker", "Review date set, three years at most",
    ],
    "fda_food_label": [
        "Product name and net contents", "Ingredient list", "Nutrition Facts, or the small-business exemption filed",
        "Allergens declared", "Name and address of the maker or importer", "Country of origin",
    ],
    "organic_certificate": [
        "Producer's organic certificate is current", "Checked in USDA's Organic Integrity Database",
        "Our own certification confirmed, or the sealed-product exemption applies", "Records kept for at least 3 years",
    ],
    "organic_import_certificate": [
        "Certificate requested from the producer's certifier before shipping", "Number given to the customs broker",
        "Quantity on the certificate matches the shipment",
    ],
    "organic_label_review": [
        "Category chosen: 100 percent organic, organic, or made with organic", "Certifier reviewed and stamped the label",
        "Certifier's full name shown on the label", "Sulfites checked (wine)", "USDA seal used only if allowed",
        "Approved label sent with the COLA application",
    ],
    "lab_analysis": ["Accredited lab", "Lot/batch matches", "Report stored"],
}


def checklist_for(item_type: str) -> dict:
    items = CHECKLIST_TEMPLATES.get(item_type, [])
    return {"item_type": item_type,
            "items": [{"label": label, "done": False} for label in items],
            "notice": _CONFIRM}


def default_reminder_days(item_type: str) -> int:
    return HEMP_COA_REMINDER_DAYS if item_type == "hemp_coa" else DEFAULT_REMINDER_DAYS


def _d(value: Any) -> Optional[date]:
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value)[:10])


def journey_reminder(item: dict, today: date) -> Optional[dict]:
    expires = _d(item.get("expires_on"))
    if expires is None or item.get("status") in ("not_applicable", "waived"):
        return None
    days_left = (expires - today).days
    reminder_days = int(item.get("renewal_reminder_days") or default_reminder_days(
        str(item.get("item_type"))))
    if days_left < 0:
        level = "expired"
    elif days_left <= reminder_days:
        level = "renew_now"
    else:
        return None
    return {"item_id": item.get("id"), "title": item.get("title"), "expires_on": expires.isoformat(),
            "days_left": days_left, "level": level}


# ─── Trade practice ──────────────────────────────────────────────────────────

TRADE_PRACTICE_KINDS = ("gift", "discount", "promotion")


def check_trade_practice(*, kind: str, value_usd: Any, jurisdictions: Iterable[str],
                         product_category: str, resolver: Callable[..., Resolution]) -> dict:
    """Rule-driven check. Only verified rules can clear or block; otherwise a
    person must review. Verified rule value_json may hold
    {"prohibited": true} or {"max_value_usd": "<decimal>"}."""
    if kind not in TRADE_PRACTICE_KINDS:
        raise WorkflowError("kind must be gift, discount or promotion")
    amount = parse_decimal(value_usd)
    if amount is None or amount < 0:
        raise WorkflowError("value_usd must be a non-negative decimal string")
    findings = []
    overall = "within_verified_limits"
    rank = {"within_verified_limits": 0, "needs_person_review": 1, "blocked_by_verified_rule": 2}
    for code in jurisdictions:
        res = resolver(rule_key=f"trade_practice.{kind}", jurisdiction_code=code,
                       product_category=product_category)
        rule = res.rule
        if not res.usable or rule is None:
            outcome = "needs_person_review"
            why = ("No verified rule. A person must confirm this with the official link"
                   + (f" ({rule.source_url})" if rule and rule.source_url else "") + ".")
        elif rule.value_json.get("prohibited") is True:
            outcome, why = "blocked_by_verified_rule", "A verified rule prohibits this."
        elif rule.value_json.get("max_value_usd") is not None:
            limit = Decimal(str(rule.value_json["max_value_usd"]))
            if amount <= limit:
                outcome, why = "within_verified_limits", f"At or under the verified limit {limit}."
            else:
                outcome, why = "blocked_by_verified_rule", f"Over the verified limit {limit}."
        else:
            outcome = "needs_person_review"
            why = rule.value_text or "The verified rule has no machine-checkable limit; a person must review."
        findings.append({"jurisdiction_code": code, "outcome": outcome, "explanation": why,
                         "rule_id": rule.id if rule else None,
                         "source_url": rule.source_url if rule else None})
        if rank[outcome] > rank[overall]:
            overall = outcome
    if not findings:
        overall = "needs_person_review"
    return {"kind": kind, "value_usd": str(amount), "product_category": product_category,
            "overall": overall, "findings": findings,
            "notice": "Not legal advice. Unverified rules always need a person to confirm."}


# ─── Recalls ─────────────────────────────────────────────────────────────────

RECALL_STATUSES = ("open", "investigating", "notifying", "retrieving", "closed")
RECALL_TRANSITIONS: dict[str, set[str]] = {
    "open": {"investigating", "closed"},
    "investigating": {"notifying", "closed"},
    "notifying": {"retrieving", "closed"},
    "retrieving": {"closed"},
    "closed": set(),
}
RECALL_STEPS = [
    "Stop selling and shipping the affected lot",
    "Identify every customer who received the lot",
    "Decide with a person who must be notified (regulators, customers, supplier)",
    "Draft notices for human approval (nothing is sent automatically)",
    "Record quantities retrieved or destroyed",
    "Close with a written summary",
]


class LotTraceabilitySource(Protocol):
    def find_distribution(self, company_id: str, sku: str, lot_code: str) -> Optional[list[dict]]:
        """Shipments/movements for sku+lot, or None when no lot source is connected."""


class NoLotTraceability:
    def find_distribution(self, company_id: str, sku: str, lot_code: str) -> Optional[list[dict]]:
        return None


def recall_affected(source: LotTraceabilitySource, company_id: str, sku: str,
                    lot_code: str) -> dict:
    rows = source.find_distribution(company_id, sku, lot_code)
    if rows is None:
        return {"traceability_connected": False, "shipments": [],
                "message": "Lot traceability is not connected; affected customers must be "
                           "identified by a person."}
    return {"traceability_connected": True, "shipments": rows,
            "message": f"{len(rows)} shipment record(s) found for this lot."}


# ─── Calendar ────────────────────────────────────────────────────────────────


def _period_due(period_end: date, day_of_following_month: int) -> date:
    year, month = (period_end.year + (period_end.month // 12), period_end.month % 12 + 1)
    import calendar
    last = calendar.monthrange(year, month)[1]
    if not 1 <= day_of_following_month <= 31:
        raise WorkflowError("day_of_following_month must be 1-31")
    # A day past the month's end means the month's last day. Weekend/holiday
    # shifts are NOT applied: the reviewer must check them.
    return date(year, month, min(day_of_following_month, last))


def last_period(today: date, months: int = 1) -> tuple[date, date]:
    """The latest finished reporting period. Two-month periods start in odd months."""
    months = months if months in (1, 2, 3, 6, 12) else 1
    index = today.year * 12 + today.month - 1
    start = index - index % months - months
    end = start + months
    return (date(start // 12, start % 12 + 1, 1),
            date(end // 12, end % 12 + 1, 1) - timedelta(days=1))


def upcoming_deadlines(rule: Any, today: date, horizon: date) -> list[tuple[date, date, date]]:
    """(due, period start, period end) for one confirmed deadline rule."""
    day = rule.value_json.get("day_of_following_month")
    if not day:
        return []
    months = int(rule.value_json.get("period_months") or 1)
    start, end = last_period(today, months)
    out = []
    while (due := _period_due(end, int(day))) <= horizon:
        if due >= today:
            out.append((due, start, end))
        start, end = last_period(end + timedelta(days=1 + 31 * months), months)
    return out


def build_calendar(*, today: date, days: int, journey_items: Iterable[dict],
                   packets: Iterable[dict], drafts: Iterable[dict], manual: Iterable[dict],
                   deadline_resolutions: Iterable[Resolution]) -> dict:
    horizon = today + timedelta(days=days)
    dated: list[dict] = []
    needs_confirmation: list[dict] = []

    def add(entry: dict) -> None:
        when = _d(entry.get("date"))
        if when is not None and when <= horizon:
            dated.append(entry)

    for item in journey_items:
        if item.get("status") in ("not_applicable", "waived"):
            continue
        if item.get("due_on"):
            add({"date": str(item["due_on"])[:10], "title": f"Due: {item.get('title')}",
                 "kind": "journey_due", "source_type": "journey_item", "source_id": item.get("id"),
                 "verified_deadline": False, "owner_entered": True})
        exp = _d(item.get("expires_on"))
        if exp:
            add({"date": exp.isoformat(), "title": f"Expires: {item.get('title')}",
                 "kind": "expiry", "source_type": "journey_item", "source_id": item.get("id"),
                 "verified_deadline": False, "owner_entered": True})
            reminder = exp - timedelta(days=int(item.get("renewal_reminder_days")
                                                or default_reminder_days(str(item.get("item_type")))))
            add({"date": reminder.isoformat(), "title": f"Start renewal: {item.get('title')}",
                 "kind": "renewal_reminder", "source_type": "journey_item",
                 "source_id": item.get("id"), "verified_deadline": False, "owner_entered": True})
    from .market_access import calendar_entries
    for packet in packets:
        for entry in calendar_entries(packet):
            add(entry)
        if packet.get("status") in ("draft", "ready_for_review", "signed_off") and packet.get("due_on"):
            add({"date": str(packet["due_on"])[:10], "title": f"Filing packet: {packet.get('packet_type')}",
                 "kind": "filing", "source_type": "filing_packet", "source_id": packet.get("id"),
                 "verified_deadline": bool(packet.get("due_rule_id")), "owner_entered": False})
    for draft in drafts:
        if draft.get("status") in ("draft", "ready_for_review"):
            needs_confirmation.append({"title": f"Excise draft {draft.get('jurisdiction_code')} "
                                                f"{draft.get('period_start')}..{draft.get('period_end')} "
                                                "awaiting review",
                                       "source_type": "excise_draft", "source_id": draft.get("id")})
    for entry in manual:
        if entry.get("status", "open") == "open":
            add({"date": str(entry.get("due_on"))[:10], "title": entry.get("title"),
                 "kind": entry.get("kind") or "manual", "source_type": "manual",
                 "source_id": entry.get("id"), "verified_deadline": False, "owner_entered": True})
    for res in deadline_resolutions:
        rule = res.rule
        if res.usable and rule is not None and rule.value_json.get("day_of_following_month"):
            for due, start, end in upcoming_deadlines(rule, today, horizon):
                add({"date": due.isoformat(), "title": rule.title, "kind": "filing_deadline",
                     "source_type": "rulebook", "source_id": rule.id,
                     "period_start": start.isoformat(), "period_end": end.isoformat(),
                     "jurisdiction_code": rule.jurisdiction_code,
                     "verified_deadline": True, "source_url": rule.source_url,
                     "owner_entered": False})
        elif res.usable and rule is not None and (rule.value_text or rule.value_json):
            continue  # confirmed, and it sets no date for this company
        else:
            needs_confirmation.append({
                "title": (rule.title if rule else res.rule_key) + " - deadline not verified",
                "source_type": "rulebook", "source_id": rule.id if rule else None,
                "source_url": rule.source_url if rule else None,
                "message": "A person must confirm this deadline with the official link.",
            })
    dated.sort(key=lambda e: (e["date"], e["title"] or ""))
    overdue = [e for e in dated if _d(e["date"]) < today]
    return {"today": today.isoformat(), "horizon": horizon.isoformat(), "entries": dated,
            "overdue_count": len(overdue), "needs_confirmation": needs_confirmation}
