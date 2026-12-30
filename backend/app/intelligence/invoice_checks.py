"""Invoices that deserve a second look: no sales rep, entered twice, paid a little
short, priced under the list for no visible reason, or an odd quantity.

Pure rules over invoices and sale lines the caller already read. Each finding is
a question for a person, not proof of a mistake, and every list says its total.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Any, Mapping, Sequence

from app.intelligence.net_sales import EXCLUDED, OTHER_ITEM_ID
from app.intelligence.sales_ops.common import ZERO, dec, money, pct, qty_str
from app.intelligence.sales_ops.facts import SalesLine

CHECKS = ("no_sales_rep", "possible_duplicates", "paid_short", "below_list_price", "unusual_quantity")
DUPLICATE_DAYS = 3
SHORT_PAID_MAX = Decimal("0.15")      # more left over than this is a part payment, not a short one
PRICE_CHECK_DAYS = 180                # older sales had other list prices, which QuickBooks does not keep
PRICE_DAYS = 90                       # prices other customers paid this close in time count as normal
SAME_PRICE_CUSTOMERS = 3
SAME_DISCOUNT_CUSTOMERS = 5
MIN_DISCOUNT = Decimal("0.005")
CENT = Decimal("0.011")
QUANTITY_TIMES, QUANTITY_MIN, QUANTITY_HISTORY = 6, Decimal("20"), 3


def _live(invoices: Sequence[Any], start: date, end: date) -> list[Any]:
    return [i for i in invoices if start <= i.date <= end and str(i.status or "").casefold() not in EXCLUDED]


def _row(invoice: Any) -> dict[str, Any]:
    return {"invoice": invoice.number or invoice.qb_id, "date": invoice.date.isoformat(),
            "customer": invoice.customer_name, "total": money(invoice.total)}


def _section(rows: list[dict], limit: int, **more: Any) -> dict[str, Any]:
    return {"count": len(rows), "not_shown": max(len(rows) - limit, 0), "items": rows[:limit], **more}


def no_sales_rep(invoices: Sequence[Any], limit: int) -> dict[str, Any]:
    if invoices and not any(i.sales_rep for i in invoices):
        return {"not_checked": "No invoice in this period carries a sales rep name Lion BI could read."}
    rows = [i for i in invoices if not i.sales_rep]
    return _section([_row(i) for i in sorted(rows, key=lambda i: (i.date, i.qb_id), reverse=True)], limit,
                    total=money(sum((i.total for i in rows), ZERO)))


def possible_duplicates(invoices: Sequence[Any], limit: int) -> dict[str, Any]:
    alike: dict[tuple, list[Any]] = defaultdict(list)
    for invoice in invoices:
        lines = tuple(sorted((str(l.get("item_id") or l.get("name")),
                              *(-1 if (v := dec(l.get(k))) is None else v for k in ("quantity", "amount")))
                             for l in invoice.line_items or []))
        if lines and invoice.total > 0:
            alike[(invoice.customer_id, invoice.total, lines)].append(invoice)
    rows = []
    for group in alike.values():
        group.sort(key=lambda i: (i.date, i.qb_id))
        for first, second in zip(group, group[1:]):
            if (second.date - first.date).days <= DUPLICATE_DAYS:
                rows.append({"customer": first.customer_name, "total_each": money(first.total),
                             "invoices": [{"invoice": i.number or i.qb_id, "date": i.date.isoformat(),
                                           "still_owed": money(i.balance)} for i in (first, second)]})
    return _section(rows, limit, rule=f"Same customer, products, quantities and total within {DUPLICATE_DAYS} days.")


def paid_short(invoices: Sequence[Any], limit: int) -> dict[str, Any]:
    by_customer: dict[str, list[Any]] = defaultdict(list)
    for invoice in invoices:
        if invoice.total > 0 and ZERO < invoice.balance <= invoice.total * SHORT_PAID_MAX:
            by_customer[invoice.customer_id].append(invoice)
    rows = []
    for group in by_customer.values():
        left = sum((i.balance for i in group), ZERO)
        rows.append((left, {
            "customer": group[0].customer_name, "invoices_short": len(group), "left_unpaid": money(left),
            "average_short_pct": pct(left, sum((i.total for i in group), ZERO)),
            "invoices": [{"invoice": i.number or i.qb_id, "date": i.date.isoformat(), "total": money(i.total),
                          "left_unpaid": money(i.balance)} for i in sorted(group, key=lambda i: i.date)][:12]}))
    rows.sort(key=lambda r: (-r[1]["invoices_short"], -r[0], r[1]["customer"]))
    return _section([r for _, r in rows], limit,
                    rule="Paid or credited, but up to 15% of the invoice is still open. Larger balances are part payments.")


def _sold(lines: Sequence[SalesLine]) -> list[SalesLine]:
    return [l for l in lines if l.is_order and l.item_id != OTHER_ITEM_ID and l.qty and l.qty > 0]


def below_list_price(lines: Sequence[SalesLine], start: date, end: date, *, prices: Mapping[str, Decimal],
                     numbers: Mapping[str, str], limit: int) -> dict[str, Any]:
    """Prices under today's list that other customers were not getting around the same time.

    A price is normal when enough other customers paid it for that product near that
    day (an older price, a promotion), or got the same percentage off anything (case
    and distributor prices), on orders not much larger than this one.
    """
    if not prices:
        return {"not_checked": "QuickBooks has no sales prices on its products to compare with."}
    near: list[tuple[SalesLine, Decimal, Decimal]] = []
    paid: dict[str, list[tuple[date, str, Decimal, Decimal]]] = defaultdict(list)
    discounts: dict[Decimal, list[tuple[date, str, Decimal]]] = defaultdict(list)
    offs: dict[str, list[Decimal]] = defaultdict(list)
    no_list = 0
    for line in _sold(lines):
        listed = prices.get(line.item_id)
        if not listed:
            no_list += start <= line.day <= end
            continue
        if not start - timedelta(days=PRICE_DAYS) <= line.day <= end:
            continue
        price = line.revenue / line.qty
        off = 1 - price / listed
        paid[line.item_id].append((line.day, line.account_id, price, line.qty))
        offs[line.account_id].append(off.quantize(Decimal("0.001")))
        if off > MIN_DISCOUNT:
            near.append((line, price, off))
            discounts[off.quantize(Decimal("0.001"))].append((line.day, line.account_id, line.qty))

    def shared(line: SalesLine, sales: list[tuple[str, Decimal]], customers: int) -> bool:
        """Enough other customers got this, on orders not much larger than this one."""
        return len({who for who, qty in sales if qty <= line.qty * 2}) >= customers

    def normal(line: SalesLine, price: Decimal, off: Decimal) -> bool:
        same_price = [(who, qty) for day, who, other, qty in paid[line.item_id]
                      if who != line.account_id and abs(other - price) <= CENT
                      and abs((day - line.day).days) <= PRICE_DAYS]
        key = off.quantize(Decimal("0.001"))
        same_discount = [(who, qty) for step in (-1, 0, 1)
                         for day, who, qty in discounts.get(key + step * Decimal("0.001"), ())
                         if who != line.account_id and abs((day - line.day).days) <= PRICE_DAYS]
        if shared(line, same_price, SAME_PRICE_CUSTOMERS) or shared(line, same_discount, SAME_DISCOUNT_CUSTOMERS):
            return True
        # A price level, such as distributor prices: most of what this customer buys gets this
        # percentage, and so do enough others. Then the size of one order does not matter.
        own = [o for o in offs[line.account_id] if abs(o - key) <= Decimal("0.001")]
        return (len(own) * 2 > len(offs[line.account_id]) and len(own) >= SAME_PRICE_CUSTOMERS
                and len({who for who, _ in same_discount}) >= SAME_DISCOUNT_CUSTOMERS)

    groups: dict[str, list[tuple[SalesLine, Decimal, Decimal]]] = defaultdict(list)
    for line, price, off in near:
        if start <= line.day and not normal(line, price, off):
            groups[line.account_id].append((line, price, off))
    rows = []
    for group in groups.values():
        lost = sum(((prices[l.item_id] - p) * l.qty for l, p, _ in group), ZERO)
        reps = sorted({l.rep_label for l, _, _ in group if l.rep_key})
        rows.append((lost, {
            "customer": group[0][0].account_name, "sales_reps": reps, "lines": len(group),
            "below_list_by": money(lost),
            "examples": [{"invoice": numbers.get(l.invoice_id) or l.invoice_id, "date": l.day.isoformat(),
                          "product": l.item_name, "cases": qty_str(l.qty), "price": money(p),
                          "list_price": money(prices[l.item_id]), "off_pct": pct(o, Decimal(1))}
                         for l, p, o in sorted(group, key=lambda g: g[0].day, reverse=True)[:6]]}))
    rows.sort(key=lambda r: (-r[0], r[1]["customer"]))
    return _section([r for _, r in rows], limit, lines_without_a_list_price=no_list, rule=(
        "Compared with today's QuickBooks sales price. Discounts and prices many other customers also got at the "
        "time are left out. An agreed special price would still appear here: ask before calling it a mistake. The "
        "amount is against the full list price, so a normal case discount may explain part of it."))


def unusual_quantity(lines: Sequence[SalesLine], start: date, end: date, *, numbers: Mapping[str, str],
                     limit: int) -> dict[str, Any]:
    history: dict[tuple[str, str], list[Decimal]] = defaultdict(list)
    whole: dict[str, list[Decimal]] = defaultdict(list)
    rows = []
    for line in sorted(_sold(lines), key=lambda l: (l.day, l.invoice_id)):
        before, all_before = history[(line.account_id, line.item_id)], whole[line.account_id]
        if line.day >= start and line.day <= end and line.qty >= QUANTITY_MIN:
            basis = before if len(before) >= QUANTITY_HISTORY else all_before if len(all_before) >= 10 else None
            if basis and line.qty >= QUANTITY_TIMES * median(basis) and line.qty >= 3 * max(basis):
                rows.append({"invoice": numbers.get(line.invoice_id) or line.invoice_id, "date": line.day.isoformat(),
                             "customer": line.account_name, "product": line.item_name, "cases": qty_str(line.qty),
                             "usual_cases": qty_str(Decimal(median(basis))), "most_before": qty_str(max(basis)),
                             "amount": money(line.revenue)})
        before.append(line.qty)
        all_before.append(line.qty)
    rows.reverse()
    return _section(rows, limit, rule=f"At least {QUANTITY_TIMES} times what this customer usually buys, "
                                      "and three times its largest order before.")


def check_invoices(invoices: Sequence[Any], lines: Sequence[SalesLine], start: date, end: date, *, today: date,
                   checks: Sequence[str], prices: Mapping[str, Decimal], numbers: Mapping[str, str],
                   limit: int = 15) -> dict[str, Any]:
    """``lines`` should start well before ``start`` so there is history to compare with."""
    live = _live(invoices, start, end)
    priced_from = max(start, today - timedelta(days=PRICE_CHECK_DAYS))

    def price_check() -> dict[str, Any]:
        if priced_from > end:
            return {"not_checked": "QuickBooks keeps only today's prices, so sales over six months old cannot be compared."}
        return {"checked_from": priced_from.isoformat(),
                **below_list_price(lines, priced_from, end, prices=prices, numbers=numbers, limit=limit)}

    run = {
        "no_sales_rep": lambda: no_sales_rep(live, max(limit, 40)),
        "possible_duplicates": lambda: possible_duplicates(live, limit),
        "paid_short": lambda: paid_short(live, limit),
        "below_list_price": price_check,
        "unusual_quantity": lambda: unusual_quantity(lines, start, end, numbers=numbers, limit=limit),
    }
    return {"invoices_checked": len(live), **{name: run[name]() for name in CHECKS if name in checks}}
