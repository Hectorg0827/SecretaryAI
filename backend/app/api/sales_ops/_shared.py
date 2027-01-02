"""Shared access control and source loading for the sales-ops API."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Optional

from fastapi import HTTPException

from app.connectors.errors import QuickBooksNotConnected
from app.auth.rbac import ROLE_PERMISSIONS
from app.intelligence.net_sales import detailed_sales
from app.intelligence.rep_credit import every_row
from app.intelligence.sales_ops.common import as_date, dec
from app.intelligence.sales_ops.facts import (
    SalesLine, account_index, build_sales_lines, scope_to_rep,
)

log = logging.getLogger(__name__)
MAX_PERIOD_DAYS = 366
LOOKBACK_DAYS = 365


def perms(user: dict) -> set[str]:
    return ROLE_PERMISSIONS.get(str(user.get("role") or "viewer"), set())


def full_view(user: dict) -> bool:
    """owner/manager see every account; everyone else is scoped or refused."""
    return "view_all" in perms(user)


def require_any(user: dict, *needed: str) -> None:
    if not any(p in perms(user) for p in needed):
        raise HTTPException(status_code=403, detail="Your role cannot use this feature")


MARGIN_FIELDS = ("gross_margin", "gross_margin_pct", "margin_cost_coverage_pct", "margin_complete")


def without_margin(rows: list[dict]) -> list[dict]:
    """Sales reps see sales, never what the company earns or pays. The fields are left out, not hidden."""
    return [{k: v for k, v in row.items() if k not in MARGIN_FIELDS} for row in rows]


def is_rep_scoped(user: dict) -> bool:
    """A user who may see only their own accounts (e.g. sales_rep)."""
    p = perms(user)
    return "view_own_accounts" in p and "view_all" not in p


def check_period(start: date, end: date, today: date | None = None) -> None:
    today = today or date.today()
    if end < start:
        raise HTTPException(422, "Period end is before its start")
    if end > today:
        raise HTTPException(422, "Period cannot end in the future")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise HTTPException(422, "Period is longer than one year")


def rows(result: Any) -> list[dict]:
    data = getattr(result, "data", None)
    if not isinstance(data, list):
        raise ValueError("Source returned no row list")
    return [r for r in data if isinstance(r, dict)]


def db_rows(call, what: str) -> list[dict]:
    try:
        return rows(call())
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Sales-ops source read failed")
        raise HTTPException(503, f"{what} could not be read; nothing was calculated") from exc


async def subtract_returns(adapter, lines: list[SalesLine], start: date, end: date) -> list[SalesLine]:
    """``lines`` plus one negative line for every product credited in the period.

    A credit belongs to the rep who made the sale. When a customer's sales
    were made by several reps, the credit goes to the rep of the latest sale of
    that product (or of anything, if that product was never sold to them).
    """
    from dataclasses import replace

    try:
        credits = await adapter.get_credit_memos_read_only(start, end)
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        log.warning("Sales-ops credit memo read failed")
        raise HTTPException(503, "Customer credits could not be read; nothing was calculated") from exc
    latest: dict[tuple[str, str], SalesLine] = {}
    products: dict[str, SalesLine] = {}
    for line in sorted(lines, key=lambda x: x.day):
        latest[(line.account_id, line.item_id)] = latest[(line.account_id, "")] = line
        products[line.item_id] = line
    out = list(lines)
    for credit in credits:
        day = as_date(credit.get("txn_date"))
        account = str(credit.get("customer_id") or "")
        for index, row in enumerate(credit.get("line_items") or []):
            item = str(row.get("item_id") or "")
            source = latest.get((account, item)) or latest.get((account, ""))
            if day is None or source is None:
                continue  # a customer with no sales in view cannot affect a rep's score
            product = products.get(item)
            # No quantity means money off, not goods coming back.
            qty, amount = dec(row.get("quantity")) or Decimal("0"), dec(row.get("amount"))
            if amount is None:
                raise HTTPException(503, "A customer credit has no amount; nothing was calculated")
            unit = product.cost / product.qty if product and product.cost is not None and product.qty else None
            out.append(replace(
                source, invoice_id=f"credit:{credit.get('source_credit_memo_id')}:{index}", day=day, item_id=item,
                item_name=product.item_name if product else item, brand=product.brand if product else "",
                category=product.category if product else "", qty=-qty, revenue=-amount,
                cost=Decimal("0") if not qty else -unit * qty if unit is not None else None))
    return out


async def load_sales_lines(adapter, db, user: dict, start: date, end: date, *,
                           net: bool = False, lookback_days: int = LOOKBACK_DAYS,
                           source: dict | None = None) -> tuple[list[SalesLine], dict]:
    """Sales lines from (start - lookback) to end, scoped for sales reps.

    ``net=True`` for any figure shown as sales: after credits, refunds and
    discounts, as on the dashboard. The default is invoiced product lines only,
    for contests (which subtract returns by their own rules) and buying habits.

    ``lookback_days=0`` reads only the period itself, for a view that needs no
    history. ``source`` is filled with the documents as QuickBooks gave them;
    the caller may show only those that appear in the returned, scoped lines.
    """
    company_id = user["company_id"]
    lookback = start - timedelta(days=lookback_days)
    try:
        inputs = await adapter.get_sales_report_inputs(current=(lookback, end), prior=(lookback, lookback))
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        log.warning("Sales-ops invoice read failed")
        raise HTTPException(503, "QuickBooks sales history is unavailable; nothing was calculated") from exc
    invoices = inputs.get("current_invoices") or []
    if source is not None:
        source.update(inputs)
    if net:
        try:
            invoices = detailed_sales(
                invoices, inputs["current_receipts"], inputs["current_credits"], period_start=start)
        except ValueError as exc:
            log.warning("Sales-ops source document invalid")
            raise HTTPException(503, "A QuickBooks document could not be read; nothing was calculated") from exc
    accounts = account_index(db_rows(
        lambda: SimpleNamespace(data=every_row(
            db, company_id, "accounts", "qb_customer_id,assigned_rep_id,territory,state,name", "qb_customer_id")),
        "Account assignments"))
    users = db_rows(lambda: db.table("users").select("id,full_name,email")
                    .eq("company_id", company_id).execute(), "Team members")
    rep_names = {str(u["id"]): str(u.get("full_name") or u.get("email") or "Rep") for u in users}
    unit_costs: dict[str, Decimal] = {}
    cost_source = "quickbooks_purchase_cost"
    try:
        for item in await adapter.get_inventory_merged():
            cost = dec(item.get("purchase_cost"))
            if item.get("qb_id") and cost is not None and cost > 0:
                unit_costs[str(item["qb_id"])] = cost
    except Exception:
        log.warning("Sales-ops cost read failed")
        cost_source = "unavailable"
    overrides = {}
    try:
        overrides = {str(r["item_id"]): r.get("brand") for r in rows(
            db.table("product_brand_overrides").select("item_id,brand").eq("company_id", company_id).execute())
            if r.get("item_id")}
    except Exception:
        log.warning("Sales-ops brand overrides unavailable")
    lines, quality = build_sales_lines(
        invoices=invoices, accounts=accounts,
        items=inputs.get("items") or {}, unit_costs=unit_costs,
        brand_overrides=overrides, rep_names=rep_names,
    )
    if is_rep_scoped(user):
        lines = scope_to_rep(lines, str(user.get("sub") or ""), rep_names)
    elif not full_view(user):
        raise HTTPException(403, "Your role cannot see sales by account")
    quality["cost_source"] = cost_source
    quality["lookback_start"] = lookback.isoformat()
    quality["scope"] = "own_accounts" if is_rep_scoped(user) else "all_accounts"
    return lines, quality


def rep_owns_account(db, user: dict, account_ref: str) -> bool:
    if not account_ref:
        return False
    found = db_rows(lambda: db.table("accounts").select("qb_customer_id,assigned_rep_id")
                    .eq("company_id", user["company_id"]).eq("qb_customer_id", account_ref).execute(),
                    "Account assignments")
    return any(r.get("assigned_rep_id") and str(r["assigned_rep_id"]) == str(user.get("sub")) for r in found)


async def enqueue_customer_draft(db, user: dict, *, to: str, subject: str, body: str, context: dict) -> dict:
    """Create a customer email as a pending draft (draft_and_wait). Never sends."""
    from app.actions.engine import ActionEngine
    payload = {"to": to, "subject": subject, "body": body, "context": context,
               "requested_by": user.get("sub")}
    try:
        return await ActionEngine(db).process("email_reply", payload,
                                              user["company_id"], str(user.get("sub") or ""))
    except Exception as exc:
        log.warning("Sales-ops draft enqueue failed")
        raise HTTPException(503, "The draft could not be saved for approval; nothing was sent") from exc


def first_row(result: Any) -> Optional[dict]:
    data = rows(result)
    return data[0] if data else None
