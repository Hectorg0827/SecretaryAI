"""13-week cash flow forecast.

opening cash  = QuickBooks bank account balances (read-only, one currency)
inflows       = open customer invoices, each expected on its due date shifted
                by that customer's typical days-late (median of observed
                payments); very old debt (> 90 days past due) is excluded as
                doubtful and listed, never silently counted.
outflows      = open bills on their due date (overdue bills land in week 1)
              + open purchase orders on their expected date, only when not yet
                billed (a billed PO is already in the bills -> no double count).

Rows without a date are listed as "unscheduled" and kept out of the weeks; the
forecast never invents a date. Exact Decimal throughout.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Any, Iterable, Mapping

from app.intelligence.finance._money import (
    ZERO, check_currency, clean_text, money, shown_lines, to_date, to_decimal,
)
from app.intelligence.sales_ops.common import split_evenly

WEEKS = 13
DOUBTFUL_AFTER_DAYS = 90
MIN_HISTORY = 2
MAX_DELAY_DAYS = 120


def customer_payment_delays(history: Iterable[Mapping[str, Any]]) -> tuple[dict[str, int], int | None]:
    """Median days paid after due date, per customer and company-wide."""
    per: dict[str, list[int]] = defaultdict(list)
    everyone: list[int] = []
    for row in history:
        due = to_date(row.get("invoice_due_date"), "due")
        paid = to_date(row.get("paid_date"), "paid")
        cid = str(row.get("customer_id") or "")
        if not cid or due is None or paid is None:
            continue
        days = max(-30, min((paid - due).days, MAX_DELAY_DAYS))
        per[cid].append(days)
        everyone.append(days)
    result = {cid: int(median(vals)) for cid, vals in per.items() if len(vals) >= MIN_HISTORY}
    company = int(median(everyone)) if len(everyone) >= MIN_HISTORY else None
    return result, company


# Money already past its expected day is assumed to arrive evenly over this
# many weeks: up to 30 days late, or later than that.
LATE_SPREAD_WEEKS = 4
VERY_LATE_SPREAD_WEEKS = 8


def _week_index(day: date, as_of: date) -> int | None:
    idx = (day - as_of).days // 7
    if idx < 0:
        return 0
    return idx if idx < WEEKS else None


def build_cash_forecast(
    *,
    as_of: date,
    currency: str,
    source_system: str,
    source_observed_at: str,
    bank_accounts: Iterable[Mapping[str, Any]],
    open_invoices: Iterable[Any],
    payment_history: Iterable[Mapping[str, Any]],
    open_bills: Iterable[Mapping[str, Any]],
    open_purchase_orders: Iterable[Mapping[str, Any]] | None,
    low_cash_threshold: Decimal | None,
    detail: bool = False,
) -> dict:
    """``detail`` adds the invoice, bill or order behind every amount in every week."""
    currency = check_currency(currency)
    exceptions: list[str] = []
    opening = ZERO
    banks_used: list[dict] = []
    banks_excluded: list[dict] = []
    for acct in bank_accounts:
        name = clean_text(acct.get("name")) or str(acct.get("id"))
        acct_currency = acct.get("currency")
        try:
            bal = to_decimal(acct.get("balance"), "bank balance", allow_negative=True)
        except ValueError:
            banks_excluded.append({"name": name, "reason": "balance unreadable"})
            continue
        if acct_currency and acct_currency != currency:
            banks_excluded.append({"name": name, "reason": f"currency {clean_text(acct_currency, 3)}"})
            continue
        opening += bal
        banks_used.append({"name": name, "balance": money(bal)})
    if banks_excluded:
        exceptions.append("bank_accounts_excluded")
    if not banks_used:
        exceptions.append("no_bank_balance_observed")

    delays, company_delay = customer_payment_delays(payment_history)
    inflow = [ZERO] * WEEKS
    outflow_ap = [ZERO] * WEEKS
    outflow_po = [ZERO] * WEEKS
    unscheduled: list[dict] = []
    doubtful: list[dict] = []
    beyond = {"ar": ZERO, "ap": ZERO, "po": ZERO}
    basis_counts = {"customer_history": 0, "company_history": 0, "due_date": 0}
    foreign_invoices: list[dict] = []
    late_total = ZERO
    entries: list[dict] = []

    def entry(kind: str, ref: Any, number: Any, party: Any, name: Any, due: date | None, expected: date | None,
              balance: Decimal, parts: list[tuple[int, Decimal]], **more: Any) -> None:
        """``parts``: (week, amount). None: after the 13 weeks."""
        if detail:
            entries.append({
                "type": kind, "id": str(ref), "number": clean_text(number, 40) or None, "party_id": str(party or ""),
                "name": clean_text(name), "due_date": due.isoformat() if due else None,
                "expected": expected.isoformat() if expected else None, "balance": money(balance),
                "weeks": [{"week": w, "amount": money(a)} for w, a in parts], **more})

    for inv in open_invoices:
        get = (lambda k: inv.get(k)) if isinstance(inv, dict) else (lambda k: getattr(inv, k, None))
        try:
            balance = to_decimal(get("balance"), "invoice balance")
            due = to_date(get("due_date"), "invoice due")
        except ValueError:
            exceptions.append("invoice_rows_skipped")
            continue
        if balance == 0 or str(get("status") or "").lower() in {"void", "paid"}:
            continue
        ref = {"type": "invoice", "id": str(get("qb_id") or get("id")),
               "name": clean_text(get("customer_name")), "amount": money(balance)}
        invoice_currency = get("currency")
        if invoice_currency and invoice_currency != currency:
            # No exchange rate is available: keep it out rather than mix currencies.
            foreign_invoices.append({**ref, "currency": clean_text(invoice_currency, 3)})
            continue
        if due is None:
            unscheduled.append({**ref, "reason": "no due date"})
            continue
        if (as_of - due).days > DOUBTFUL_AFTER_DAYS:
            doubtful.append({**ref, "days_overdue": (as_of - due).days})
            continue
        cid = str(get("customer_id") or "")
        if cid in delays:
            shift, basis = delays[cid], "customer_history"
        elif company_delay is not None:
            shift, basis = company_delay, "company_history"
        else:
            shift, basis = 0, "due_date"
        basis_counts[basis] += 1
        expected = due + timedelta(days=shift)
        invoice = ("invoice", ref["id"], get("number"), cid, get("customer_name"), due)
        if expected < as_of:
            # Already later than this customer usually pays. Nobody knows the
            # day, so it is spread out instead of all counted this week.
            weeks = LATE_SPREAD_WEEKS if (as_of - expected).days <= 30 else VERY_LATE_SPREAD_WEEKS
            parts = split_evenly(balance, weeks)
            for i, part in enumerate(parts):
                inflow[i] += part
            entry(*invoice, None, balance, [(i + 1, part) for i, part in enumerate(parts)], basis="late")
            late_total += balance
            continue
        idx = _week_index(expected, as_of)
        if idx is None:
            beyond["ar"] += balance
        else:
            inflow[idx] += balance
        entry(*invoice, expected, balance, [] if idx is None else [(idx + 1, balance)], basis=basis)

    for bill in open_bills:
        try:
            balance = to_decimal(bill.get("balance"), "bill balance")
            due = to_date(bill.get("due_date"), "bill due")
        except ValueError:
            exceptions.append("bill_rows_skipped")
            continue
        if balance == 0 or (bill.get("currency") and bill.get("currency") != currency):
            continue
        if due is None:
            unscheduled.append({"type": "bill", "id": str(bill.get("source_bill_id")),
                                "name": clean_text(bill.get("vendor_name")), "amount": money(balance),
                                "reason": "no due date"})
            continue
        idx = _week_index(due, as_of)
        if idx is None:
            beyond["ap"] += balance
        else:
            outflow_ap[idx] += balance
        entry("bill", bill.get("source_bill_id"), bill.get("doc_number"), bill.get("vendor_id"), bill.get("vendor_name"),
              due, due, balance, [] if idx is None else [(idx + 1, balance)])

    po_excluded_billed = 0
    if open_purchase_orders is None:
        exceptions.append("purchase_orders_not_read")
    for po in open_purchase_orders or []:
        if po.get("billed"):
            po_excluded_billed += 1
            continue
        try:
            amount = to_decimal(po.get("total"), "po total")
            expected = to_date(po.get("expected_date"), "po expected")
        except ValueError:
            exceptions.append("purchase_order_rows_skipped")
            continue
        if amount == 0 or (po.get("currency") and po.get("currency") != currency):
            continue
        if expected is None:
            unscheduled.append({"type": "purchase_order", "id": str(po.get("source_po_id")),
                                "name": clean_text(po.get("vendor_name")), "amount": money(amount),
                                "reason": "no expected date"})
            entry("purchase_order", po.get("source_po_id"), po.get("number"), po.get("vendor_id"), po.get("vendor_name"),
                  None, None, amount, [], lines=shown_lines(po.get("lines")))
            continue
        idx = _week_index(expected, as_of)
        if idx is None:
            beyond["po"] += amount
        else:
            outflow_po[idx] += amount
        entry("purchase_order", po.get("source_po_id"), po.get("number"), po.get("vendor_id"), po.get("vendor_name"),
              expected, expected, amount, [] if idx is None else [(idx + 1, amount)], lines=shown_lines(po.get("lines")))

    if foreign_invoices:
        exceptions.append("foreign_currency_invoices_excluded")
    threshold = low_cash_threshold
    weeks: list[dict] = []
    running = opening
    first_breach: dict | None = None
    lowest: tuple[Decimal, int] | None = None
    for i in range(WEEKS):
        start = as_of + timedelta(days=7 * i)
        opening_week = running
        running = running + inflow[i] - outflow_ap[i] - outflow_po[i]
        below = threshold is not None and running < threshold
        row = {
            "week": i + 1, "week_start": start.isoformat(),
            "week_end": (start + timedelta(days=6)).isoformat(),
            "opening": money(opening_week), "collections": money(inflow[i]),
            "bills": money(outflow_ap[i]), "purchase_orders": money(outflow_po[i]),
            "net": money(inflow[i] - outflow_ap[i] - outflow_po[i]),
            "closing": money(running), "below_threshold": below,
        }
        weeks.append(row)
        if below and first_breach is None:
            first_breach = row
        if lowest is None or running < lowest[0]:
            lowest = (running, i + 1)

    alert = None
    if first_breach is not None:
        alert = {
            "severity": "high" if Decimal(first_breach["closing"]) < 0 else "medium",
            "week": first_breach["week"], "week_start": first_breach["week_start"],
            "projected_closing": first_breach["closing"], "threshold": money(threshold),
            "message": (f"Projected cash falls to {currency} {first_breach['closing']} in week "
                        f"{first_breach['week']} (starting {first_breach['week_start']}), below your "
                        f"{currency} {money(threshold)} threshold."),
        }
    if not banks_used:
        alert = None  # Without an opening balance a breach claim would be invented.

    return {
        "as_of": as_of.isoformat(), "currency": currency, "source_system": source_system,
        "source_observed_at": source_observed_at, "accounting_reconciled": False,
        "forecast_status": "unavailable" if not banks_used else (
            "partial" if exceptions else "available"),
        "opening_cash": money(opening) if banks_used else None,
        "bank_accounts": banks_used, "bank_accounts_excluded": banks_excluded,
        "low_cash_threshold": money(threshold),
        "weeks": weeks if banks_used else [],
        **({"entries": entries if banks_used else []} if detail else {}),
        "lowest_week": {"week": lowest[1], "closing": money(lowest[0])} if lowest and banks_used else None,
        "alert": alert,
        "totals": {
            "collections": money(sum(inflow, ZERO)), "bills": money(sum(outflow_ap, ZERO)),
            "purchase_orders": money(sum(outflow_po, ZERO)),
        },
        "beyond_13_weeks": {k: money(v) for k, v in beyond.items()},
        "late_receivables_spread": money(late_total),
        "doubtful_receivables_excluded": doubtful,
        "doubtful_total": money(sum((Decimal(d["amount"]) for d in doubtful), ZERO)),
        "unscheduled": unscheduled,
        "foreign_currency_invoices_excluded": foreign_invoices,
        "purchase_orders_excluded_already_billed": po_excluded_billed,
        "collection_timing_basis": basis_counts,
        "exceptions": sorted(set(exceptions)),
        "assumptions": [
            "Opening cash is the current QuickBooks bank balance (uncleared items are not adjusted).",
            "Each invoice is expected on its due date shifted by that customer's median days late "
            "from recent payments; with too little history the company median, else the due date.",
            f"Invoices already past that day are spread evenly over the next {LATE_SPREAD_WEEKS} weeks "
            f"({VERY_LATE_SPREAD_WEEKS} weeks when over 30 days late), because the day they arrive is unknown.",
            f"Invoices more than {DOUBTFUL_AFTER_DAYS} days past due are left out as doubtful.",
            "Bills are paid on their due date; overdue bills are assumed paid in week 1.",
            "Open purchase orders count on their expected date only if no bill exists for them yet.",
            "Payroll, rent, taxes and other costs not entered as bills are not included.",
        ],
    }
