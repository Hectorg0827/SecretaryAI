"""Normalize invoices into per-line sales facts with rep, territory and state.

Sources (all already tenant-scoped by the caller):
- invoices: QuickBooks invoices with ``line_items`` and optional ``sales_rep``
  (the invoice "Sales Rep" custom field, a free-text name).
- accounts: rows of the ``accounts`` table keyed by ``qb_customer_id`` that
  carry ``assigned_rep_id`` (a Lion BI user id), ``territory`` and ``state``.
- items: item id -> {name, sku, brand, category}.
- unit_costs: item id -> Decimal purchase cost per unit (QuickBooks purchase
  cost, NOT landed cost). Missing cost means margin is unknown for that line.

Rep identity: an account's ``assigned_rep_id`` wins ("user:<id>"); otherwise
the invoice Sales Rep name ("name:<text>"); otherwise unassigned (""). Only a
``user:`` assignment can scope a sales rep's own view: a free-text invoice
name is never treated as proof of identity.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from app.intelligence.net_sales import OTHER_ITEM_ID, OTHER_ITEM_NAME

from .common import as_date, clean, dec, field

EXCLUDED_STATUSES = frozenset({
    "void", "voided", "cancelled", "canceled", "deleted", "draft", "refunded",
})
UNASSIGNED = ""


@dataclass(frozen=True)
class SalesLine:
    invoice_id: str
    day: date
    account_id: str
    account_name: str
    rep_key: str          # "user:<uuid>", "name:<text>" or "" (unassigned)
    rep_label: str
    territory: str        # "" when unknown
    state: str            # "" when unknown
    item_id: str
    item_name: str
    brand: str            # "" when unknown
    category: str         # "" when unknown (falls back to brand)
    qty: Optional[Decimal]
    revenue: Decimal
    cost: Optional[Decimal]   # extended cost (unit cost x qty) or None
    is_order: bool = True     # False for a credit memo or refund

    @property
    def margin(self) -> Optional[Decimal]:
        return None if self.cost is None else self.revenue - self.cost


def account_index(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict]:
    """qb_customer_id -> {assigned_rep_id, territory, state, name}."""
    out: dict[str, dict] = {}
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        key = clean(row.get("qb_customer_id"), 64)
        if not key:
            continue
        out[key] = {
            "assigned_rep_id": clean(row.get("assigned_rep_id"), 64),
            "territory": clean(row.get("territory"), 80),
            "state": clean(row.get("state"), 2).upper(),
            "name": clean(row.get("name"), 120),
        }
    return out


def build_sales_lines(
    *,
    invoices: Iterable[Any],
    accounts: Mapping[str, dict],
    items: Mapping[str, dict],
    unit_costs: Mapping[str, Decimal],
    brand_overrides: Mapping[str, Optional[str]] | None = None,
    rep_names: Mapping[str, str] | None = None,
    customer_states: Mapping[str, str] | None = None,
) -> tuple[list[SalesLine], dict]:
    """Return (lines, quality counters). Nothing is guessed or zero-filled."""
    brand_overrides = brand_overrides or {}
    rep_names = rep_names or {}
    customer_states = customer_states or {}
    quality = {
        "invoices_used": 0, "invoices_excluded_status": 0, "invoices_invalid": 0,
        "invoices_duplicate": 0, "lines_skipped": 0, "lines_without_cost": 0,
        "lines_without_rep": 0, "lines_without_territory": 0, "lines_without_state": 0,
    }
    seen: set[str] = set()
    lines: list[SalesLine] = []
    for invoice in invoices or []:
        status = str(field(invoice, "status") or "").strip().lower()
        if status in EXCLUDED_STATUSES:
            quality["invoices_excluded_status"] += 1
            continue
        invoice_id = clean(field(invoice, "qb_id") or field(invoice, "id"), 64)
        day = as_date(field(invoice, "date"))
        account_id = clean(field(invoice, "customer_id"), 64)
        if not invoice_id or day is None or not account_id:
            quality["invoices_invalid"] += 1
            continue
        if invoice_id in seen:
            quality["invoices_duplicate"] += 1
            continue
        seen.add(invoice_id)
        is_order = bool(field(invoice, "is_order", True))
        quality["invoices_used"] += is_order
        acct = accounts.get(account_id, {})
        assigned = acct.get("assigned_rep_id") or ""
        invoice_rep = clean(field(invoice, "sales_rep"), 80)
        if assigned:
            rep_key, rep_label = f"user:{assigned}", rep_names.get(assigned) or "Assigned rep"
        elif invoice_rep:
            rep_key, rep_label = f"name:{invoice_rep}", invoice_rep
        else:
            rep_key, rep_label = UNASSIGNED, "Unassigned"
        territory = acct.get("territory") or ""
        state = acct.get("state") or clean(customer_states.get(account_id), 2).upper()
        name = clean(field(invoice, "customer_name"), 120) or acct.get("name") or account_id
        for raw in field(invoice, "line_items") or []:
            if not isinstance(raw, Mapping):
                quality["lines_skipped"] += 1
                continue
            item_id = clean(raw.get("item_id"), 64)
            amount = dec(raw.get("amount"))
            if not item_id or amount is None:
                quality["lines_skipped"] += 1
                continue
            qty = dec(raw.get("quantity"))
            info = items.get(item_id) or {}
            brand = clean(brand_overrides.get(item_id) or info.get("brand"), 80)
            if item_id == OTHER_ITEM_ID:
                brand = OTHER_ITEM_NAME  # its own row, not a product that lacks a brand
            category = clean(info.get("category"), 80) or brand
            unit_cost = unit_costs.get(item_id)
            cost = unit_cost * qty if (unit_cost is not None and unit_cost > 0 and qty is not None) else None
            if qty is None and amount < 0 and (item_id == OTHER_ITEM_ID or not is_order):
                cost = Decimal("0")  # money off, not goods coming back
            if cost is None:
                quality["lines_without_cost"] += 1
            if not rep_key:
                quality["lines_without_rep"] += 1
            if not territory:
                quality["lines_without_territory"] += 1
            if not state:
                quality["lines_without_state"] += 1
            lines.append(SalesLine(
                invoice_id=invoice_id, day=day, account_id=account_id, account_name=name,
                rep_key=rep_key, rep_label=rep_label, territory=territory, state=state,
                item_id=item_id, item_name=clean(raw.get("name") or info.get("name"), 120) or item_id,
                brand=brand, category=category, qty=qty, revenue=amount, cost=cost, is_order=is_order,
            ))
    return lines, quality


def scope_to_rep(lines: Iterable[SalesLine], user_id: str) -> list[SalesLine]:
    """Only lines on accounts assigned to this Lion BI user. Fails closed."""
    if not user_id:
        return []
    key = f"user:{user_id}"
    return [line for line in lines if line.rep_key == key]
