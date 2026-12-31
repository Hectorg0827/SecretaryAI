"""Rep scorecards beyond dollars, and sales reports by brand/rep/territory/state.

``lines`` must include history before the period (the lookback window) so new
accounts and reactivations can be recognised. "New account" means: no order in
the lookback window before the period, and the account's first order in the
window falls inside the period. It is a lookback fact, not proof the account
never bought before the data starts; ``basis`` says so.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable

from .common import ZERO, money, pct, qty_str
from .facts import SalesLine

GROUP_FIELDS = {
    "brand": "brand", "rep": "rep_key", "territory": "territory", "state": "state",
    "account": "account_id", "item": "item_id",
}


def _in(line: SalesLine, start: date, end: date) -> bool:
    return start <= line.day <= end


def _margin_block(revenue: Decimal, cost_revenue: Decimal, margin: Decimal) -> dict:
    """Margin is only reported over lines with a known cost, with coverage shown."""
    coverage = pct(cost_revenue, revenue)
    return {
        "gross_margin": money(margin) if cost_revenue > 0 else None,
        "gross_margin_pct": pct(margin, cost_revenue) if cost_revenue > 0 else None,
        "margin_cost_coverage_pct": coverage,
        "margin_complete": revenue > 0 and cost_revenue == revenue,
    }


def account_status_changes(
    lines: Iterable[SalesLine], start: date, end: date, *, reactivation_gap_days: int = 90,
) -> dict[str, str]:
    """account_id -> "new" | "reactivated" | "returning" for accounts buying in period."""
    by_account: dict[str, list[date]] = defaultdict(list)
    for line in lines:
        if not line.is_order:
            continue  # a credit is not a purchase
        by_account[line.account_id].append(line.day)
    result: dict[str, str] = {}
    for account, days in by_account.items():
        in_period = [d for d in days if start <= d <= end]
        if not in_period:
            continue
        before = [d for d in days if d < start]
        if not before:
            result[account] = "new"
        elif (min(in_period) - max(before)).days > reactivation_gap_days:
            result[account] = "reactivated"
        else:
            result[account] = "returning"
    return result


def rep_scorecards(
    lines: list[SalesLine], start: date, end: date, *, reactivation_gap_days: int = 90,
    lookback_start: date | None = None,
) -> dict:
    status = account_status_changes(lines, start, end, reactivation_gap_days=reactivation_gap_days)
    period = [line for line in lines if _in(line, start, end)]
    reps: dict[str, dict] = {}
    for line in period:
        rep = reps.setdefault(line.rep_key, {
            "rep_key": line.rep_key, "rep_label": line.rep_label,
            "revenue": ZERO, "cost_revenue": ZERO, "margin": ZERO, "cases": ZERO,
            "accounts": set(), "territories": defaultdict(lambda: ZERO),
            "states": defaultdict(lambda: ZERO),
        })
        rep["revenue"] += line.revenue
        if line.qty is not None:
            rep["cases"] += line.qty
        if line.cost is not None:
            rep["cost_revenue"] += line.revenue
            rep["margin"] += line.revenue - line.cost
        if line.is_order:
            rep["accounts"].add(line.account_id)
        rep["territories"][line.territory or "unknown"] += line.revenue
        rep["states"][line.state or "unknown"] += line.revenue

    cards = []
    for rep in reps.values():
        accounts = rep["accounts"]
        n = len(accounts)
        cards.append({
            "rep_key": rep["rep_key"],
            "rep_label": rep["rep_label"],
            "revenue": money(rep["revenue"]),
            "cases": qty_str(rep["cases"]),
            "accounts_ordering": n,
            "revenue_per_account": money(rep["revenue"] / n) if n else None,
            "new_accounts": sum(1 for a in accounts if status.get(a) == "new"),
            "reactivations": sum(1 for a in accounts if status.get(a) == "reactivated"),
            **_margin_block(rep["revenue"], rep["cost_revenue"], rep["margin"]),
            "by_territory": [{"territory": k, "revenue": money(v)}
                             for k, v in sorted(rep["territories"].items())],
            "by_state": [{"state": k, "revenue": money(v)} for k, v in sorted(rep["states"].items())],
        })
    cards.sort(key=lambda c: (-Decimal(c["revenue"]), c["rep_key"]))
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "scorecards": cards,
        "basis": {
            "revenue": (
                "Invoices and sales receipts, minus credit memos, refunds and discounts, before sales tax."
            ),
            "new_accounts": (
                "First order in the lookback window falls in this period"
                + (f" (lookback starts {lookback_start.isoformat()})" if lookback_start else "")
                + "."
            ),
            "reactivations": f"Ordered in period after more than {reactivation_gap_days} days without an order.",
            "margin": "QuickBooks purchase cost (not landed cost); only lines with a known cost count.",
        },
    }


def sales_report(lines: list[SalesLine], start: date, end: date, group_by: str) -> dict:
    if group_by not in GROUP_FIELDS:
        raise ValueError("group_by must be one of: " + ", ".join(sorted(GROUP_FIELDS)))
    attr = GROUP_FIELDS[group_by]
    groups: dict[str, dict] = {}
    for line in lines:
        if not _in(line, start, end):
            continue
        key = getattr(line, attr) or ""
        label = {
            "rep": line.rep_label, "account": line.account_name, "item": line.item_name,
        }.get(group_by, key or "unknown")
        g = groups.setdefault(key, {
            "key": key, "label": label or "unknown", "revenue": ZERO, "qty": ZERO,
            "cost_revenue": ZERO, "margin": ZERO, "accounts": set(), "invoices": set(),
        })
        g["revenue"] += line.revenue
        if line.qty is not None:
            g["qty"] += line.qty
        if line.cost is not None:
            g["cost_revenue"] += line.revenue
            g["margin"] += line.revenue - line.cost
        if line.is_order:
            g["accounts"].add(line.account_id)
            g["invoices"].add(line.invoice_id)
    total = sum((g["revenue"] for g in groups.values()), ZERO)
    rows = [{
        "key": g["key"], "label": g["label"], "revenue": money(g["revenue"]),
        "qty": qty_str(g["qty"]), "accounts": len(g["accounts"]), "invoices": len(g["invoices"]),
        "share_pct": pct(g["revenue"], total),
        **_margin_block(g["revenue"], g["cost_revenue"], g["margin"]),
    } for g in groups.values()]
    rows.sort(key=lambda r: (-Decimal(r["revenue"]), r["key"]))
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "group_by": group_by, "rows": rows, "total_revenue": money(total),
    }


def default_lookback(start: date, days: int = 365) -> date:
    return start - timedelta(days=days)
