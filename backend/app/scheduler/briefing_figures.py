"""Figures for the morning email: sales against last year, and who is overdue.

Read-only. Each part is None when its source could not be read, so the email
leaves it out instead of showing a zero. All arithmetic is exact ``Decimal``.
"""
from __future__ import annotations

import logging
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from app.intelligence.home_figures import _change_pct
from app.intelligence.net_sales import home_amount, read_sales_documents
from app.intelligence.sales_report import prior_period

log = logging.getLogger(__name__)
ZERO = Decimal("0")
MONTHS = 6
TOP_OVERDUE = 5


def _full_months(today: date) -> list[tuple[date, date]]:
    """The last complete calendar months, oldest first."""
    months, end = [], today.replace(day=1) - timedelta(days=1)
    for _ in range(MONTHS):
        start = end.replace(day=1)
        months.append((start, end))
        end = start - timedelta(days=1)
    return months[::-1]


def _month_last_year(start: date) -> tuple[date, date]:
    """The whole month a year earlier, so a leap year keeps its February 29."""
    first = start.replace(year=start.year - 1)
    return first, first.replace(day=monthrange(first.year, first.month)[1])


def _compare(now_docs, before_docs, start: date, end: date, prior: tuple[date, date]) -> dict:
    first, last = prior
    now = sum((d.amount for d in now_docs if start <= d.day <= end), ZERO)
    before = sum((d.amount for d in before_docs if first <= d.day <= last), ZERO)
    return {"start": start, "end": end, "sales": now, "last_year": before,
            "change_pct": _change_pct(now, before)}


async def _sales(adapter, today: date) -> dict | None:
    """Full days only: at 6 AM today has hardly any sales, but last year's day is complete."""
    months = _full_months(today)
    yesterday = today - timedelta(days=1)
    start = months[0][0]
    try:
        now = await read_sales_documents(adapter, start, yesterday)
        last = max(prior_period(start, yesterday)[1], _month_last_year(months[-1][0])[1])
        before = await read_sales_documents(adapter, _month_last_year(start)[0], last)
    except Exception as exc:
        log.warning("Briefing sales comparison unavailable: %s", type(exc).__name__)
        return None
    month_ago = yesterday - timedelta(days=29)
    return {"last_30": _compare(now, before, month_ago, yesterday, prior_period(month_ago, yesterday)),
            "months": [_compare(now, before, *month, _month_last_year(month[0])) for month in months]}


async def _overdue(adapter, today: date) -> dict | None:
    try:
        customers: dict[str, dict] = {}
        for inv in await adapter.get_open_invoice_summaries():
            if inv.due_date is None or inv.due_date >= today or not inv.balance or inv.status == "void":
                continue
            # Without a customer, an invoice stands alone; it is never joined to a stranger's.
            key = f"id:{inv.customer_id}" if inv.customer_id else f"invoice:{inv.qb_id}"
            row = customers.setdefault(key, {
                "name": inv.customer_name or "", "amount": ZERO, "count": 0, "days": 0})
            row["amount"] += home_amount(inv, inv.balance)
            row["count"] += 1
            row["days"] = max(row["days"], (today - inv.due_date).days)
    except Exception as exc:
        log.warning("Briefing overdue list unavailable: %s", type(exc).__name__)
        return None
    top = sorted(customers.values(), key=lambda r: (-r["amount"], r["name"]))[:TOP_OVERDUE]
    return {"amount": sum((r["amount"] for r in customers.values()), ZERO),
            "invoices": sum(r["count"] for r in customers.values()),
            "customers": len(customers), "top": top}


async def read_briefing_figures(adapter, today: date) -> dict:
    return {"today": today, "sales": await _sales(adapter, today), "overdue": await _overdue(adapter, today)}


def sales_sentence(figures: dict | None) -> str | None:
    """The same 30-day figure the email shows, for Lola, so the two cannot disagree."""
    sales = (figures or {}).get("sales")
    if not sales:
        return None
    row = sales["last_30"]
    text = (f"Sales in the 30 full days to {row['end'].isoformat()}, before tax and after returns: "
            f"${row['sales']:,.2f}.")
    if row["change_pct"] is None:
        return f"{text} The same dates last year cannot be compared; state no change."
    return f"{text} Same dates last year: ${row['last_year']:,.2f} ({Decimal(row['change_pct']):+}%)."
