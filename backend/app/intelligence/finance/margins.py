"""Gross margin by brand, SKU, account, rep or territory.

Revenue comes from product lines on QuickBooks invoices in the period; credit
memo lines (credits and returns) reduce revenue in the group they belong to and
are also reported on their own. Cost is the item's current QuickBooks purchase
cost times quantity: it is *not* a historical or landed cost, and a line whose
item has no cost is kept out of the margin (shown as cost coverage) instead of
being treated as free.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping

from app.intelligence.rep_credit import RepCredit
from app.intelligence.finance._money import (
    ZERO, check_currency, clean_text, field, money, pct, to_decimal,
)

DIMENSIONS = ("brand", "sku", "account", "rep", "territory")
_EXCLUDED = frozenset({"void", "voided", "cancelled", "canceled", "deleted", "draft"})
UNBRANDED = "Unbranded"
UNASSIGNED = "Unassigned"
UNKNOWN_TERRITORY = "Unknown territory"


def _group_key(dimension: str, *, item_id: str, item: Mapping[str, Any], customer_id: str,
               customer: Mapping[str, Any], rep: str | None) -> tuple[str, str]:
    if dimension == "brand":
        name = clean_text(item.get("brand")) or UNBRANDED
        return name, name
    if dimension == "sku":
        return item_id, clean_text(item.get("sku")) or clean_text(item.get("name")) or item_id
    if dimension == "account":
        return customer_id or "unknown", clean_text(customer.get("name")) or customer_id or "Unknown"
    if dimension == "rep":
        name = clean_text(rep) or clean_text(customer.get("rep")) or UNASSIGNED
        return name, name
    territory = clean_text(customer.get("territory"), 40) or UNKNOWN_TERRITORY
    return territory, territory


def build_margin_report(
    invoices: Iterable[Any],
    credit_memos: Iterable[Mapping[str, Any]],
    *,
    items: Mapping[str, Mapping[str, Any]],
    customers: Mapping[str, Mapping[str, Any]],
    dimension: str,
    start: date,
    end: date,
    currency: str,
    source_system: str,
    source_observed_at: str,
    credit: RepCredit | None = None,
    within: Mapping[str, str] | None = None,
) -> dict:
    """``within`` keeps only the lines of one or more groups, for example {"brand": "Rioja"}."""
    if dimension not in DIMENSIONS:
        raise ValueError("Unknown margin dimension")
    within = dict(within or {})
    if any(d not in DIMENSIONS for d in within):
        raise ValueError("Unknown margin dimension")
    within_names: dict[str, str] = {}
    currency = check_currency(currency)
    groups: dict[str, dict] = {}
    lines_skipped = 0
    foreign_documents = 0
    credits_rep_unattributed = 0
    seen_invoices: set[str] = set()
    # Rep for a credit memo with no rep of its own: the customer's rep when every
    # in-period invoice for that customer carries the same single rep.
    reps_by_customer: dict[str, set[str]] = {}

    def rep_of(customer_id: str, on_invoice: Any) -> str | None:
        return (credit.name(customer_id, on_invoice) if credit else clean_text(on_invoice)) or None

    def group(key: str, label: str) -> dict:
        return groups.setdefault(key, {
            "key": key, "label": label, "gross_revenue": ZERO, "credits_and_returns": ZERO,
            "costed_revenue": ZERO, "cost_of_goods": ZERO, "quantity": ZERO,
            "uncosted_revenue": ZERO, "invoice_ids": set(), "customer_ids": set(),
        })

    def add_line(*, sign: int, line: Mapping[str, Any], customer_id: str, rep: str | None,
                 invoice_id: str) -> None:
        nonlocal lines_skipped
        item_id = str(line.get("item_id") or "")
        try:
            amount = to_decimal(line.get("amount"), "line amount", allow_negative=True)
            qty = to_decimal(line.get("quantity", 0) if line.get("quantity") is not None else 0,
                             "line qty", allow_negative=True)
        except ValueError:
            lines_skipped += 1
            return
        item = items.get(item_id, {})
        customer = customers.get(customer_id, {})
        for name, wanted in within.items():
            found, shown = _group_key(name, item_id=item_id, item=item, customer_id=customer_id, customer=customer, rep=rep)
            if found != wanted:
                return
            within_names[name] = shown
        key, label = _group_key(dimension, item_id=item_id, item=item, customer_id=customer_id,
                                customer=customer, rep=rep)
        g = group(key, label)
        cost = item.get("unit_cost")
        if sign > 0:
            g["gross_revenue"] += amount
            g["quantity"] += qty
            g["invoice_ids"].add(invoice_id)
        else:
            g["credits_and_returns"] += amount
        if customer_id:
            g["customer_ids"].add(customer_id)
        if isinstance(cost, Decimal):
            g["costed_revenue"] += sign * amount
            if sign > 0:
                g["cost_of_goods"] += qty * cost
        else:
            g["uncosted_revenue"] += sign * amount

    for inv in invoices:
        inv_id = str(field(inv, "qb_id") or field(inv, "id") or "")
        if not inv_id or inv_id in seen_invoices:
            continue
        seen_invoices.add(inv_id)
        if str(field(inv, "status") or "").lower() in _EXCLUDED:
            continue
        if field(inv, "currency") and field(inv, "currency") != currency:
            foreign_documents += 1  # No exchange rate: never mix currencies.
            continue
        inv_date = field(inv, "date")
        if isinstance(inv_date, date) and not (start <= inv_date <= end):
            continue
        inv_customer = str(field(inv, "customer_id") or "")
        reps_by_customer.setdefault(inv_customer, set()).add(
            rep_of(inv_customer, field(inv, "sales_rep")) or clean_text(customers.get(inv_customer, {}).get("rep"))
            or UNASSIGNED)
        for line in field(inv, "line_items") or []:
            add_line(sign=1, line=line, customer_id=inv_customer,
                     rep=rep_of(inv_customer, field(inv, "sales_rep")), invoice_id=inv_id)

    credit_total = ZERO
    for memo in credit_memos:
        memo_id = str(memo.get("source_credit_memo_id") or "")
        if memo.get("currency") and memo.get("currency") != currency:
            foreign_documents += 1
            continue
        memo_customer = str(memo.get("customer_id") or "")
        memo_rep = clean_text(memo.get("sales_rep")) or None
        if memo_rep is None:
            customer_reps = reps_by_customer.get(memo_customer, set())
            if len(customer_reps) == 1:
                memo_rep = next(iter(customer_reps))
            elif dimension == "rep" and memo.get("line_items"):
                credits_rep_unattributed += 1
        if credit:
            memo_rep = rep_of(memo_customer, None if memo_rep == UNASSIGNED else memo_rep)
        for line in memo.get("line_items") or []:
            add_line(sign=-1, line=line, customer_id=memo_customer,
                     rep=memo_rep, invoice_id=memo_id)
        try:
            credit_total += to_decimal(memo.get("total"), "credit memo total")
        except ValueError:
            pass

    rows = []
    totals = {k: ZERO for k in ("gross_revenue", "credits_and_returns", "costed_revenue",
                                "cost_of_goods", "uncosted_revenue")}
    for g in groups.values():
        net = g["gross_revenue"] - g["credits_and_returns"]
        margin = g["costed_revenue"] - g["cost_of_goods"]
        for k in totals:
            totals[k] += g[k]
        rows.append({
            "key": g["key"], "label": g["label"],
            "gross_revenue": money(g["gross_revenue"]),
            "credits_and_returns": money(g["credits_and_returns"]),
            "net_revenue": money(net),
            "cost_of_goods": money(g["cost_of_goods"]),
            "gross_margin": money(margin),
            "gross_margin_pct": pct(margin, g["costed_revenue"]),
            "cost_coverage_pct": pct(g["costed_revenue"], net) if net else None,
            "quantity": str(g["quantity"].normalize()) if g["quantity"] else "0",
            "invoice_count": len(g["invoice_ids"]),
            "customer_count": len(g["customer_ids"]),
            "_net": net, "_margin": margin, "_cogs": g["cost_of_goods"], "_qty": g["quantity"],
            "_costed": g["costed_revenue"],
        })
    rows.sort(key=lambda r: (-r["_net"], r["label"].casefold()))
    net_total = totals["gross_revenue"] - totals["credits_and_returns"]
    margin_total = totals["costed_revenue"] - totals["cost_of_goods"]
    exceptions = []
    if lines_skipped:
        exceptions.append("lines_skipped_invalid")
    if totals["uncosted_revenue"]:
        exceptions.append("items_without_cost")
    if foreign_documents:
        exceptions.append("foreign_currency_documents_excluded")
    if credits_rep_unattributed:
        exceptions.append("credit_memos_rep_unattributed")
    public_rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
    return {
        **({"within": [{"dimension": d, "key": k, "label": within_names.get(d, k)} for d, k in within.items()]} if within else {}),
        "dimension": dimension, "start": start.isoformat(), "end": end.isoformat(),
        "currency": currency, "source_system": source_system,
        "source_observed_at": source_observed_at, "accounting_reconciled": False,
        "totals": {
            "gross_revenue": money(totals["gross_revenue"]),
            "credits_and_returns": money(totals["credits_and_returns"]),
            # Whole documents cannot be split between groups, so a part of the report has no such total.
            "credit_memo_documents_total": None if within else money(credit_total),
            "net_revenue": money(net_total),
            "cost_of_goods": money(totals["cost_of_goods"]),
            "gross_margin": money(margin_total),
            "gross_margin_pct": pct(margin_total, totals["costed_revenue"]),
            "cost_coverage_pct": pct(totals["costed_revenue"], net_total) if net_total else None,
        },
        "rows": public_rows,
        "_rows_exact": rows,
        "lines_skipped": lines_skipped,
        "foreign_currency_documents_excluded": foreign_documents,
        "credit_memos_rep_unattributed": credits_rep_unattributed,
        "exceptions": exceptions,
        "cost_basis": "current_quickbooks_purchase_cost_not_landed",
        "notes": [
            "Revenue is invoice product lines; tax, shipping charges and discounts lines are not included.",
            "Credit memos (credits and returns) reduce revenue; the product cost is not added back, "
            "because Lion BI cannot see whether returned goods were resold.",
            "Cost is today's QuickBooks purchase cost per item, not the landed cost at the time of sale.",
            "Lines whose item has no cost are kept out of the margin percentage (see cost coverage).",
        ],
    }
