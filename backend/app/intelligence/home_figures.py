"""Arithmetic for the Home figures. Plain facts from sales documents, no guesses.

Sales follow ``net_sales``: after credits, refunds and discounts, before tax.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import median_low
from typing import Iterable

from app.intelligence.net_sales import OTHER_ITEM_ID, DetailedSale
from app.intelligence.sales_ops.facts import SalesLine

ZERO = Decimal("0")
CENT = Decimal("0.01")
MOVERS = 4
# A pace needs a week behind it, and a reorder habit needs several orders.
MIN_PACE_DAYS = 7
MIN_ORDER_DAYS = 4
LATE_FACTOR = Decimal("1.5")
MIN_DAYS_LATE = 3
LATE_SHOWN = 10


def _money(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def _change_pct(now: Decimal, before: Decimal) -> str | None:
    if before <= 0:
        return None
    return str(((now - before) / before * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _movers(now: dict[str, Decimal], before: dict[str, Decimal], names: dict[str, str]) -> list[dict]:
    changes = [(key, now.get(key, ZERO) - before.get(key, ZERO)) for key in set(now) | set(before)]
    changes = sorted((c for c in changes if c[1]), key=lambda c: (-abs(c[1]), c[0]))[:MOVERS]
    return [{"id": key, "name": names.get(key) or key, "change": _money(change)} for key, change in changes]


def _total(sale: DetailedSale) -> Decimal:
    return sum((line["amount"] for line in sale.line_items), ZERO)


def month_figures(current: Iterable[DetailedSale], earlier: Iterable[DetailedSale], *,
                  start: date, end: date, prior: tuple[date, date]) -> dict:
    now: dict[str, Decimal] = defaultdict(lambda: ZERO)
    before: dict[str, Decimal] = defaultdict(lambda: ZERO)
    names: dict[str, str] = {}
    for sales, totals, (first, last) in ((earlier, before, prior), (current, now, (start, end))):
        for sale in sales:
            if first <= sale.date <= last:
                totals[sale.customer_id] += _total(sale)
                names[sale.customer_id] = sale.customer_name or names.get(sale.customer_id, "")
    sales_now, sales_before = sum(now.values(), ZERO), sum(before.values(), ZERO)
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "sales": _money(sales_now), "last_year": _money(sales_before),
        "change_pct": _change_pct(sales_now, sales_before), "movers": _movers(now, before, names),
    }


# ── the company's sales goal ──────────────────────────────────────────────────

def month_goal(goals: Iterable[dict], today: date) -> dict | None:
    """The confirmed whole-company sales goal that ends soonest, if there is one.

    Goals for one brand or state are left to the goals screen: the figure
    beside this one is all sales.
    """
    found = []
    for goal in goals:
        if (goal.get("status") != "active" or goal.get("metric") != "net_sales"
                or goal.get("brands") or goal.get("states") or not goal.get("deadline")):
            continue
        end = date.fromisoformat(str(goal["deadline"])[:10])
        start = date.fromisoformat(str(goal.get("period_start") or date(end.year, 1, 1))[:10])
        # Same limit as goal progress: older sales are not read.
        if start <= today <= end and start >= date(today.year - 2, 1, 1):
            found.append({"id": str(goal["id"]), "title": str(goal.get("title") or ""), "start": start,
                          "end": end, "target": str(Decimal(str(goal["target_value"]))),
                          "currency": str(goal.get("currency") or "USD")})
    return min(found, key=lambda g: (g["end"], g["id"])) if found else None


def goal_pace(goal: dict, sales: Iterable[DetailedSale], *, today: date) -> dict:
    """Sales so far, and the total if the average day so far simply continues."""
    sold = before_today = ZERO
    for sale in sales:
        if goal["start"] <= sale.date <= today:
            amount = _total(sale)
            sold += amount
            before_today += amount if sale.date < today else ZERO
    target = Decimal(goal["target"])
    full_days = (today - goal["start"]).days
    all_days = (goal["end"] - goal["start"]).days + 1
    days_left = (goal["end"] - today).days + 1  # today can still bring sales
    pace = before_today / full_days * all_days if full_days >= MIN_PACE_DAYS else None
    return {
        "id": goal["id"], "title": goal["title"], "end": goal["end"].isoformat(), "currency": goal["currency"],
        "target": _money(target), "sold": _money(sold), "left": _money(max(target - sold, ZERO)),
        "days_left": days_left,
        "at_this_pace": _money(max(pace, sold)) if pace is not None else None,
        "needed_a_day": _money(max(target - sold, ZERO) / days_left),
        "average_a_day": _money(before_today / full_days) if full_days >= MIN_PACE_DAYS else None,
    }


# ── one rep's customers ───────────────────────────────────────────────────────

def _late(days: list[date], today: date) -> dict | None:
    """Late against the customer's own habit: the middle gap between order days."""
    ordered = sorted(set(days))
    if len(ordered) < MIN_ORDER_DAYS:
        return None
    usual = median_low([(b - a).days for a, b in zip(ordered, ordered[1:])])
    since = (today - ordered[-1]).days
    if since < usual * LATE_FACTOR or since - usual < MIN_DAYS_LATE:
        return None
    return {"last_order": ordered[-1].isoformat(), "days_since": since, "usual_days": usual,
            "order_days": len(ordered)}


def customer_figures(lines: Iterable[SalesLine], assigned: set[str], *,
                     start: date, end: date, prior: tuple[date, date]) -> dict:
    """``lines`` are net sales lines; only customers in ``assigned`` count."""
    now: dict[str, Decimal] = defaultdict(lambda: ZERO)
    before: dict[str, Decimal] = defaultdict(lambda: ZERO)
    year: dict[str, Decimal] = defaultdict(lambda: ZERO)
    names: dict[str, str] = {}
    orders: dict[str, list[date]] = defaultdict(list)
    # A residual alongside products is normal. A document with only a residual lacks quantities.
    residuals, products = set(), set()
    cases: Decimal | None = ZERO
    for line in lines:
        account = line.account_id
        if account not in assigned or line.day > end:
            continue
        names[account] = line.account_name or names.get(account, "")
        if line.day > end - timedelta(days=365):
            year[account] += line.revenue
        if start <= line.day:
            now[account] += line.revenue
            # One product line without a quantity makes the total unknown, not smaller.
            if line.item_id != OTHER_ITEM_ID:
                products.add(line.invoice_id)
                cases = None if cases is None or line.qty is None else cases + line.qty
            else:
                residuals.add(line.invoice_id)
        elif prior[0] <= line.day <= prior[1]:
            before[account] += line.revenue
        # A habit is about products bought, not about freight or money given back.
        if line.is_order and line.item_id != OTHER_ITEM_ID:
            orders[account].append(line.day)
    if residuals - products:
        cases = None
    late = [{"id": a, "name": names[a] or a, **found} for a, days in orders.items() if (found := _late(days, end))]
    # The customers who buy the most come first.
    late.sort(key=lambda row: (-year[row["id"]], row["id"]))
    sales_now, sales_before = sum(now.values(), ZERO), sum(before.values(), ZERO)
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "sales": _money(sales_now), "last_year": _money(sales_before),
        "change_pct": _change_pct(sales_now, sales_before), "movers": _movers(now, before, names),
        "cases": None if cases is None else str(cases.quantize(CENT, rounding=ROUND_HALF_UP)),
        "customers": len(assigned),
        "customers_ordered": sum(1 for days in orders.values() if max(days) >= start),
        "late_count": len(late), "late": late[:LATE_SHOWN],
    }
