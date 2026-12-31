"""Accounts (customers) API — real QB data."""
import asyncio
import logging
import math
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.connectors.unified_adapter import read_invoice_summaries
from app.auth.rbac import get_current_user, require_permission
from app.intelligence.account_health import score_account
from app.intelligence.sales_analytics import (
    compute_account_velocity,
    compute_trend_comparison,
    filter_billable_invoices,
)

log = logging.getLogger(__name__)
router = APIRouter()


def _field(record, name: str, default=None):
    """Read a connector dataclass or a normalized mapping without falsey fallbacks."""
    if isinstance(record, dict):
        return record.get(name, default)
    return getattr(record, name, default)


def _assignments(db, company_id: str) -> dict[str, str]:
    """Customer id -> the sales rep it is assigned to in Lion BI."""
    found: dict[str, str] = {}
    try:
        if not company_id:
            raise ValueError("No company on this session")
        for start in range(0, 100_000, 1000):
            rows = (db.table("accounts").select("qb_customer_id,assigned_rep_id").eq("company_id", company_id)
                    .not_.is_("assigned_rep_id", "null").order("qb_customer_id").range(start, start + 999).execute().data) or []
            found.update({str(r["qb_customer_id"]): str(r["assigned_rep_id"]) for r in rows
                          if r.get("qb_customer_id") and r.get("assigned_rep_id")})
            if len(rows) < 1000:
                break
    except Exception as exc:
        log.error("Account assignments unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Account assignments could not be read") from None
    return found


def _rep_names(db, company_id: str) -> dict[str, str]:
    try:
        rows = db.table("users").select("id,full_name,email").eq("company_id", company_id).limit(500).execute().data or []
    except Exception:
        log.warning("Team names unavailable for the accounts list")
        return {}
    return {str(r["id"]): str(r.get("full_name") or r.get("email") or "Rep") for r in rows if r.get("id")}


def _owned_by_sales_rep(customer, user: dict, assigned: dict[str, str]) -> bool:
    """An absent or unverified assignment grants no sales-rep access."""
    rep = assigned.get(str(_field(customer, "qb_id") or ""))
    return bool(rep and rep == user.get("sub"))


def _finite_amount(value, *, field: str, signed: bool = False) -> Decimal:
    if value is None or isinstance(value, bool):
        raise ValueError(f"{field} is missing or invalid")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{field} is missing or invalid") from exc
    if not result.is_finite() or (result < 0 and not signed):
        raise ValueError(f"{field} is missing or invalid")
    return result


def _response_money(value: Decimal, *, field: str) -> float:
    try:
        numeric = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{field} cannot be represented as a finite amount") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{field} cannot be represented as a finite amount")
    return numeric


def _invoice_row(invoice) -> dict:
    """Normalize observed invoice dates/money/identity once for both endpoints."""
    source_id = _field(invoice, "qb_id") or _field(invoice, "id")
    customer_id = _field(invoice, "customer_id")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("Account invoice missing source id")
    if not isinstance(customer_id, str) or not customer_id.strip():
        raise ValueError("Account invoice missing customer id")

    raw_date = _field(invoice, "date")
    if raw_date is None:
        raw_date = _field(invoice, "order_date")
    if isinstance(raw_date, datetime):
        raise ValueError("Account invoice date must be a calendar date")
    if isinstance(raw_date, date):
        invoice_date = raw_date
    elif isinstance(raw_date, str):
        try:
            invoice_date = date.fromisoformat(raw_date)
        except ValueError as exc:
            raise ValueError("Account invoice has invalid date") from exc
    else:
        raise ValueError("Account invoice missing date")

    raw_total = _field(invoice, "total")
    if raw_total is None:
        raw_total = _field(invoice, "total_amount")
    amount = _response_money(
        _finite_amount(raw_total, field="Invoice total"), field="Invoice total",
    )
    status = _field(invoice, "status")
    if status is not None and not isinstance(status, str):
        raise ValueError("Account invoice has invalid status")

    items = _field(invoice, "line_items")
    if items is None:
        items = _field(invoice, "items")
    if items is None:
        items = []
    if not isinstance(items, list):
        raise ValueError("Account invoice line items must be a list")

    return {
        "id": source_id.strip(),
        "customer_id": customer_id.strip(),
        "customer_name": _field(invoice, "customer_name") or "",
        "date": invoice_date.isoformat(),
        "order_date": invoice_date.isoformat(),
        "total": amount,
        "total_amount": amount,
        "status": status or "",
        "items": items,
        "line_items_observed": _field(invoice, "line_items_observed", True),
    }


def _to_account_dict(customer, orders: list[dict], last_order_str: str | None) -> dict:
    """
    Normalise a QB Customer object + order history into the shape expected
    by the frontend Account interface:
      id, name, email, phone, state, health_status, health_score,
      last_order_date, current_balance, avg_order_value, assigned_rep
    """
    last_order = date.fromisoformat(last_order_str) if last_order_str else None

    cid = _field(customer, "qb_id", "")
    name = _field(customer, "name", "")

    # QuickBooks Desktop can leave a balance blank. Unknown is not $0.
    raw_balance = _field(customer, "balance")
    balance = (None if raw_balance is None
               else _finite_amount(raw_balance, field="current_balance", signed=True))
    if orders and balance is not None and balance >= 0:
        health = score_account(
            account_id=cid,
            account_name=name,
            last_order_date=last_order,
            avg_order_cycle_days=None,
            order_history=orders,
            current_balance=balance,
        )
        health_status, health_score = health.status, health.score
    else:
        # The adapter fetches only 365 days, not lifetime activity. An empty
        # window cannot prove dormancy. Negative customer balances may reflect
        # credits; the health scorer cannot model them until AR reconciliation.
        health_status, health_score = "unknown", None

    billed_total = sum((Decimal(str(o["total"])) for o in orders), Decimal("0"))
    average = round(billed_total / len(orders), 2) if orders else Decimal("0")
    avg_order_value = _response_money(average, field="avg_order_value")

    return {
        "id":              cid,           # frontend uses `id`, not `qb_id`
        "name":            name,
        "email":           _field(customer, "email") or "",
        "phone":           _field(customer, "phone") or "",
        "state":           _field(customer, "state") or "",
        "health_status":   health_status,
        "health_score":    health_score,
        "health_data_quality": (
            "balance_not_reported" if balance is None else
            "credit_balance_unscored" if balance < 0 else "partial_365_day_window"
        ),
        "history_window_days": 365,
        "last_order_date": last_order_str,
        "current_balance": None if balance is None else _response_money(balance, field="current_balance"),
        "avg_order_value": avg_order_value,
        "avg_order_value_observed": bool(orders),
        "assigned_rep":    None,           # not available from QB yet
    }


def _rep_fields(customer_id: str, assigned: dict[str, str], names: dict[str, str]) -> dict:
    rep = assigned.get(str(customer_id or ""))
    return {"assigned_rep_id": rep, "assigned_rep": names.get(rep, "Rep") if rep else None}


@router.get("/")
@router.get("", include_in_schema=False)
async def list_accounts(
    limit: int = Query(50, ge=1, le=5000),
    user: dict = Depends(get_current_user),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    """
    List customers with their latest health score.
    Access:
      owner / manager  → all accounts
      back_office      → all accounts (read-only enforced at UI)
      sales_rep        → own accounts only (filtered by assigned_rep_id)
      viewer and below → 403
    """
    from fastapi import HTTPException
    role = user.get("role", "viewer")
    if role not in ("owner", "manager", "sales_rep", "back_office"):
        raise HTTPException(status_code=403, detail="Insufficient permissions to view accounts")

    reps_known = True
    try:
        assigned = _assignments(db, user.get("company_id"))
    except HTTPException:
        # A rep's list depends on this; for everyone else it only fills a column.
        if role == "sales_rep":
            raise
        assigned, reps_known = {}, False
    names = _rep_names(db, user.get("company_id")) if assigned else {}
    customers, invoices = await asyncio.gather(
        adapter.get_all_customers(),
        read_invoice_summaries(adapter, 365),
    )
    if role == "sales_rep":
        customers = [customer for customer in customers if _owned_by_sales_rep(customer, user, assigned)]

    # Normalize and check duplicate source identities before calculating any
    # account metric. Only verified owned accounts contribute to a rep's view.
    visible_ids = {_field(customer, "qb_id") for customer in customers}
    rows = [
        _invoice_row(inv) for inv in invoices
        if _field(inv, "customer_id") in visible_ids
    ]
    billable = filter_billable_invoices(rows)

    by_customer: dict[str, list] = {}
    for inv in billable:
        cid = inv["customer_id"]
        by_customer.setdefault(cid, []).append({
            "date": inv["date"],
            "total": inv["total"],
        })

    results = []
    for customer in customers[:limit]:
        cid = _field(customer, "qb_id", "")

        orders = by_customer.get(cid, [])
        dates = [o["date"] for o in orders if o["date"]]
        last_order_str = max(dates, default=None)
        results.append({**_to_account_dict(customer, orders, last_order_str),
                        **_rep_fields(cid, assigned, names)})

    return {"accounts": results, "total": len(customers), "reps_known": reps_known}


@router.get("/{account_id}")
async def get_account(
    account_id: str,
    user: dict = Depends(get_current_user),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    """Get a single account with full order history and velocity analysis."""
    # Same role gate as list_accounts — viewers cannot read account detail.
    role = user.get("role", "viewer")
    if role not in ("owner", "manager", "sales_rep", "back_office"):
        raise HTTPException(status_code=403, detail="Not authorized to view accounts")

    customers = await adapter.get_all_customers()
    customer = next(
        (c for c in customers if _field(c, "qb_id", "") == account_id),
        None,
    )
    if not customer:
        raise HTTPException(status_code=404, detail="Account not found")
    try:
        assigned = _assignments(db, user.get("company_id"))
    except HTTPException:
        if role == "sales_rep":
            raise
        assigned = {}
    if role == "sales_rep" and not _owned_by_sales_rep(customer, user, assigned):
        raise HTTPException(status_code=403, detail="Account is not assigned to this sales representative")

    invoices = await read_invoice_summaries(adapter, 365)
    account_invoices = [
        inv for inv in invoices
        if _field(inv, "customer_id", "") == account_id
    ]

    invoice_dicts = [_invoice_row(inv) for inv in account_invoices]
    billed = filter_billable_invoices(invoice_dicts)
    velocity = compute_account_velocity(billed) if billed else {}
    trend = compute_trend_comparison(billed, days=30) if billed else {}

    last_order_str = max((row["date"] for row in billed), default=None)
    score_rows = [{"date": row["date"], "total": row["total"]} for row in billed]
    base = _to_account_dict(customer, score_rows, last_order_str)

    # Provider enumeration order is not a chronological business contract.
    recent_invoices = sorted(
        invoice_dicts, key=lambda row: (row["order_date"], row["id"]), reverse=True,
    )[:20]

    return {
        **base,
        **_rep_fields(account_id, assigned, _rep_names(db, user.get("company_id")) if assigned else {}),
        "velocity":       velocity,
        "trend_30d":      trend,
        "recent_invoices": recent_invoices,
    }


ORDER_HISTORY_DAYS = 365
_ACCOUNT_ROLES = ("owner", "manager", "sales_rep", "back_office")


def _order_row(invoice) -> dict:
    """One invoice as shown on the account's Orders tab; invalid data raises."""
    row = _invoice_row(invoice)

    raw_due = _field(invoice, "due_date")
    if raw_due is None or raw_due == "":
        due_date = None
    elif isinstance(raw_due, date) and not isinstance(raw_due, datetime):
        due_date = raw_due.isoformat()
    elif isinstance(raw_due, str):
        try:
            due_date = date.fromisoformat(raw_due).isoformat()
        except ValueError as exc:
            raise ValueError("Account invoice has invalid due date") from exc
    else:
        raise ValueError("Account invoice has invalid due date")

    # Unknown open balance stays unknown; it is never shown as $0 owed.
    raw_balance = _field(invoice, "balance")
    balance_due = None
    if raw_balance is not None:
        balance_due = _response_money(
            _finite_amount(raw_balance, field="Invoice balance"), field="Invoice balance",
        )

    return {
        "id": row["id"],
        "invoice_date": row["date"],
        "due_date": due_date,
        "total_amount": row["total"],
        "balance_due": balance_due,
        "status": row["status"],
        "line_items_observed": row["line_items_observed"],
    }


@router.get("/{account_id}/orders")
async def get_account_orders(
    account_id: str,
    limit: int = Query(100, ge=1, le=500),
    user: dict = Depends(get_current_user),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    """Invoices billed to one account in the last 365 days, newest first.

    Same access as account detail: owner/manager/back office, and a sales rep
    only for an account assigned to them. Tenant scope comes from the adapter
    built for ``user["company_id"]``. A failed or unreadable source is an
    outage (503), never an empty order list.
    """
    role = user.get("role", "viewer")
    if role not in _ACCOUNT_ROLES:
        raise HTTPException(status_code=403, detail="Not authorized to view accounts")

    try:
        customers = await adapter.get_all_customers()
    except Exception as exc:
        log.warning("Account orders: customer source read failed")
        raise HTTPException(
            status_code=503, detail="Customer records are unavailable right now",
        ) from exc
    customer = next(
        (c for c in customers if _field(c, "qb_id", "") == account_id),
        None,
    )
    if not customer:
        raise HTTPException(status_code=404, detail="Account not found")
    if role == "sales_rep" and not _owned_by_sales_rep(customer, user, _assignments(db, user["company_id"])):
        raise HTTPException(status_code=403, detail="Account is not assigned to this sales representative")

    try:
        invoices = await read_invoice_summaries(adapter, ORDER_HISTORY_DAYS)
    except Exception as exc:
        log.warning("Account orders: invoice source read failed")
        raise HTTPException(
            status_code=503, detail="Order history is unavailable right now",
        ) from exc

    rows: list[dict] = []
    unmatched = 0
    try:
        for invoice in invoices:
            customer_id = _field(invoice, "customer_id")
            if not isinstance(customer_id, str) or not customer_id.strip():
                # Could belong to this account; reported, never silently dropped.
                unmatched += 1
                continue
            if customer_id.strip() == account_id:
                rows.append(_order_row(invoice))
        if len({row["id"] for row in rows}) != len(rows):
            raise ValueError("Account invoices have duplicate source ids")
    except (ValueError, TypeError, ArithmeticError) as exc:
        log.warning("Account orders: invoice data unreadable")
        raise HTTPException(
            status_code=503,
            detail="Order history for this account could not be read completely",
        ) from exc

    # Provider enumeration order is not a chronological business contract.
    rows.sort(key=lambda row: (row["invoice_date"], row["id"]), reverse=True)
    return {
        "account_id": account_id,
        "orders": rows[:limit],
        "count": min(len(rows), limit),
        "total": len(rows),
        "truncated": len(rows) > limit,
        "history_window_days": ORDER_HISTORY_DAYS,
        "unmatched_invoices": unmatched,
    }


class AssignRepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rep_id: Optional[UUID] = None  # None takes the customer away from any rep


class AssignManyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_ids: list[str] = Field(min_length=1, max_length=5000)
    rep_id: Optional[UUID] = None  # None takes the customers away from any rep


def _check_rep(db, company_id: str, rep_id: str | None) -> None:
    if not rep_id:
        return
    rows = (db.table("users").select("id,role,is_active").eq("id", rep_id)
            .eq("company_id", company_id).limit(1).execute().data)
    if not rows or rows[0].get("role") != "sales_rep" or rows[0].get("is_active") is not True:
        raise HTTPException(status_code=422, detail="Choose an active sales rep on your team")


@router.put("/reps/assign")
async def assign_many(
    body: AssignManyRequest,
    user: dict = Depends(get_current_user),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    """Give many customers to one rep. Every customer is checked first; they are saved together or not at all."""
    if user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Only an owner or manager can assign customers")
    company_id, rep_id = user["company_id"], str(body.rep_id) if body.rep_id else None
    wanted = list(dict.fromkeys(body.account_ids))
    names = {str(_field(c, "qb_id")): _field(c, "name") for c in await adapter.get_all_customers() if _field(c, "qb_id")}
    if any(key not in names for key in wanted):
        raise HTTPException(status_code=404, detail="Some of these customers were not found. Reload the list; nothing was changed.")
    try:
        _check_rep(db, company_id, rep_id)
        saved = db.table("accounts").upsert([
            {"company_id": company_id, "qb_customer_id": key, "name": names[key] or key, "assigned_rep_id": rep_id}
            for key in wanted
        ], on_conflict="company_id,qb_customer_id").execute().data
    except HTTPException:
        raise
    except Exception as exc:
        log.error("Account assignment failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="The assignment could not be saved") from None
    if not saved:
        raise HTTPException(status_code=503, detail="The assignment could not be saved")
    from app.utils.audit import write_audit_event
    write_audit_event(db, company_id=company_id, event_type="account_rep_assigned", actor_id=user["sub"],
                      action_class="commit", metadata={"account_refs": wanted, "count": len(wanted), "rep_id": rep_id})
    return {"count": len(wanted), "assigned_rep_id": rep_id,
            "assigned_rep": _rep_names(db, company_id).get(rep_id, "Rep") if rep_id else None}


@router.put("/{account_id}/rep")
async def assign_rep(
    account_id: str,
    body: AssignRepRequest,
    user: dict = Depends(get_current_user),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    """Give a customer to a sales rep. The rep then sees it, and its sales count for them."""
    if user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Only an owner or manager can assign customers")
    company_id, rep_id = user["company_id"], str(body.rep_id) if body.rep_id else None
    customer = next((c for c in await adapter.get_all_customers() if _field(c, "qb_id", "") == account_id), None)
    if customer is None:
        raise HTTPException(status_code=404, detail="Account not found")
    try:
        _check_rep(db, company_id, rep_id)
        saved = db.table("accounts").upsert({
            "company_id": company_id, "qb_customer_id": account_id,
            "name": _field(customer, "name") or account_id, "assigned_rep_id": rep_id,
        }, on_conflict="company_id,qb_customer_id").execute().data
    except HTTPException:
        raise
    except Exception as exc:
        log.error("Account assignment failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="The assignment could not be saved") from None
    if not saved:
        raise HTTPException(status_code=503, detail="The assignment could not be saved")
    from app.utils.audit import write_audit_event
    write_audit_event(db, company_id=company_id, event_type="account_rep_assigned", actor_id=user["sub"],
                      action_class="commit", metadata={"account_ref": account_id, "rep_id": rep_id})
    return {"account_id": account_id, **_rep_fields(account_id, {account_id: rep_id} if rep_id else {}, _rep_names(db, company_id))}


@router.get("/reps/list")
async def list_reps(user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Active sales reps, for the assignment menu."""
    if user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Only an owner or manager can assign customers")
    try:
        rows = (db.table("users").select("id,full_name,email").eq("company_id", user["company_id"])
                .eq("role", "sales_rep").eq("is_active", True).order("full_name").limit(500).execute().data) or []
    except Exception:
        raise HTTPException(status_code=503, detail="Sales reps could not be read") from None
    return {"reps": [{"id": r["id"], "name": r.get("full_name") or r.get("email") or "Rep"} for r in rows]}
