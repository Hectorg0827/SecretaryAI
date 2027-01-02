"""Accounts payable: supplier bills plus duties, freight and broker invoices.

Input rows are normalized QuickBooks bills and vendor credits (see the
connector ``get_open_bills_read_only`` / ``get_vendor_credits_read_only``).
QuickBooks already reduces a bill's ``Balance`` by any credit applied to it,
so unapplied vendor credits are reported *separately* and never subtracted
from the bills a second time.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Iterable, Mapping

from app.intelligence.finance._money import (
    AGING_BUCKETS, OVERDUE_BUCKETS, ZERO, aging_bucket, check_currency, clean_text,
    money, optional_decimal, shown_lines, to_date, to_decimal,
)

CATEGORIES = ("supplier", "duties", "freight", "customs_broker", "other")
# Checked in this order: "customs broker" must not be read as "duties".
_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("customs_broker", ("customs broker", "broker", "brokerage", "customs clearance", "clearance")),
    ("duties", ("duty", "duties", "tariff", "excise", "cbp", "customs and border")),
    ("freight", ("freight", "shipping", "trucking", "drayage", "ocean", "carrier",
                 "logistics", "forwarder", "forwarding", "container", "cartage")),
)


def classify_bill(bill: Mapping[str, Any], overrides: Mapping[str, str] | None = None) -> tuple[str, str]:
    """(category, basis). A company setting always wins over the keyword guess."""
    vendor_id = str(bill.get("vendor_id") or "")
    if overrides and vendor_id in overrides and overrides[vendor_id] in CATEGORIES:
        return overrides[vendor_id], "company_setting"
    haystack = " ".join([
        str(bill.get("vendor_name") or ""),
        *[str(a) for a in bill.get("line_accounts") or []],
        *[str(d) for d in bill.get("line_descriptions") or []],
    ]).casefold()
    for category, words in _KEYWORDS:
        for word in words:
            if word in haystack:
                return category, f"keyword:{word}"
    return "supplier", "default"


def build_payables_report(
    bills: Iterable[Mapping[str, Any]],
    vendor_credits: Iterable[Mapping[str, Any]],
    *,
    as_of: date,
    currency: str,
    source_system: str,
    source_observed_at: str,
    vendor_categories: Mapping[str, str] | None = None,
    due_soon_days: int = 7,
    detail: bool = False,
) -> dict:
    """``detail`` adds every open bill, with what is on it, so a total can be opened."""
    currency = check_currency(currency)
    week_end = as_of + timedelta(days=due_soon_days - 1)
    buckets = {b: ZERO for b in AGING_BUCKETS}
    by_category = {c: ZERO for c in CATEGORIES}
    vendors: dict[str, dict] = {}
    due_this_week: list[dict] = []
    every_bill: list[dict] = []
    overdue_list: list[dict] = []
    skipped: list[dict] = []
    foreign: list[dict] = []
    seen: set[str] = set()
    currency_assumed = 0

    def vendor_entry(vid: str, name: str) -> dict:
        return vendors.setdefault(vid, {
            "vendor_id": vid, "vendor_name": name, "open": ZERO, "overdue": ZERO,
            "credits_available": ZERO, "bill_count": 0, "categories": set(),
        })

    for bill in bills:
        bill_id = str(bill.get("source_bill_id") or "")
        try:
            if not bill_id:
                raise ValueError("bill has no id")
            if bill_id in seen:
                raise ValueError("duplicate bill id")
            seen.add(bill_id)
            total = to_decimal(bill.get("total"), "bill total")
            balance = to_decimal(bill.get("balance"), "bill balance")
            if balance > total:
                raise ValueError("bill balance exceeds total")
            due = to_date(bill.get("due_date"), "bill due date")
        except ValueError as exc:
            skipped.append({"source_bill_id": bill_id or None, "reason": str(exc)})
            continue
        if balance == 0:
            continue
        bill_currency = bill.get("currency")
        if bill_currency and bill_currency != currency:
            foreign.append({"source_bill_id": bill_id, "currency": clean_text(bill_currency, 3),
                            "balance": money(balance)})
            continue
        if not bill_currency:
            currency_assumed += 1
        category, basis = classify_bill(bill, vendor_categories)
        bucket = aging_bucket(due, as_of)
        buckets[bucket] += balance
        by_category[category] += balance
        vid = str(bill.get("vendor_id") or "unknown")
        name = clean_text(bill.get("vendor_name")) or vid
        entry = vendor_entry(vid, name)
        entry["open"] += balance
        entry["bill_count"] += 1
        entry["categories"].add(category)
        row = {
            "source_bill_id": bill_id, "doc_number": clean_text(bill.get("doc_number"), 40) or None,
            "vendor_id": vid, "vendor_name": name, "category": category, "category_basis": basis,
            "due_date": due.isoformat() if due else None, "balance": money(balance),
            "days_overdue": (as_of - due).days if due and due < as_of else 0, "bucket": bucket,
        }
        if detail:
            try:
                issued = to_date(bill.get("txn_date"), "bill date")
            except ValueError:
                issued = None
            every_bill.append({**row, "date": issued.isoformat() if issued else None, "total": money(total),
                               "due_this_week": due is not None and as_of <= due <= week_end, "lines": shown_lines(bill.get("lines"))})
        if bucket in OVERDUE_BUCKETS:
            entry["overdue"] += balance
            overdue_list.append(row)
        elif due is not None and as_of <= due <= week_end:
            due_this_week.append(row)

    credits_total = ZERO
    credits_unknown = 0
    for credit in vendor_credits:
        if credit.get("currency") and credit.get("currency") != currency:
            continue
        try:
            remaining = optional_decimal(credit.get("balance"), "vendor credit balance")
        except ValueError:
            remaining = None
        if remaining is None:
            credits_unknown += 1
            continue
        if remaining == 0:
            continue
        vid = str(credit.get("vendor_id") or "unknown")
        entry = vendor_entry(vid, clean_text(credit.get("vendor_name")) or vid)
        entry["credits_available"] += remaining
        credits_total += remaining

    open_total = sum(buckets.values(), ZERO)
    overdue_total = sum((buckets[b] for b in OVERDUE_BUCKETS), ZERO)
    due_this_week.sort(key=lambda r: (r["due_date"], r["vendor_name"].casefold()))
    overdue_list.sort(key=lambda r: (-r["days_overdue"], r["vendor_name"].casefold()))
    vendor_rows = sorted(vendors.values(), key=lambda v: (-v["overdue"], -v["open"], v["vendor_name"].casefold()))
    exceptions = []
    if skipped:
        exceptions.append("bills_skipped_invalid")
    if foreign:
        exceptions.append("foreign_currency_bills_excluded")
    if credits_unknown:
        exceptions.append("vendor_credit_balance_unknown")
    if buckets["no_due_date"]:
        exceptions.append("bills_without_due_date")
    return {
        "as_of": as_of.isoformat(),
        "currency": currency,
        "source_system": source_system,
        "source_observed_at": source_observed_at,
        "accounting_reconciled": False,
        "currency_assumed_home_count": currency_assumed,
        "open_total": money(open_total),
        "overdue_total": money(overdue_total),
        "due_this_week_total": money(sum((to_decimal(r["balance"], "x") for r in due_this_week), ZERO)),
        "buckets": {b: money(v) for b, v in buckets.items()},
        "by_category": {c: money(v) for c, v in by_category.items()},
        "vendor_credits_available": money(credits_total),
        "net_if_credits_applied": money(max(open_total - credits_total, ZERO)),
        "due_this_week": due_this_week,
        "overdue": overdue_list,
        "vendors": [{
            **{k: v for k, v in row.items() if k not in {"open", "overdue", "credits_available", "categories"}},
            "open": money(row["open"]), "overdue": money(row["overdue"]),
            "credits_available": money(row["credits_available"]),
            "categories": sorted(row["categories"]),
        } for row in vendor_rows],
        **({"bills": every_bill} if detail else {}),
        "skipped": skipped,
        "foreign_currency_excluded": foreign,
        "exceptions": exceptions,
        "notes": [
            "Bill balances come from QuickBooks and already reflect credits applied there.",
            "Unapplied vendor credits are shown separately and are not subtracted twice.",
            "Duties, freight and broker categories are guessed from vendor and expense-account names "
            "unless the company has set a category for that vendor.",
        ],
    }
