"""Single authenticated YTD source read, scoped before every KPI and chart."""
from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from app.reporting.access import ReportAccessDenied, ReportGrant


def periods(today: date):
    start = date(today.year, 1, 1)
    quarter_month = ((today.month - 1) // 3) * 3 + 1
    qstart = date(today.year, quarter_month, 1)
    qend = date(today.year, quarter_month + 2, monthrange(today.year, quarter_month + 2)[1])
    return start, qstart, qend


def _money(value: int):
    return format(Decimal(value).scaleb(-2), ".2f")


def overview_values(data: dict, grant: ReportGrant, today: date) -> dict:
    if grant.dataset != "sales" or not grant.permits({"net_sales"}):
        raise ReportAccessDenied()
    quality = data.get("quality") or {}
    if any(quality.get(k) != 0 for k in ("lines_skipped", "invoices_duplicate", "invoices_outside_period")):
        raise ValueError("Source coverage unavailable")
    ystart, qstart, _ = periods(today)
    month_start = today.replace(day=1)
    prior_allowed = grant.permits({"prior_sales"})
    orders_allowed = grant.permits({"orders"})
    counters = [0, 0, 0]
    prior = 0
    months = [0] * today.month
    orders = set()
    for period, invoice, customer, _product, _rep, cents, _qty, day in data["facts"]:
        if period not in (0, 1) or type(cents) is not int or type(day) is not int or day < 0:
            raise ValueError("Invalid source facts")
        if not grant.permits_id(data["customers"][customer]["id"]):
            continue
        if period == 1:
            if prior_allowed:
                prior += cents
            continue
        at = ystart + timedelta(days=day)
        if not ystart <= at <= today:
            raise ValueError("Invalid sales date")
        counters[0] += cents
        if at >= qstart:
            counters[1] += cents
        if at >= month_start:
            counters[2] += cents
        months[at.month - 1] += cents
        if orders_allowed and invoice >= 0:
            orders.add(invoice)
    return {"ytd": _money(counters[0]), "qtd": _money(counters[1]), "mtd": _money(counters[2]),
            "prior_ytd": _money(prior) if prior_allowed else None,
            "orders_ytd": len(orders) if orders_allowed else None,
            "monthly": [{"month": f"{today.year}-{i+1:02}", "sales": _money(v)} for i, v in enumerate(months)]}


def confirmed_target(rows: list[dict], grant: ReportGrant, start: date, end: date, actual: str) -> dict:
    """Company-wide targets never accompany a customer-restricted grant."""
    unavailable = {"target": None, "remaining": None, "attainment_pct": None, "status": "not_available"}
    if grant.scope != "company" or not grant.permits({"goal_target"}):
        return unavailable
    matching = []
    for row in rows:
        if (row.get("company_id") == grant.company_id and row.get("period_start") == start.isoformat()
                and row.get("deadline") == end.isoformat() and row.get("metric") == "net_sales"
                and row.get("goal_type") == "sales_target" and row.get("currency") == grant.currency
                and row.get("status") in ("active", "achieved", "missed") and row.get("confirmed_at")
                and row.get("brands") == [] and row.get("states") == []):
            matching.append(row)
    if len(matching) != 1:
        return {**unavailable, "status": "missing_or_ambiguous"}
    try:
        target = Decimal(str(matching[0]["target_value"]))
        value = Decimal(actual)
        if not target.is_finite() or not value.is_finite() or target <= 0 or target.as_tuple().exponent < -2:
            return unavailable
        return {"target": format(target, ".2f"), "remaining": format(max(Decimal(0), target-value), ".2f"),
                "attainment_pct": format(value*100/target, ".1f"), "status": "confirmed"}
    except (InvalidOperation, ValueError, KeyError):
        return unavailable
