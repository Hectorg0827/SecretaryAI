"""Plan my day: which of a rep's own customers need a visit, and what to bring.

Plain rules over invoices, licenses and saved visits. No AI is called here, so
planning a day costs nothing extra however many reps use it.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Iterable, Mapping

from app.intelligence.home_figures import _late as late_to_reorder

ZERO, CENT = Decimal("0"), Decimal("0.01")
DUE_SOON_DAYS = 7
RECENT_DAYS = 90
MIN_BUYERS = 2      # one other store is an accident, two is a pattern
IDEAS_SHOWN = 3
WEIGHT = {"past_due": 3, "late": 3, "follow_up": 2, "due_soon": 2}


def _dec(value) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _cents(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def payments(invoices: Iterable[Mapping], today: date) -> dict:
    """What is late now and what falls due within a week. Unknown balances are not counted."""
    late, soon = [], []
    for invoice in invoices:
        balance, due = _dec(invoice.get("balance_due")), _day(invoice.get("due_date"))
        if balance is None or balance <= 0 or due is None:
            continue
        days = (due - today).days
        if days < 0:
            late.append((balance, -days))
        elif days <= DUE_SOON_DAYS:
            soon.append((balance, days))
    return {
        "past_due": {"amount": _cents(sum((b for b, _ in late), ZERO)), "days": max(d for _, d in late)} if late else None,
        "due_soon": {"amount": _cents(sum((b for b, _ in soon), ZERO)), "days": min(d for _, d in soon)} if soon else None,
    }


def order_habit(invoices: Iterable[Mapping], today: date) -> dict | None:
    """Late against the customer's own habit, by the same rule as the Home page."""
    days = [d for i in invoices if (d := _day(i.get("invoice_date"))) and d <= today
            and (i.get("lines") or not i.get("line_items_observed", True))]
    return late_to_reorder(days, today)


def open_follow_up(visits: Iterable[Mapping]) -> dict | None:
    """The newest follow-up that no later visit marked as done."""
    rows = sorted(visits, key=lambda v: (str(v.get("created_at")), str(v.get("id"))), reverse=True)
    closed = {str((v.get("data") or {}).get("follow_up_done")) for v in rows}
    for visit in rows:
        text = str((visit.get("data") or {}).get("follow_up") or "").strip()
        if text and str(visit.get("id")) not in closed:
            return {"id": str(visit["id"]), "text": text, "date": str(visit["created_at"])[:10]}
    return None


def last_note(visits: Iterable[Mapping]) -> dict | None:
    rows = sorted(visits, key=lambda v: (str(v.get("created_at")), str(v.get("id"))), reverse=True)
    for visit in rows:
        text = str((visit.get("data") or {}).get("notes") or "").strip()
        if text and not text.startswith("Order-only visit"):
            return {"text": text, "date": str(visit["created_at"])[:10]}
    return None


def product_ideas(license_types: Mapping[str, str], invoices: Mapping[str, list[Mapping]],
                  catalog: Iterable[Mapping], today: date) -> dict[str, list[dict]]:
    """Products the rep's other customers with the SAME license type buy and this one does not.

    Comparing only within one license type keeps, for example, beer out of a
    liquor store's list. A customer whose license is not linked, or whose
    invoices came without product lines, gets no idea rather than a guess.
    """
    active = {str(p["id"]): p for p in catalog if p.get("id") and p.get("name") and p.get("active") is not False}
    year, recent, unsure = {}, {}, set()
    for account in license_types:
        year[account], recent[account] = set(), set()
        for invoice in invoices.get(account, []):
            when = _day(invoice.get("invoice_date"))
            if when is None or when > today:
                continue
            if not invoice.get("line_items_observed", True):
                unsure.add(account)
                continue
            for line in invoice.get("lines") or []:
                quantity = _dec(line.get("quantity"))
                if not line.get("sku") or quantity is None or quantity <= 0:
                    continue
                year[account].add(line["sku"])
                if when >= today - timedelta(days=RECENT_DAYS):
                    recent[account].add(line["sku"])
    out = {}
    for account, kind in license_types.items():
        if account in unsure or not year[account]:
            out[account] = []
            continue
        buyers = Counter(sku for other, k in license_types.items() if other != account and k == kind
                         for sku in recent[other] - year[account] if sku in active)
        ranked = sorted((r for r in buyers.items() if r[1] >= MIN_BUYERS),
                        key=lambda r: (-r[1], active[r[0]]["name"], r[0]))
        out[account] = [{"item_id": sku, "name": active[sku]["name"], "stores": n} for sku, n in ranked[:IDEAS_SHOWN]]
    return out


def score(row: Mapping) -> int:
    return sum(weight for key, weight in WEIGHT.items() if row.get(key))


# ── the rep's monthly goal ────────────────────────────────────────────────────

def _weekdays(first: date, last: date) -> int:
    return sum(1 for n in range((last - first).days + 1) if (first + timedelta(days=n)).weekday() < 5)


def month_pace(goal: Mapping | None, figures: Mapping, today: date) -> dict | None:
    """Up or down against where the rep should be by now, not against the whole month.

    The goal is spread over Monday to Friday, and today is not counted yet, so
    nobody starts the month or the morning in red.
    """
    amount = _dec((goal or {}).get("amount"))
    unit = (goal or {}).get("unit")
    if amount is None or amount <= 0 or unit not in ("cases", "dollars"):
        return None
    sold = _dec(figures.get("cases" if unit == "cases" else "sales"))
    if sold is None:
        return None
    start = today.replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    done = _weekdays(start, today - timedelta(days=1)) if today > start else 0
    expected = amount * done / _weekdays(start, end)
    whole = lambda v: str(v.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if unit == "dollars":
        difference = (sold - expected).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        gap = str(difference) if difference else "0"
    else:
        gap = whole(sold - expected)
    return {"unit": unit, "goal": whole(amount), "sold": whole(sold), "expected": whole(expected),
            "gap": "0" if gap == "-0" else gap, "to_go": whole(max(amount - sold, ZERO)),
            "days_left": _weekdays(today, end)}
