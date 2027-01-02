"""The figures on the Home of an owner, a sales rep and the finance team.

Nothing is calculated in a new way: each figure uses the same code as the
report it links to, so Home cannot disagree with it. Every endpoint checks its
own permission, so a screen that asks for too much gets a refusal, not data.

Read-only. A source that cannot be read is an error, never a zero.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api import finance_planning as planning
from app.api.accounts import _field, _order_row, filter_billable_invoices
from app.api.deps import get_adapter, get_db
from app.api.sales_ops._shared import db_rows, is_rep_scoped, load_sales_lines
from app.auth.rbac import require_permission
from app.services.entitlements import require_entitlement
from app.config import get_settings
from app.connectors.errors import QuickBooksNotConnected
from app.intelligence.day_plan import month_pace, payments
from app.intelligence.home_figures import customer_figures, goal_pace, month_figures, month_goal
from app.intelligence.net_sales import EXCLUDED, detailed_sales, read_sales_documents
from app.intelligence.sales_report import prior_period
from app.leadership import goals as goal_store
from app.utils.company_date import company_today
from app.utils.encryption import decrypt, encrypt

log = logging.getLogger(__name__)
router = APIRouter()
CACHE_SECONDS = 300
LAST_SECONDS = 3 * 86400  # long enough for Monday morning to show Friday's answer
TOP = 3
_FINANCE = [Depends(require_entitlement("finance_workspace"))]


# ── small cache (fail-open: an outage only costs speed) ───────────────────────

def _redis():
    from app.api.insights.sales_report import _redis as shared
    return shared()


def _secret() -> str:
    return get_settings().secret_key


async def _cached(what: str, *scope: str, today: date, last: bool, build: Callable[[], Awaitable[dict]]) -> dict:
    """``scope`` must hold everything the answer depends on, the company first.

    Call it only after the permission checks: it never checks who is asking.

    ``last`` returns the newest earlier answer of this month without reading
    QuickBooks, so a page can show it, dated, while the new one is read. It is
    kept encrypted for three days and only for exactly the same scope.
    """
    owner = hashlib.sha256("\x1f".join(scope).encode("utf-8")).hexdigest()
    key = f"lionbi:home:v1:{what}:{owner}:{today.isoformat()}"
    last_key = f"lionbi:home:last:v1:{what}:{owner}:{today:%Y-%m}"
    if last:
        try:
            raw = _redis().get(last_key)
            if raw:
                return json.loads(decrypt(raw, _secret()))
        except Exception:
            log.warning("Earlier Home answer unavailable")
        raise HTTPException(404, "No earlier answer")
    try:
        raw = _redis().get(key)
        if raw:
            return json.loads(raw)
    except Exception:
        log.warning("Home cache read unavailable")
    result = {**await build(), "read_at": datetime.now(timezone.utc).isoformat()}
    try:
        packed = json.dumps(result, separators=(",", ":"))
        _redis().setex(key, CACHE_SECONDS, packed)
        _redis().setex(last_key, LAST_SECONDS, encrypt(packed, _secret()))
    except Exception:
        log.warning("Home cache write unavailable")
    return result


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


def viewer_today(today: date | None = Query(None)) -> date | None:
    """The viewer's own date, so the month does not turn over early in the evening."""
    if today is not None and abs((today - date.today()).days) > 1:
        raise HTTPException(422, "Today's date does not match the server")
    return today


def chosen_period(start: date | None = Query(None), end: date | None = Query(None)) -> tuple[date, date] | None:
    """The period picked on Home; None means this month so far."""
    if start is None and end is None:
        return None
    if start is None or end is None or end < start or (end - start).days + 1 > 366:
        raise HTTPException(422, "Choose a period of at most one year")
    return start, end


def _past(period: tuple[date, date] | None, today: date) -> tuple[date, date]:
    if not period:
        return today.replace(day=1), today
    # The viewer's calendar can be a day ahead of the company's around midnight.
    if period[1] > today + timedelta(days=1) or period[0] > today:
        raise HTTPException(422, "Sales can only be shown up to today")
    return period[0], min(period[1], today)


# ── sales ─────────────────────────────────────────────────────────────────────

@router.get("/sales")
async def company_sales(
    response: Response, today: date | None = Depends(viewer_today), last: bool = Query(False),
    period: tuple[date, date] | None = Depends(chosen_period),
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """Sales of this month or a past period, the same dates last year and the biggest changes.

    The goal is about now, so it comes only with this month.
    """
    _private(response)
    company_id = user["company_id"]
    today = today or company_today(db, company_id)
    start, end = _past(period, today)
    try:
        goal, goal_status = month_goal(goal_store.list_goals(db, company_id), today), "observed"
    except goal_store.GoalStoreUnavailable:
        goal, goal_status = None, "unavailable"
    if period:
        goal = None

    async def build() -> dict:
        prior = prior_period(start, end)
        first = min(start, goal["start"]) if goal else start
        try:
            inputs = await adapter.get_sales_report_inputs(current=(first, end), prior=prior)
            current = detailed_sales(inputs["current_invoices"], inputs["current_receipts"], inputs["current_credits"])
            earlier = detailed_sales(inputs["prior_invoices"], inputs["prior_receipts"], inputs["prior_credits"])
        except QuickBooksNotConnected:
            raise
        except Exception as exc:
            log.warning("Home sales read failed")
            raise HTTPException(503, "Sales could not be read; nothing was calculated") from exc
        return {**month_figures(current, earlier, start=start, end=end, prior=prior),
                "goal": goal_pace(goal, current, today=today) if goal else None}

    stamp = json.dumps(goal, default=str, sort_keys=True) if goal else ""
    return {**await _cached("sales", company_id, stamp, *(d.isoformat() for d in period or ()), today=today, last=last, build=build), "goal_status": goal_status}


@router.get("/my-customers")
async def my_customers(
    response: Response, today: date | None = Depends(viewer_today), last: bool = Query(False),
    user: dict = Depends(require_permission("view_own_accounts")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """A rep's own customers: sales this month, who ordered and who is late to reorder."""
    _private(response)
    if not is_rep_scoped(user) or not user.get("sub"):
        raise HTTPException(403, "This view is for sales reps")
    company_id, me = user["company_id"], str(user["sub"])
    today = today or company_today(db, company_id)
    # Read before the cache, so a customer given to someone else disappears at once.
    assigned = sorted({str(r["qb_customer_id"]) for r in db_rows(
        lambda: db.table("accounts").select("qb_customer_id,assigned_rep_id")
        .eq("company_id", company_id).eq("assigned_rep_id", me).execute(), "Your customers")
        if r.get("qb_customer_id")})
    if not assigned:
        return {"state": "no_customers", "read_at": datetime.now(timezone.utc).isoformat()}

    async def build() -> dict:
        start = today.replace(day=1)
        prior = prior_period(start, today)
        # One day earlier than the month: a year back must include all of last year's dates.
        lines, _ = await load_sales_lines(adapter, db, user, start - timedelta(days=1), today, net=True)
        return {"state": "observed", **customer_figures(
            lines, set(assigned), start=start, end=today, prior=prior)}

    figures = await _cached("my-customers:2", company_id, me, *assigned, today=today, last=last, build=build)
    # Outside the cache: a goal the manager just changed shows at once.
    try:
        saved = (db.table("field_settings").select("data").eq("company_id", company_id)
                 .eq("kind", "goal").eq("ref", me).limit(1).execute().data or [])
        pace, status = month_pace(saved[0]["data"] if saved else None, figures, today), "observed"
    except Exception:
        log.warning("Rep goal read failed")
        pace, status = None, "unavailable"
    return {**figures, "pace": pace, "pace_status": status}


@router.get("/my-payments")
async def my_payments(
    response: Response, today: date | None = Depends(viewer_today), last: bool = Query(False),
    user: dict = Depends(require_permission("view_own_accounts")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """How many of a rep's customers fall past due within a week. A number, never names or amounts."""
    _private(response)
    if not is_rep_scoped(user) or not user.get("sub"):
        raise HTTPException(403, "This view is for sales reps")
    company_id, me = user["company_id"], str(user["sub"])
    today = today or company_today(db, company_id)
    assigned = sorted({str(r["qb_customer_id"]) for r in db_rows(
        lambda: db.table("accounts").select("qb_customer_id,assigned_rep_id")
        .eq("company_id", company_id).eq("assigned_rep_id", me).execute(), "Your customers")
        if r.get("qb_customer_id")})

    async def build() -> dict:
        try:
            rows = filter_billable_invoices([dict(_order_row(i), customer=str(_field(i, "customer_id")))
                                             for i in await adapter.get_open_invoice_summaries()
                                             if str(_field(i, "customer_id")) in assigned])
        except QuickBooksNotConnected:
            raise
        except Exception as exc:
            log.warning("Home open invoice read failed")
            raise HTTPException(503, "Unpaid invoices could not be read") from exc
        found = [payments([r for r in rows if r["customer"] == key], today) for key in assigned]
        return {"due_soon": sum(1 for f in found if f["due_soon"]), "past_due": sum(1 for f in found if f["past_due"])}

    return await _cached("my-payments", company_id, me, *assigned, today=today, last=last, build=build)


# ── money ─────────────────────────────────────────────────────────────────────

class _CurrencyNeeded(Exception):
    """Neither the company nor QuickBooks says which currency; never cached."""


async def _finance(what: str, response: Response, user: dict, db, adapter, scopes: tuple[str, ...],
                   build: Callable[[str, dict, date], Awaitable[dict]], last: bool,
                   period: tuple[date, date] | None = None) -> dict:
    _private(response)
    planning.authorize(db, user, *scopes)
    settings = planning.load_settings(db, user["company_id"])
    if not settings["settings_available"]:
        raise HTTPException(503, "Finance settings could not be read")
    today = company_today(db, user["company_id"])  # the same day Finance Planning uses
    stamp = json.dumps(settings, default=str, sort_keys=True)

    async def answer() -> dict:
        currency = await planning._resolve_currency(None, settings, adapter)
        if not currency:
            raise _CurrencyNeeded
        return {"state": "observed", "currency": currency, **await build(currency, settings, today)}
    try:
        return await _cached(what, user["company_id"], stamp, *(d.isoformat() for d in period or ()), today=today, last=last, build=answer)
    except _CurrencyNeeded:
        return {"state": "currency_needed", "read_at": datetime.now(timezone.utc).isoformat()}


def _cents(value: Any) -> str:
    return planning.money(Decimal(str(value))) or "0.00"


@router.get("/receivables", dependencies=_FINANCE)
async def receivables(
    response: Response, last: bool = Query(False), user: dict = Depends(require_permission("view_finance_workspace")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """What customers owe past the due date, and whom to contact first."""
    async def build(currency: str, _settings: dict, today: date) -> dict:
        data = await planning.compute_collections(
            adapter, tenant_id=user["company_id"], currency=currency, today=today)
        result, buckets = data["result"], data["buckets"]
        if result["totals"] is None or buckets is None:
            raise HTTPException(503, "Customer invoices could not be read")
        late = [r for r in result["priorities"] if r["collectible_overdue_amount"] > 0]

        def credit_to_apply(row: dict) -> bool:
            net = data["net_balances"].get(str(row["customer_id"]))
            return net is not None and Decimal(str(net)) < row["collectible_overdue_amount"]
        return {
            "past_due": _cents(result["totals"]["total_overdue"]),
            "over_60": _cents(sum((buckets[b] for b in ("days_61_90", "days_91_plus")), Decimal("0"))),
            "buckets": {b: _cents(buckets[b]) for b in ("days_1_30", "days_31_60", "days_61_90", "days_91_plus")},
            "customers_late": len(late),
            "first": [{"customer_id": str(r["customer_id"]), "name": r["customer_name"],
                       "past_due": _cents(r["collectible_overdue_amount"]),
                       "over_60": _cents(r["severe_overdue_amount"]),
                       "invoices": data["overdue_counts"].get(str(r["customer_id"]), 0),
                       "credit_to_apply": credit_to_apply(r)} for r in late[:TOP]],
            # Counted, never hidden: these invoices are not in the figures above.
            "left_out": data["skipped"] + data["foreign"],
        }
    return await _finance("receivables", response, user, db, adapter, ("ar",), build, last)


@router.get("/payables", dependencies=_FINANCE)
async def payables(
    response: Response, last: bool = Query(False), user: dict = Depends(require_permission("view_finance_workspace")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """Bills due in the next 7 days and bills already late."""
    async def build(currency: str, settings: dict, today: date) -> dict:
        report = await planning.compute_payables(
            adapter, currency=currency, vendor_categories=settings["vendor_categories"], today=today)

        def short(row: dict) -> dict:
            return {"bill_id": row["source_bill_id"], "name": row["vendor_name"], "due_date": row["due_date"],
                    "balance": row["balance"], "days_late": row["days_overdue"]}
        return {
            "due_this_week": report["due_this_week_total"], "due_this_week_count": len(report["due_this_week"]),
            "late": report["overdue_total"], "late_count": len(report["overdue"]),
            "first": [short(r) for r in [*report["overdue"], *report["due_this_week"]][:TOP]],
            "left_out": len(report["skipped"]) + len(report["foreign_currency_excluded"]),
        }
    return await _finance("payables", response, user, db, adapter, ("ap",), build, last)


@router.get("/cash", dependencies=_FINANCE)
async def cash(
    response: Response, last: bool = Query(False), user: dict = Depends(require_permission("view_finance_workspace")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """Cash in the bank now and the lowest point of the 13-week forecast."""
    async def build(currency: str, settings: dict, today: date) -> dict:
        forecast = await planning.compute_cash_forecast(
            adapter, currency=currency, threshold=settings["low_cash_threshold"], today=today)
        lowest = forecast["lowest_week"]
        if forecast["opening_cash"] is None or lowest is None:
            raise HTTPException(503, "No bank balance could be read")
        week = forecast["weeks"][lowest["week"] - 1]
        return {
            "in_bank": forecast["opening_cash"], "lowest": lowest["closing"],
            "lowest_week_start": week["week_start"], "weeks": len(forecast["weeks"]),
            "threshold": forecast["low_cash_threshold"], "below_threshold": forecast["alert"] is not None,
            "doubtful_left_out": forecast["doubtful_total"],
            "partial": forecast["forecast_status"] == "partial",
            "orders_missing": "purchase_orders_not_read" in forecast["exceptions"],
        }
    return await _finance("cash", response, user, db, adapter, ("ledger",), build, last)


@router.get("/margin", dependencies=_FINANCE)
async def margin(
    response: Response, last: bool = Query(False), period: tuple[date, date] | None = Depends(chosen_period), user: dict = Depends(require_permission("view_finance_workspace")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """Gross margin of this month or a past period, and how much of sales has a known product cost."""
    async def build(currency: str, _settings: dict, today: date) -> dict:
        first, final = _past(period, today)
        totals = (await planning.compute_margins(
            adapter, db, user["company_id"], dimension="brand", start=first, end=final,
            currency=currency))["totals"]
        return {"margin_pct": totals["gross_margin_pct"], "cost_coverage_pct": totals["cost_coverage_pct"]}
    return await _finance("margin", response, user, db, adapter, ("ledger", "pricing"), build, last, period)


@router.get("/ahead", dependencies=_FINANCE)
async def ahead(
    response: Response, period: tuple[date, date] | None = Depends(chosen_period),
    last: bool = Query(False), user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter), db=Depends(get_db),
):
    """A month that has not happened yet: its goal, last year's sales, and the money due in it.

    Nothing here is a forecast of sales. Only open invoices and bills that
    already exist are counted, on their due date.
    """
    if period is None or (period[1] - period[0]).days + 1 > 92:
        raise HTTPException(422, "Choose a coming period of at most three months")
    start, end = period
    if start <= company_today(db, user["company_id"]):
        raise HTTPException(422, "This view is for a period that has not started")
    try:
        goals = goal_store.list_goals(db, user["company_id"])
        # One that starts later in the month counts too.
        goal, goal_status = month_goal(goals, start) or month_goal(goals, end), "observed"
    except goal_store.GoalStoreUnavailable:
        goal, goal_status = None, "unavailable"

    async def build(currency: str, settings: dict, today: date) -> dict:
        from app.connectors.unified_adapter import read_open_invoices
        prior = prior_period(start, end)
        try:
            before = await read_sales_documents(adapter, *prior)
            invoices = await read_open_invoices(adapter, today)
        except QuickBooksNotConnected:
            raise
        except Exception as exc:
            log.warning("Home coming month read failed")
            raise HTTPException(503, "QuickBooks could not be read; nothing was calculated") from exc
        coming, count, left_out = Decimal("0"), 0, 0
        for invoice in invoices:
            if str(_field(invoice, "status") or "").strip().casefold() in EXCLUDED:
                continue
            due, balance = _field(invoice, "due_date"), _field(invoice, "balance")
            if balance is None or due is None or (_field(invoice, "currency") or currency) != currency:
                left_out += 1
                continue
            try:
                balance = Decimal(str(balance))
                due = due if isinstance(due, date) else date.fromisoformat(str(due)[:10])
            except (ValueError, ArithmeticError):
                left_out += 1
                continue
            if balance > 0 and start <= due <= end:
                coming, count = coming + balance, count + 1
        # The same calculation as "due this week", over these dates instead.
        bills = planning.build_payables_report(
            await planning.read_source(adapter.get_open_bills_read_only(), source_name="QuickBooks bills"), [],
            as_of=start, due_soon_days=(end - start).days + 1, currency=currency,
            source_system=planning._source_system(adapter), source_observed_at=planning._now_iso(),
            vendor_categories=settings["vendor_categories"])
        return {
            "start": start.isoformat(), "end": end.isoformat(),
            "source_system": bills["source_system"], "accounting_reconciled": False,
            "last_year": _cents(sum((d.amount for d in before), Decimal("0"))),
            "last_year_start": prior[0].isoformat(), "last_year_end": prior[1].isoformat(),
            "customers_due": _cents(coming), "customers_due_count": count,
            "bills_due": bills["due_this_week_total"], "bills_due_count": len(bills["due_this_week"]),
            "left_out": left_out + len(bills["skipped"]) + len(bills["foreign_currency_excluded"]),
        }
    result = await _finance("ahead", response, user, db, adapter, ("ar", "ap"), build, last, period)
    return {**result, "goal_status": goal_status, "goal": {
        "title": goal["title"], "target": planning.money(Decimal(goal["target"])), "currency": goal["currency"],
        "start": goal["start"].isoformat(), "end": goal["end"].isoformat()} if goal else None}
