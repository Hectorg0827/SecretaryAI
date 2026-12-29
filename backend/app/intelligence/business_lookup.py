"""Exact answers from QuickBooks sale and order lines: past sales, customers who
stopped ordering, sales at almost no margin, and open supplier orders.

Pure calculations over rows the caller already read. Nothing is estimated, and
every list says how many rows it left out.
"""
from __future__ import annotations

import difflib
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from app.intelligence.net_sales import OTHER_ITEM_ID
from app.intelligence.sales_ops.common import ZERO, as_date, clean, dec, money, pct, qty_str
from app.intelligence.sales_ops.facts import SalesLine

NO_REP = "No sales rep recorded"
UNKNOWN = "Not recorded"

GROUPS: dict[str, Callable[[SalesLine], tuple[str, str]]] = {
    "customer": lambda l: (l.account_id, l.account_name),
    "product": lambda l: (l.item_id, l.item_name),
    "brand": lambda l: (l.brand.casefold(), l.brand or UNKNOWN),
    "state": lambda l: (l.state, l.state or UNKNOWN),
    "rep": lambda l: (l.rep_key, l.rep_label if l.rep_key else NO_REP),
    "month": lambda l: (f"{l.day:%Y-%m}", f"{l.day:%Y-%m}"),
}


def _words(text: str) -> list[str]:
    kept = "".join(ch if ch.isalnum() else " " for ch in str(text).casefold().replace("'", ""))
    return kept.split()


def match_names(names: Iterable[str], wanted: str) -> list[str]:
    """Names that are exactly ``wanted``, or else contain every word of it."""
    words, options = _words(wanted), sorted(set(names))
    if not words:
        return []
    exact = [n for n in options if _words(n) == words]
    return exact or [n for n in options if set(words) <= set(_words(n))]


def close_names(names: Iterable[str], wanted: str) -> list[str]:
    by_key = {" ".join(_words(n)): n for n in names}
    return [by_key[k] for k in difflib.get_close_matches(" ".join(_words(wanted)), list(by_key), 3, 0.6)]


def _totals(lines: Sequence[SalesLine]) -> dict[str, Any]:
    sold = [l for l in lines if l.is_order]
    back = [l for l in lines if not l.is_order]
    return {
        "net_sales": sum((l.revenue for l in lines), ZERO),
        "invoiced": sum((l.revenue for l in sold), ZERO),
        "credits": -sum((l.revenue for l in back), ZERO),
        "orders": len({l.invoice_id for l in sold}),
        "cases_sold": sum((l.qty for l in sold if l.qty is not None), ZERO),
        "cases_returned": -sum((l.qty for l in back if l.qty is not None), ZERO),
        "last_order": max((l.day for l in sold), default=None),
    }


def _shown(totals: Mapping[str, Any]) -> dict[str, Any]:
    return {k: money(v) if k in ("net_sales", "invoiced", "credits")
            else qty_str(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else v
            for k, v in totals.items() if v is not None}


def sales_summary(lines: Sequence[SalesLine], *, group_by: str = "", sort: str = "net_sales", limit: int = 25,
                  codes: Mapping[str, str] | None = None, names_only: bool = False,
                  earlier: Sequence[SalesLine] | None = None) -> dict[str, Any]:
    """Totals for ``lines``, optionally split by one GROUPS key and set beside ``earlier``."""
    totals = _totals(lines)
    out: dict[str, Any] = {"total": _shown(totals)}
    if earlier is not None:
        before = _totals(earlier)
        out["earlier_total"] = _shown(before)
        out["change_pct"] = pct(totals["net_sales"] - before["net_sales"], before["net_sales"])
    if group_by not in GROUPS:
        return out
    key = GROUPS[group_by]
    labels: dict[str, str] = {}

    def split(rows: Iterable[SalesLine]) -> dict[str, list[SalesLine]]:
        parts: dict[str, list[SalesLine]] = defaultdict(list)
        for line in rows:
            group, label = key(line)
            labels.setdefault(group, label)
            parts[group].append(line)
        return parts

    now, then = split(lines), split(earlier or [])
    groups = {g: _totals(now.get(g, [])) for g in {**now, **then}}
    if group_by == "month":
        order = sorted(groups)
    else:
        field = "cases_sold" if sort == "cases" else "net_sales"
        order = sorted(groups, key=lambda g: (-groups[g][field], labels[g]))
    out["groups_total"], out["groups_not_shown"] = len(order), max(len(order) - limit, 0)
    if names_only:
        out["groups"] = [[(codes or {}).get(g) or g, labels[g]] if group_by == "product" else labels[g]
                         for g in order[:limit]]
        return out
    out["groups"] = []
    for group in order[:limit]:
        row = {"name": labels[group], **_shown(groups[group])}
        if group_by == "product" and (codes or {}).get(group):
            row["code"] = codes[group]
        if earlier is not None:
            was = _totals(then.get(group, []))["net_sales"]
            row.update(earlier_net_sales=money(was), change_pct=pct(groups[group]["net_sales"] - was, was))
        out["groups"].append(row)
    return out


# ─── Customers who stopped, shrank or grew ───────────────────────────────────

STOPPED_MIN_DAYS = 45                 # never call a shorter silence "stopped"
STOPPED_GAPS = Decimal("2.2")         # silent for more than this many usual gaps
ONE_ORDER_DAYS = 90                   # a customer with a single order has no usual gap
LOST_DAYS = 365
CHANGE = Decimal("0.25")
COMPARE_DAYS = 180
MIN_EARLIER_SALES = Decimal("1000")


def _paused_last_year(days: Sequence[date], last: date, today: date) -> bool:
    """Whether the same weeks a year ago were silent too, with orders on both sides."""
    start, end = last - timedelta(days=365 - 21), today - timedelta(days=365)
    return (start < end and not any(start <= d <= end for d in days)
            and any(d < start for d in days) and any(end < d < last for d in days))


def customer_changes(lines: Sequence[SalesLine], today: date, *, limit: int = 15) -> dict[str, Any]:
    """``lines`` should reach back two years; a shorter history is reported as such."""
    ordered: dict[str, set[date]] = defaultdict(set)
    names: dict[str, str] = {}
    money_by: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    now_start = today - timedelta(days=COMPARE_DAYS - 1)
    year = timedelta(days=365)
    windows = {
        "now": (now_start, today), "year_ago": (now_start - year, today - year),
        "last_90": (today - timedelta(days=89), today),
        "prior_90": (today - timedelta(days=179), today - timedelta(days=90)),
        "last_365": (today - timedelta(days=364), today),
    }
    for line in lines:
        names[line.account_id] = line.account_name
        if line.is_order:
            ordered[line.account_id].add(line.day)
        for window, (start, end) in windows.items():
            if start <= line.day <= end:
                money_by[line.account_id][window] += line.revenue
    history_start = min((d for days in ordered.values() for d in days), default=None)
    enough = history_start is not None and history_start <= windows["year_ago"][0] + timedelta(days=14)

    stopped, lost, seasonal, down, up, new_up = [], [], [], [], [], []
    for account, days_set in ordered.items():
        days = sorted(days_set)
        silent = (today - days[-1]).days
        gaps = [(b - a).days for a, b in zip(days, days[1:])]
        usual = int(median(gaps)) if gaps else None
        limit_days = max(Decimal(STOPPED_MIN_DAYS), STOPPED_GAPS * usual) if usual else Decimal(ONE_ORDER_DAYS)
        sales = money_by[account]
        row = {"customer": names[account], "last_order": days[-1].isoformat(), "days_since_order": silent,
               "usual_days_between_orders": usual, "orders_on_record": len(days)}
        if silent > min(limit_days, LOST_DAYS):
            if silent > LOST_DAYS:
                lost.append(row)
            elif _paused_last_year(days, days[-1], today):
                seasonal.append({**row, "why": "It also did not order in these same weeks last year, then came back."})
            else:
                stopped.append({**row, "net_sales_last_365_days": money(sales["last_365"])})
            continue
        current, before = sales["now"], sales["year_ago"]
        change = {"customer": names[account], "net_sales": money(current), "a_year_earlier": money(before),
                  "change_pct": pct(current - before, before)}
        if enough and before >= MIN_EARLIER_SALES:
            if current <= before * (1 - CHANGE):
                down.append((before - current, change))
            elif current >= before * (1 + CHANGE):
                up.append(((current - before) / before, change))
        elif days[0] > today - year and sales["prior_90"] >= MIN_EARLIER_SALES \
                and sales["last_90"] >= sales["prior_90"] * (1 + CHANGE):
            new_up.append({"customer": names[account], "first_order": days[0].isoformat(),
                           "net_sales_last_90_days": money(sales["last_90"]),
                           "net_sales_90_days_before": money(sales["prior_90"]),
                           "change_pct": pct(sales["last_90"] - sales["prior_90"], sales["prior_90"])})

    def ranked(rows: list[tuple[Decimal, dict]]) -> list[dict]:
        return [row for _, row in sorted(rows, key=lambda r: (-r[0], r[1]["customer"]))]

    def section(rows: list[dict]) -> dict[str, Any]:
        return {"count": len(rows), "customers": rows[:limit]}

    by_silence = lambda r: (-r["days_since_order"], r["customer"])  # noqa: E731
    return {
        "as_of": today.isoformat(), "customers_checked": len(ordered),
        "sales_records_start": history_start.isoformat() if history_start else None,
        "stopped_ordering": section(sorted(stopped, key=by_silence)),
        "no_order_in_over_a_year": section(sorted(lost, key=by_silence)),
        "seasonal_pause_not_stopped": section(sorted(seasonal, key=by_silence)),
        "buying_less": section(ranked(down)) if enough else "Not enough history to compare with a year earlier.",
        "buying_more": section(ranked(up)) if enough else "Not enough history to compare with a year earlier.",
        "new_customers_growing": section(new_up),
        "compared": f"{windows['now'][0]} to {today} with {windows['year_ago'][0]} to {windows['year_ago'][1]}",
        "rules": (f"Stopped = silent for more than {STOPPED_GAPS} times the customer's own usual gap between orders, "
                  f"and at least {STOPPED_MIN_DAYS} days. Less/more = changed by 25% or more."),
    }


# ─── Sales at almost no margin ───────────────────────────────────────────────

def low_margin_sales(lines: Sequence[SalesLine], *, margin_pct: Decimal, numbers: Mapping[str, str],
                     limit: int = 15) -> dict[str, Any]:
    """Customer and product pairs sold at ``margin_pct`` or less over purchase cost."""
    pairs: dict[tuple[str, str], list[SalesLine]] = defaultdict(list)
    prices: dict[str, list[Decimal]] = defaultdict(list)
    below, no_cost = [], 0
    discounted = {l.invoice_id for l in lines if l.is_order and l.item_id == OTHER_ITEM_ID and l.revenue < 0}
    for line in lines:
        if not line.is_order or line.item_id == OTHER_ITEM_ID or not line.qty or line.qty <= 0:
            continue
        prices[line.item_id].append(line.revenue / line.qty)
        if line.cost is None:
            no_cost += 1
            continue
        pairs[(line.account_id, line.item_id)].append(line)
        if line.revenue < line.cost:
            below.append(line)
    found = []
    for (_account, item), rows in pairs.items():
        revenue, cost = sum((r.revenue for r in rows), ZERO), sum((r.cost for r in rows), ZERO)
        cases = sum((r.qty for r in rows), ZERO)
        if revenue <= 0 or (revenue - cost) * 100 > margin_pct * revenue:
            continue
        found.append((revenue, {
            "customer": rows[0].account_name, "product": rows[0].item_name, "sales_lines": len(rows),
            "cases": qty_str(cases), "net_sales": money(revenue), "margin": money(revenue - cost),
            "margin_pct": pct(revenue - cost, revenue), "average_price": money(revenue / cases),
            "purchase_cost": money(cost / cases),
            "middle_price_all_customers": money(Decimal(median(prices[item])))}))
    found.sort(key=lambda r: (-r[0], r[1]["customer"], r[1]["product"]))
    below.sort(key=lambda l: (l.revenue - l.cost, l.invoice_id))
    return {
        "low_margin": [row for _, row in found[:limit]], "low_margin_total": len(found),
        "below_cost_lines": [{
            "invoice": numbers.get(l.invoice_id) or l.invoice_id, "date": l.day.isoformat(),
            "customer": l.account_name, "product": l.item_name, "cases": qty_str(l.qty),
            "price": money(l.revenue / l.qty), "purchase_cost": money(l.cost / l.qty),
            "loss": money(l.cost - l.revenue)} for l in below[:limit]],
        "below_cost_total": len(below), "lines_without_a_cost": no_cost,
        "invoices_with_a_discount_not_counted": len(discounted),
        "basis": ("Cost is today's QuickBooks purchase cost, before freight, duty and excise tax. Prices are the "
                  "product lines: a discount on the whole invoice is not spread over them, so if any invoice has "
                  "one, say real margins there are lower and this list may be incomplete."),
    }


# ─── Open supplier orders ────────────────────────────────────────────────────

def _items(rows: Any) -> dict[str, dict[str, Any]]:
    """Item id -> name, quantity and average price (None when any line has no price)."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        item, qty = clean(row.get("item_id"), 64), dec(row.get("quantity"))
        if not item or qty is None or qty <= 0:
            continue
        entry = out.setdefault(item, {"name": clean(row.get("name"), 120) or item, "qty": ZERO, "value": ZERO})
        price = dec(row.get("unit_price"))
        entry["qty"] += qty
        entry["value"] = None if price is None or entry["value"] is None else entry["value"] + qty * price
    for entry in out.values():
        entry["price"] = None if entry["value"] is None else entry["value"] / entry["qty"]
    return out


def open_supplier_orders(orders: Iterable[Mapping[str, Any]], bills: Optional[Iterable[Mapping[str, Any]]],
                         today: date) -> dict[str, Any]:
    """Late, probably arrived and expected orders. ``bills=None`` when bills could not be read.

    An order counts as probably arrived when a later bill from the same supplier
    has every product on it in at least the ordered quantity. One bill can only
    explain one order. A linked bill alone may be for a part delivery, so the
    order stays open, with a note.
    """
    free = None if bills is None else [dict(b) for b in bills]
    late, arrived, coming, no_date, price_changes = [], [], [], [], []
    for order in sorted(orders, key=lambda o: (str(o.get("order_date") or ""), str(o.get("source_po_id")))):
        wanted, due, placed = _items(order.get("lines")), as_date(order.get("expected_date")), as_date(order.get("order_date"))
        row = {"order": order.get("number") or order.get("source_po_id"), "supplier": order.get("vendor_name"),
               "total": money(dec(order.get("total"))), "order_date": order.get("order_date"),
               "expected": order.get("expected_date"),
               "days_since_ordered": (today - placed).days if placed else None,
               "memo": clean(order.get("memo"), 200) or None,
               "products": [f"{qty_str(i['qty'])} x {i['name']}" for i in wanted.values()][:10]}
        match = None
        if wanted and free:
            for bill in free:
                have = _items(bill.get("lines"))
                billed_on = as_date(bill.get("date"))
                if (bill.get("vendor_id") == order.get("vendor_id") and billed_on and (not placed or billed_on >= placed)
                        and all(i in have and have[i]["qty"] >= w["qty"] for i, w in wanted.items())):
                    match = bill
                    break
        if match is not None:
            free.remove(match)
            have = _items(match.get("lines"))
            for item, want in wanted.items():
                asked, charged = want["price"], have[item]["price"]  # averages when a product has several lines
                if asked is not None and charged is not None and charged > asked:
                    price_changes.append({
                        "order": row["order"], "bill": match.get("number"), "supplier": row["supplier"],
                        "product": want["name"], "order_price": money(asked), "billed_price": money(charged),
                        "cases": qty_str(have[item]["qty"]),
                        "billed_too_much": money((charged - asked) * have[item]["qty"])})
        if match is None and order.get("billed"):
            row["note"] = "A bill is linked, but nothing shows the full quantity was billed; part may have arrived."
        if match is not None:
            arrived.append({**row, "bill": match.get("number"), "bill_date": match.get("date")})
        elif due is None:
            no_date.append(row)
        elif due < today:
            late.append({**row, "days_late": (today - due).days})
        else:
            coming.append({**row, "days_until_expected": (due - today).days})
    return {
        "as_of": today.isoformat(), "late": late, "open_but_probably_arrived": arrived,
        "expected_later": coming, "open_without_expected_date": no_date,
        "billed_above_order_price": price_changes,
        "bills_checked": free is not None,
        "basis": ("Open QuickBooks purchase orders. 'Probably arrived' means a later bill from that supplier covers "
                  "the same products and quantities; ask the user to confirm and close the order. Prices are compared "
                  "only for those fully billed orders, so say part deliveries were not checked for overcharges. "
                  "QuickBooks Online has no expected-date box on purchase orders. For orders without a date, give the "
                  "days since ordered and what the memo says; if a memo names a past date or says late, report the "
                  "order as late according to its memo."),
    }
