"""Finance planning: AP, 13-week cash forecast, margins, brand P&L, AR collections.

Read-only views over the tenant's own QuickBooks (Online or Desktop) through
the UnifiedDataAdapter. Every response discloses ``source_system``, ``as_of``
/ ``source_observed_at``, the confirmed currency and ``accounting_reconciled:
False``. Money is serialized as exact 2-decimal strings, never floats.

Access: the caller's finance role is re-checked against the users table on
every request (a signed JWT alone cannot keep a revoked role). Scopes come
from ``app.domain.finance_access``: AP needs "ap", AR needs "ar", cash
forecast and brand P&L need "ledger", margins need "ledger" or "pricing".
Owners and managers hold every scope.

The only write paths are the company's own planning settings (owner/manager)
and, behind FINANCE_COLLECTION_REMINDER_DRAFTS_ENABLED (default off),
collection-reminder *drafts* placed in the approval queue. Nothing here sends
a message or touches QuickBooks.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_db
from app.api.finance_workspace import _current_role
from app.api.insights._common import advisory_response, read_source, row_value
from app.auth.rbac import require_permission
from app.config import get_settings
from app.connectors.errors import QuickBooksNotConnected
from app.domain.finance_access import finance_scopes_for_role
from app.intelligence.collections import prioritize_ar_collections
from app.intelligence.finance._money import clean_text, money, to_date, to_decimal
from app.intelligence.finance.brand_pnl import build_brand_pnl, validate_allocation_model
from app.intelligence.finance.cash_forecast import build_cash_forecast
from app.intelligence.finance.collection_reminders import (
    LANGUAGES, draft_reminder, eligible_for_reminder,
)
from app.intelligence.finance.margins import DIMENSIONS, build_margin_report
from app.intelligence.finance.payables import CATEGORIES, build_payables_report
from app.intelligence.receivables import age_invoice_balances
from app.intelligence.rep_credit import load_rep_credit
from app.utils.company_date import company_today

log = logging.getLogger(__name__)
router = APIRouter()

SETTINGS_TABLE = "finance_planning_settings"
CASH_ALERT_REPORT_TYPE = "cash_forecast_alert"
REMINDER_ACTION_TYPE = "draft_collection_reminder"
PAYMENT_HISTORY_DAYS = 365
MAX_PERIOD_DAYS = 366
SOURCE_CONNECTION = "quickbooks"
_EXECUTIVE = frozenset({"owner", "manager"})


# ── access ────────────────────────────────────────────────────────────────────

def authorize(db, user: dict, *needed: str) -> str:
    """Live finance-role check; 403 unless the role holds one of ``needed``."""
    role = _current_role(db, user)
    if not finance_scopes_for_role(role) & set(needed):
        raise HTTPException(status_code=403, detail="Finance scope not authorized")
    return role


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


# ── settings ──────────────────────────────────────────────────────────────────

def load_settings(db, company_id: str) -> dict:
    defaults = {"currency": None, "low_cash_threshold": None,
                "allocation_model": {"cost_pools": []}, "vendor_categories": {},
                "settings_available": True}
    try:
        rows = (db.table(SETTINGS_TABLE).select("*").eq("company_id", company_id)
                .limit(1).execute().data)
    except Exception:
        log.warning("Finance planning settings unavailable")
        return {**defaults, "settings_available": False}
    if not rows:
        return defaults
    row = rows[0]
    if str(row.get("company_id")) != str(company_id):
        return {**defaults, "settings_available": False}
    threshold = row.get("low_cash_threshold")
    return {
        "currency": row.get("currency"),
        "low_cash_threshold": to_decimal(threshold, "threshold", allow_negative=True)
        if threshold not in (None, "") else None,
        "allocation_model": row.get("allocation_model") or {"cost_pools": []},
        "vendor_categories": row.get("vendor_categories") or {},
        "settings_available": True,
    }


async def _resolve_currency(requested: Optional[str], settings: dict, adapter) -> Optional[str]:
    """What the user typed, else the company setting, else QuickBooks' own home currency."""
    return requested or settings.get("currency") or await quickbooks_home_currency(adapter)


async def quickbooks_home_currency(adapter) -> Optional[str]:
    """The home currency QuickBooks reports, or None so the user is still asked."""
    reader = getattr(adapter, "get_home_currency_read_only", None)
    if reader is None:
        return None
    try:
        value = await reader()
    except QuickBooksNotConnected:
        raise
    except Exception:
        log.warning("QuickBooks home currency could not be read")
        return None
    return value if isinstance(value, str) and re.fullmatch(r"[A-Z]{3}", value) else None


def _unavailable(reason: str, **extra) -> dict:
    return advisory_response({"report_status": "unavailable", "exceptions": [reason], **extra},
                             source="connected_data")


def _source_system(adapter) -> str:
    try:
        return adapter.finance_source_system()
    except Exception:
        raise HTTPException(status_code=503, detail="QuickBooks is not connected") from None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: Optional[str] = Field(None, pattern=r"^[A-Z]{3}$")
    low_cash_threshold: Optional[str] = Field(None, max_length=20)
    allocation_model: Optional[dict] = None
    vendor_categories: Optional[dict[str, Literal[CATEGORIES]]] = None  # type: ignore[valid-type]


@router.get("/settings")
async def get_planning_settings(
    response: Response,
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
):
    _no_store(response)
    authorize(db, user, "ar", "ap", "ledger", "pricing")
    settings = load_settings(db, user["company_id"])
    return {**settings, "low_cash_threshold": money(settings["low_cash_threshold"])}


@router.put("/settings")
async def put_planning_settings(
    body: SettingsBody,
    response: Response,
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
):
    _no_store(response)
    role = authorize(db, user, "ledger")
    if role not in _EXECUTIVE:
        raise HTTPException(status_code=403, detail="Only the owner or a manager can change finance settings")
    current = load_settings(db, user["company_id"])
    if not current["settings_available"]:
        raise HTTPException(status_code=503, detail="Finance settings storage unavailable")
    record: dict[str, Any] = {"company_id": user["company_id"], "updated_by": user.get("sub"),
                              "updated_at": _now_iso()}
    fields = body.model_fields_set
    if "currency" in fields:
        record["currency"] = body.currency
    if "low_cash_threshold" in fields:
        try:
            record["low_cash_threshold"] = (
                money(to_decimal(body.low_cash_threshold, "threshold", allow_negative=True))
                if body.low_cash_threshold not in (None, "") else None)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Low-cash threshold must be a number") from exc
    if "allocation_model" in fields:
        try:
            record["allocation_model"] = validate_allocation_model(body.allocation_model)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if "vendor_categories" in fields:
        record["vendor_categories"] = {str(k)[:64]: v for k, v in (body.vendor_categories or {}).items()}
    try:
        db.table(SETTINGS_TABLE).upsert(record, on_conflict="company_id").execute()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Finance settings could not be saved") from exc
    saved = load_settings(db, user["company_id"])
    return {**saved, "low_cash_threshold": money(saved["low_cash_threshold"])}


# ── accounts payable ──────────────────────────────────────────────────────────

async def compute_payables(adapter, *, currency: str, vendor_categories: dict, today: date, detail: bool = False) -> dict:
    source_system = _source_system(adapter)
    bills = await read_source(adapter.get_open_bills_read_only(), source_name="QuickBooks bills")
    credits = await read_source(adapter.get_vendor_credits_read_only(),
                                source_name="QuickBooks vendor credits")
    return build_payables_report(
        bills, credits, as_of=today, currency=currency, source_system=source_system,
        source_observed_at=_now_iso(), vendor_categories=vendor_categories, detail=detail,
    )


@router.get("/ap")
async def accounts_payable(
    response: Response,
    currency: Optional[str] = Query(None, pattern=r"^[A-Z]{3}$"),
    detail: bool = Query(False, description="Also every record behind the totals"),
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """Bills due, duties/freight/broker invoices, aging and the due-this-week list."""
    _no_store(response)
    authorize(db, user, "ap")
    settings = load_settings(db, user["company_id"])
    currency = await _resolve_currency(currency, settings, adapter)
    if not currency:
        return _unavailable("currency_unverified")
    report = await compute_payables(adapter, currency=currency,
                                    vendor_categories=settings["vendor_categories"], today=company_today(db, user["company_id"]),
                                    detail=detail)
    return advisory_response({"report_status": "available_unreconciled", **report},
                             source="connected_data")


# ── cash forecast ─────────────────────────────────────────────────────────────

def _payment_history(payments: list[dict], invoices: list) -> list[dict]:
    due_by_id = {str(row_value(i, "qb_id") or row_value(i, "id")): row_value(i, "due_date")
                 for i in invoices}
    history = []
    for payment in payments:
        for invoice_id in payment.get("invoice_ids") or []:
            due = due_by_id.get(str(invoice_id))
            if due is not None:
                history.append({"customer_id": payment.get("customer_id"),
                                "invoice_due_date": due, "paid_date": payment.get("paid_date")})
    return history


async def compute_cash_forecast(adapter, *, currency: str, threshold: Optional[Decimal],
                                today: date, detail: bool = False) -> dict:
    from app.connectors.unified_adapter import read_open_invoices, side_by_side

    source_system = _source_system(adapter)
    since = today - timedelta(days=PAYMENT_HISTORY_DAYS)

    async def orders():
        try:
            return await adapter.get_open_purchase_orders_read_only()
        except Exception:
            log.warning("Open purchase orders unavailable for cash forecast")
            return None  # Reported as an exception, never as zero.
    banks, invoices, payments, bills, purchase_orders = await side_by_side(
        adapter,
        lambda: read_source(adapter.get_bank_balances_read_only(), source_name="QuickBooks bank accounts"),
        lambda: read_source(read_open_invoices(adapter, today), source_name="QuickBooks invoices"),
        lambda: read_source(adapter.get_customer_payments_read_only(since, today),
                            source_name="QuickBooks customer payments"),
        lambda: read_source(adapter.get_open_bills_read_only(), source_name="QuickBooks bills"),
        orders)
    # How late each customer pays needs the due dates of the invoices they paid.
    if getattr(type(adapter), "get_invoices_for_payments", None) is not None:
        paid = {str(i) for p in payments for i in p.get("invoice_ids") or []}
        invoices = await read_source(adapter.get_invoices_for_payments(paid, invoices, since, today),
                                     source_name="QuickBooks invoices")
    return build_cash_forecast(
        as_of=today, currency=currency, source_system=source_system,
        source_observed_at=_now_iso(), bank_accounts=banks,
        open_invoices=[i for i in invoices if (row_value(i, "balance") or 0) > 0],
        payment_history=_payment_history(payments, invoices), open_bills=bills,
        open_purchase_orders=purchase_orders, low_cash_threshold=threshold, detail=detail,
    )


def store_cash_alert(db, company_id: str, forecast: dict) -> bool:
    """Keep the latest alert summary for the morning briefing (internal only)."""
    payload = {
        "generated_at": _now_iso(), "as_of": forecast["as_of"], "currency": forecast["currency"],
        "source_system": forecast["source_system"], "alert": forecast.get("alert"),
        "lowest_week": forecast.get("lowest_week"), "forecast_status": forecast["forecast_status"],
    }
    try:
        db.table("report_snapshots").upsert({
            "company_id": company_id, "report_type": CASH_ALERT_REPORT_TYPE,
            "payload": payload, "generated_at": payload["generated_at"], "generated_by": "finance_planning",
        }, on_conflict="company_id,report_type").execute()
        return True
    except Exception:
        log.warning("Cash forecast alert could not be stored")
        return False


@router.get("/cash-forecast")
async def cash_forecast(
    response: Response,
    currency: Optional[str] = Query(None, pattern=r"^[A-Z]{3}$"),
    detail: bool = Query(False, description="Also every record behind the totals"),
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """13-week cash forecast with a low-cash alert against the company threshold."""
    _no_store(response)
    authorize(db, user, "ledger")
    settings = load_settings(db, user["company_id"])
    currency = await _resolve_currency(currency, settings, adapter)
    if not currency:
        return _unavailable("currency_unverified")
    forecast = await compute_cash_forecast(adapter, currency=currency,
                                           threshold=settings["low_cash_threshold"], today=company_today(db, user["company_id"]),
                                           detail=detail)
    # Opening a figure is not a new forecast: only the page itself keeps one for the briefing.
    forecast["alert_stored_for_briefing"] = False if detail else store_cash_alert(db, user["company_id"], forecast)
    return advisory_response({"report_status": forecast["forecast_status"], **forecast},
                             source="connected_data")


# ── margins and brand P&L ─────────────────────────────────────────────────────

def _period(start: date, end: date, today: date) -> None:
    if end < start or end > today or (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise HTTPException(status_code=422, detail="Choose a past period of at most one year")


async def compute_margins(adapter, db, company_id: str, *, dimension: str, start: date, end: date,
                          currency: str, within: Optional[dict[str, str]] = None) -> dict:
    source_system = _source_system(adapter)
    invoices = await read_source(adapter.get_invoices_between(start, end), source_name="QuickBooks invoices")
    memos = await read_source(adapter.get_credit_memos_read_only(start, end),
                              source_name="QuickBooks credit memos")
    items = await read_source(adapter.get_item_costs_read_only(), source_name="QuickBooks items")
    customers = await read_source(adapter.get_all_customers(), source_name="QuickBooks customers")
    try:  # Company brand corrections from the sales report, when present.
        from app.api.insights.sales_report import _load_brand_overrides
        overrides, _ = _load_brand_overrides(db, company_id)
    except Exception:
        overrides = {}
    for item_id, brand in overrides.items():
        if item_id in items and brand:
            items[item_id] = {**items[item_id], "brand": brand}
    credit = None
    if dimension == "rep" or "rep" in (within or {}):
        try:
            credit = await run_in_threadpool(load_rep_credit, db, company_id)
        except Exception as exc:
            raise HTTPException(503, "Sales rep assignments could not be read; nothing was calculated") from exc
    customer_map = {
        str(row_value(c, "qb_id") or row_value(c, "id")): {
            "name": row_value(c, "name"), "territory": row_value(c, "state"), "rep": None,
        } for c in customers
    }
    foreign = [m for m in memos if m.get("currency") and m.get("currency") != currency]
    memos = [m for m in memos if m not in foreign]
    report = build_margin_report(
        invoices, memos, items=items, customers=customer_map, dimension=dimension,
        start=start, end=end, currency=currency, source_system=source_system,
        source_observed_at=_now_iso(), credit=credit, within=within,
    )
    if foreign:
        report["exceptions"].append("foreign_currency_credit_memos_excluded")
    return report


def _public(report: dict) -> dict:
    return {k: v for k, v in report.items() if not k.startswith("_")}


@router.get("/margins")
async def margins(
    response: Response,
    start: date = Query(...),
    end: date = Query(...),
    dimension: Literal["brand", "sku", "account", "rep", "territory"] = Query("brand"),
    within: list[str] = Query(default=[], max_length=len(DIMENSIONS), description="Only these groups: dimension:key"),
    currency: Optional[str] = Query(None, pattern=r"^[A-Z]{3}$"),
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """Gross margin by brand, SKU, account, rep or territory, net of credits and returns."""
    _no_store(response)
    authorize(db, user, "ledger", "pricing")
    _period(start, end, date.today())
    only = dict(part.partition(":")[::2] for part in within)
    if any(":" not in part or part.endswith(":") and part != "sku:" for part in within) or len(only) != len(within) or not set(only) <= set(DIMENSIONS) or any(len(k) > 200 for k in only.values()):
        raise HTTPException(422, "Choose each group once")
    settings = load_settings(db, user["company_id"])
    currency = await _resolve_currency(currency, settings, adapter)
    if not currency:
        return _unavailable("currency_unverified")
    assert dimension in DIMENSIONS
    report = await compute_margins(adapter, db, user["company_id"], dimension=dimension,
                                   start=start, end=end, currency=currency, within=only)
    return advisory_response({"report_status": "available_unreconciled", **_public(report)},
                             source="connected_data")


@router.get("/brand-pnl")
async def brand_pnl(
    response: Response,
    start: date = Query(...),
    end: date = Query(...),
    currency: Optional[str] = Query(None, pattern=r"^[A-Z]{3}$"),
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """True profit per brand after the company's explained cost allocation model."""
    _no_store(response)
    authorize(db, user, "ledger")
    _period(start, end, date.today())
    settings = load_settings(db, user["company_id"])
    currency = await _resolve_currency(currency, settings, adapter)
    if not currency:
        return _unavailable("currency_unverified")
    report = await compute_margins(adapter, db, user["company_id"], dimension="brand",
                                   start=start, end=end, currency=currency)
    try:
        pnl = build_brand_pnl(report, settings["allocation_model"])
    except ValueError:
        pnl = build_brand_pnl(report, None)
        pnl["exceptions"].append("allocation_model_invalid_ignored")
    return advisory_response({"report_status": "available_unreconciled", **pnl},
                             source="connected_data")


# ── accounts receivable collections ───────────────────────────────────────────

async def compute_collections(adapter, *, tenant_id: str, currency: str, today: date) -> dict:
    from app.connectors.unified_adapter import read_open_invoices, side_by_side

    source_system = _source_system(adapter)
    customers, invoices = await side_by_side(
        adapter,
        lambda: read_source(adapter.get_all_customers(), source_name="QuickBooks customers"),
        lambda: read_source(read_open_invoices(adapter, today), source_name="QuickBooks invoices"))
    observed = datetime.now(timezone.utc)

    def age(rows: list[dict]) -> dict:
        return age_invoice_balances(
            rows, as_of=today, tenant_id=tenant_id, source_connection_id=SOURCE_CONNECTION,
            source_as_of=today, source_observed_at=observed, evaluated_at=datetime.now(timezone.utc),
            source_complete=True, covers_all_open_invoices=True, currency_verified=True,
            currency=currency,
        )

    rows, skipped, foreign = [], 0, 0
    printed: dict[str, Any] = {}
    seen: set[str] = set()
    for inv in invoices:
        source_id = str(row_value(inv, "qb_id") or row_value(inv, "id") or "")
        invoice_currency = row_value(inv, "currency")
        if invoice_currency and invoice_currency != currency:
            foreign += 1  # No exchange rate: never age a foreign balance as home currency.
            continue
        row = {
            "tenant_id": tenant_id, "source_connection_id": SOURCE_CONNECTION,
            "source_invoice_id": source_id, "source_ref": f"quickbooks:invoice:{source_id}",
            "customer_id": str(row_value(inv, "customer_id") or ""), "date": row_value(inv, "date"),
            "due_date": row_value(inv, "due_date"), "total": row_value(inv, "total"),
            "balance": row_value(inv, "balance"), "status": row_value(inv, "status"),
            "currency": currency,
        }
        try:
            if source_id in seen:
                raise ValueError("duplicate")
            age([row])
        except (ValueError, TypeError):
            skipped += 1
            continue
        seen.add(source_id)
        printed[source_id] = row_value(inv, "number")
        rows.append(row)
    aging = age(rows)
    names = {str(row_value(c, "qb_id")): str(row_value(c, "name") or "") for c in customers}
    emails = {str(row_value(c, "qb_id")): row_value(c, "email") for c in customers}
    result = prioritize_ar_collections(aging, tenant_id=tenant_id, as_of=today, customer_names=names)
    overdue_counts: dict[str, int] = {}
    for c in aging.get("contributions") or []:
        if c["bucket"] not in ("current", "unaged"):
            overdue_counts[c["customer_id"]] = overdue_counts.get(c["customer_id"], 0) + 1
    # QuickBooks' own customer balance already takes off unused credits and
    # payments, so it can be lower than the overdue invoices.
    written = {str(row_value(i, "customer_id") or ""): row_value(i, "customer_name") for i in invoices}
    by_id = {r["source_invoice_id"]: r for r in rows}

    def open_invoice(part: dict) -> dict:
        row, customer = by_id[part["source_invoice_id"]], part["customer_id"]
        issued, due = to_date(row["date"], "date"), to_date(row["due_date"], "due date")
        return {"id": part["source_invoice_id"], "number": clean_text(printed.get(part["source_invoice_id"]), 40) or None,
                "customer_id": customer, "customer_name": clean_text(names.get(customer) or written.get(customer)) or customer,
                "date": issued.isoformat() if issued else None, "due_date": due.isoformat() if due else None,
                "total": money(Decimal(str(row["total"]))), "balance": money(part["balance"]), "bucket": part["bucket"],
                "days_late": max((today - due).days, 0) if due else 0}
    open_invoices = [open_invoice(c) for c in aging.get("contributions") or []]
    net_balances = {str(row_value(c, "qb_id")): row_value(c, "balance") for c in customers}
    return {"result": result, "buckets": aging.get("buckets"), "emails": emails, "overdue_counts": overdue_counts, "net_balances": net_balances,
            "open_invoices": open_invoices, "skipped": skipped, "foreign": foreign, "source_system": source_system}


def _serialize_priority(row: dict) -> dict:
    out = {}
    for key, value in row.items():
        out[key] = money(value) if isinstance(value, Decimal) and key != "credit_utilization_pct" else (
            str(value) if isinstance(value, Decimal) else value)
    return out


@router.get("/ar/collections")
async def ar_collections(
    response: Response,
    currency: Optional[str] = Query(None, pattern=r"^[A-Z]{3}$"),
    detail: bool = Query(False, description="Also every record behind the totals"),
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """Who to contact first about overdue money (read-only)."""
    _no_store(response)
    authorize(db, user, "ar")
    settings = load_settings(db, user["company_id"])
    currency = await _resolve_currency(currency, settings, adapter)
    if not currency:
        return _unavailable("currency_unverified")
    data = await compute_collections(adapter, tenant_id=user["company_id"], currency=currency,
                                     today=company_today(db, user["company_id"]))
    result = data["result"]
    return advisory_response({
        "report_status": result["status"], "as_of": result["as_of"], "currency": currency,
        "source_system": data["source_system"], "accounting_reconciled": False,
        "totals": {k: money(v) for k, v in (result["totals"] or {}).items()} or None,
        "priorities": [_serialize_priority(r) for r in result["priorities"]],
        **({"invoices": data["open_invoices"]} if detail else {}),
        "invoice_rows_skipped": data["skipped"],
        "foreign_currency_invoices_excluded": data["foreign"],
        "exceptions": result["exceptions"] + (["invoice_rows_skipped"] if data["skipped"] else [])
        + (["foreign_currency_invoices_excluded"] if data["foreign"] else []),
        "reminder_drafts_enabled": get_settings().finance_collection_reminder_drafts_enabled,
    }, source="connected_data")


class ReminderDraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["en", "es"] = "en"
    currency: Optional[str] = Field(None, pattern=r"^[A-Z]{3}$")
    customer_ids: Optional[list[str]] = Field(None, max_length=200)


def _pending_reminder_customers(db, company_id: str) -> set[str]:
    rows = (db.table("drafts").select("content").eq("company_id", company_id)
            .eq("action_type", REMINDER_ACTION_TYPE).eq("status", "pending").execute().data) or []
    return {str((r.get("content") or {}).get("customer_id")) for r in rows if isinstance(r, dict)}


@router.post("/ar/reminder-drafts")
async def create_reminder_drafts(
    body: ReminderDraftBody,
    response: Response,
    user: dict = Depends(require_permission("view_finance_workspace")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """Draft EN/ES payment reminders into the approval queue. Never sends."""
    _no_store(response)
    if not get_settings().finance_collection_reminder_drafts_enabled:
        raise HTTPException(status_code=404, detail="Collection reminder drafts are not enabled")
    authorize(db, user, "ar")
    assert body.language in LANGUAGES
    settings = load_settings(db, user["company_id"])
    currency = await _resolve_currency(body.currency, settings, adapter)
    if not currency:
        raise HTTPException(status_code=422, detail="Confirm the currency before drafting reminders")
    data = await compute_collections(adapter, tenant_id=user["company_id"], currency=currency,
                                     today=company_today(db, user["company_id"]))
    try:
        already = _pending_reminder_customers(db, user["company_id"])
        company_rows = (db.table("companies").select("name").eq("id", user["company_id"])
                        .limit(1).execute().data) or []
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Approval queue unavailable; no drafts created") from exc
    company_name = (company_rows[0].get("name") if company_rows else "") or ""
    wanted = set(body.customer_ids) if body.customer_ids else None

    from app.actions.engine import ActionEngine
    engine = ActionEngine(db)
    created, skipped = [], []
    for row in data["result"]["priorities"]:
        cid = str(row["customer_id"])
        if wanted is not None and cid not in wanted:
            continue
        ok, reason = eligible_for_reminder(row)
        net = data["net_balances"].get(cid)
        if ok and (net is None or Decimal(str(net)) < row["collectible_overdue_amount"]):
            # Asking for the full amount would ignore a credit or payment the
            # customer already has. A person should apply it in QuickBooks first.
            ok, reason = False, "unused_credit_or_payment" if net is not None else "balance_not_reported"
        if ok and cid in already:
            ok, reason = False, "reminder_already_pending"
        if not ok:
            skipped.append({"customer_id": cid, "reason": reason})
            continue
        content = draft_reminder(
            row, language=body.language, currency=currency, company_name=company_name,
            customer_email=data["emails"].get(cid), overdue_invoice_count=data["overdue_counts"].get(cid, 0),
            source_system=data["source_system"], as_of=data["result"]["as_of"],
        )
        outcome = await engine.process(REMINDER_ACTION_TYPE, content, user["company_id"], user["sub"])
        created.append({"customer_id": cid, "draft_id": outcome.get("draft_id"),
                        "status": outcome.get("status"), "recipient_missing": content["recipient_missing"]})
    return {"created": created, "skipped": skipped, "sent": 0,
            "note": "Drafts wait in the approval queue. Nothing was sent."}


# ── briefing hook ─────────────────────────────────────────────────────────────

def read_cash_alert(db, company_id: str, *, max_age: timedelta = timedelta(hours=36)) -> Optional[dict]:
    """Latest stored cash alert if fresh, else None. Never raises."""
    try:
        rows = (db.table("report_snapshots").select("payload,generated_at")
                .eq("company_id", company_id).eq("report_type", CASH_ALERT_REPORT_TYPE)
                .limit(1).execute().data) or []
        if not rows:
            return None
        payload = rows[0].get("payload") or {}
        generated = datetime.fromisoformat(str(rows[0].get("generated_at")).replace("Z", "+00:00"))
        if generated.tzinfo is None or datetime.now(timezone.utc) - generated > max_age:
            return None
        return payload.get("alert") and {**payload["alert"], "source_system": payload.get("source_system"),
                                         "as_of": payload.get("as_of"), "currency": payload.get("currency"),
                                         "generated_at": generated.isoformat()}
    except Exception:
        return None
