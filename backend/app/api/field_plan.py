"""Plan my day and rep goals. A rep plans with their own customers only.

Nothing here writes to QuickBooks, sends a message or calls an AI model.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal
import logging
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api import field_sales as field
from app.api.accounts import _field, _order_row, filter_billable_invoices
from app.api.deps import get_adapter, get_db
from app.intelligence import day_plan, prospecting
from app.utils.audit import write_audit_event
from app.utils.company_date import company_today

log = logging.getLogger(__name__)
router = APIRouter()
NOTES_DAYS = 180
MAX_STOPS = 25


def rep_only(ctx=Depends(field.access)):
    if ctx[2] != "sales_rep":
        raise HTTPException(403, "Only a sales representative plans a day")
    return ctx


def _mine(ctx) -> set[str]:
    return {key for key, rep in ctx[7].items() if rep == ctx[1]}


def _today(db, company: str, asked: date | None) -> date:
    """The rep's own date, so an evening plan is not saved for tomorrow."""
    today = company_today(db, company)
    if asked is None:
        return today
    if abs((asked - today).days) > 1:
        raise HTTPException(422, "Today's date does not match the server")
    return asked


async def _sites(db, ctx, keys: set[str], today: date) -> dict[str, dict]:
    """Location and license type of each linked customer. Unknown stays unknown."""
    links = {k: v for k, v in ctx[4].get("license", {}).items() if k in keys and v.get("permit")
             and re.fullmatch(r"[A-Za-z0-9-]{1,40}", str(v["permit"]))}
    found = {}
    ny = sorted({v["permit"] for v in links.values() if v.get("license_state", "NY") == "NY"})
    for start in range(0, len(ny), 40):
        try:
            rows = await field.licenses("licensepermitid in (" + ",".join(f"'{p}'" for p in ny[start:start + 40]) + ")")
        except HTTPException:
            break
        found.update({("NY", s["permit"]): s for row in rows if (s := prospecting.ny_site(row, today))})
    nj = sorted({v["permit"] for v in links.values() if v.get("license_state") == "NJ"})
    if nj:
        try:
            stamp, _ = field._nj_snapshot(db, today)
            for start in range(0, len(nj) if stamp else 0, 40):
                rows = (db.table("field_nj_licenses").select("*").eq("source_date", stamp)
                        .in_("permit", nj[start:start + 40]).execute().data or [])
                found.update({("NJ", s["permit"]): s for s in field._nj_sites(rows, today)})
        except Exception:
            log.warning("NJ license locations unavailable for a day plan")
    return {k: found[key] for k, v in links.items() if (key := (v.get("license_state", "NY"), v["permit"])) in found}


def _visits(db, company: str, keys: set[str], today: date) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    ordered = sorted(keys)
    for start in range(0, len(ordered), 100):
        for page in range(0, 20000, 1000):
            rows = (db.table("field_visits").select("id,account,created_at,data").eq("company_id", company)
                    .in_("account", ordered[start:start + 100])
                    .gte("created_at", (today - timedelta(days=NOTES_DAYS)).isoformat())
                    .order("created_at", desc=True).order("id", desc=True)
                    .range(page, page + 999).execute().data or [])
            for row in rows:
                out.setdefault(row["account"], []).append(row)
            if len(rows) < 1000:
                break
    return out


@router.get("/plan")
async def plan_choices(
    response: Response, today: date | None = Query(None),
    ctx=Depends(rep_only), adapter=Depends(get_adapter), db=Depends(get_db),
):
    """The rep's customers, why each may need a visit, and what to bring."""
    response.headers["Cache-Control"] = "private, no-store"
    day, mine = _today(db, ctx[0], today), _mine(ctx)
    customers, invoices = await field.records(adapter, ctx)
    mine &= set(customers)
    by_account: dict[str, list[dict]] = {}
    for invoice in invoices:
        if invoice["customer"] in mine:
            by_account.setdefault(invoice["customer"], []).append(invoice)
    # Unpaid invoices older than a year still count as money owed.
    older, complete = {}, True
    try:
        known = {i["id"] for rows in by_account.values() for i in rows}
        rows = [dict(_order_row(i), customer=str(_field(i, "customer_id"))) for i in
                await adapter.get_open_invoice_summaries() if str(_field(i, "customer_id")) in mine]
        for row in filter_billable_invoices(rows):
            if row["id"] not in known:
                older.setdefault(row["customer"], []).append(row)
    except (RuntimeError, AttributeError, NotImplementedError, httpx.HTTPError, ValueError, TypeError):
        complete = False
    try:
        places = {str(c["id"]): c for c in await adapter.get_customer_addresses() if c.get("id")}
    except Exception:
        places = {}
    try:
        catalog = await adapter.get_order_catalog() if field.prospecting_enabled() else []
    except Exception:
        catalog = []
    sites = await _sites(db, ctx, mine, day)
    visits = _visits(db, ctx[0], mine, day)
    ideas = day_plan.product_ideas({k: s["license_type"] for k, s in sites.items()}, by_account, catalog, day)
    accounts = []
    for key in mine:
        site, place, own = sites.get(key), places.get(key, {}), by_account.get(key, [])
        row = dict(
            id=key, name=_field(customers[key], "name") or key,
            city=(place.get("city") or (site or {}).get("city") or ""),
            zip=prospecting.postal(place.get("zip")) or (site or {}).get("zip") or "",
            point=site["point"] if site else None,
            **day_plan.payments([*own, *older.get(key, [])], day),
            late=day_plan.order_habit(own, day),
            follow_up=day_plan.open_follow_up(visits.get(key, [])),
            last_note=day_plan.last_note(visits.get(key, [])),
            ideas=ideas.get(key, []), license_linked=site is not None,
        )
        accounts.append(dict(row, score=day_plan.score(row)))
    accounts.sort(key=lambda a: (-a["score"], a["name"].casefold(), a["id"]))
    return {"prospecting_enabled": field.prospecting_enabled(), "today": day, "accounts": accounts, "complete": complete}


class AccountStop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["account"]
    id: str = Field(min_length=1, max_length=150)
    name: str = Field(min_length=1, max_length=200)
    follow_up: str = Field(default="", max_length=500)
    offer: str = Field(default="", max_length=200)
    done: bool = False


class ProspectStop(BaseModel):
    """A public license record the rep chose to visit. It never becomes a customer here."""
    model_config = ConfigDict(extra="forbid")
    type: Literal["prospect"]
    id: str = Field(pattern=r"^(NY|NJ):[A-Za-z0-9-]{1,40}$")
    name: str = Field(min_length=1, max_length=200)
    address: str = Field(default="", max_length=300)
    license_type: str = Field(default="", max_length=150)
    done: bool = False


class DayPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: date
    stops: list[Annotated[AccountStop | ProspectStop, Field(discriminator="type")]] = Field(max_length=MAX_STOPS)

    @model_validator(mode="after")
    def distinct(self):
        if len({(s.type, s.id) for s in self.stops}) != len(self.stops):
            raise ValueError("Each stop can be in the plan once")
        return self


def _save(db, company: str, kind: str, ref: str, data: dict) -> None:
    try:
        db.table("field_settings").upsert(dict(company_id=company, kind=kind, ref=ref, data=data),
                                          on_conflict="company_id,kind,ref").execute()
    except Exception as exc:
        log.warning("Field %s could not be saved", kind)
        raise HTTPException(503, "Could not be saved; nothing was changed. Please try again.") from exc


@router.get("/plan/today")
def saved_plan(response: Response, today: date | None = Query(None), ctx=Depends(rep_only), db=Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    day, mine = _today(db, ctx[0], today), _mine(ctx)
    saved = ctx[4].get("plan", {}).get(ctx[1]) or {}
    if saved.get("date") != day.isoformat():
        return {"date": day, "stops": None}
    # A customer given to someone else leaves the plan at once.
    return {"date": day, "stops": [s for s in saved.get("stops", []) if (s["id"] in mine if s["type"] == "account" else field.prospecting_enabled())]}


@router.put("/plan")
def save_plan(body: DayPlan, ctx=Depends(rep_only), db=Depends(get_db)):
    _today(db, ctx[0], body.date)
    if any(s.type == "prospect" for s in body.stops):
        field.require_prospecting()
    mine = _mine(ctx)
    if any(s.type == "account" and s.id not in mine for s in body.stops):
        raise HTTPException(404, "Assigned account not found")
    _save(db, ctx[0], "plan", ctx[1], body.model_dump(mode="json"))
    return {"saved": True}


# ── goals ─────────────────────────────────────────────────────────────────────

class RepGoal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rep_id: str = Field(min_length=1, max_length=60)
    unit: Literal["cases", "dollars"]
    amount: int | None = Field(default=None, ge=1, le=100_000_000)


def manager_only(ctx=Depends(field.access)):
    if ctx[2] not in ("owner", "manager"):
        raise HTTPException(403, "Owner or manager required")
    return ctx


@router.get("/goals")
def goals(ctx=Depends(manager_only)):
    saved = ctx[4].get("goal", {})
    return {"reps": [{"id": k, "name": n, "unit": saved.get(k, {}).get("unit", "cases"),
                      "amount": saved.get(k, {}).get("amount")}
                     for k, n in sorted(ctx[3].items(), key=lambda r: (r[1].casefold(), r[0]))]}


@router.put("/goals")
def save_goal(body: RepGoal, ctx=Depends(manager_only), db=Depends(get_db)):
    """The same goal applies every month until it is changed. No amount removes it."""
    if body.rep_id not in ctx[3]:
        raise HTTPException(404, "Sales representative not found")
    _save(db, ctx[0], "goal", body.rep_id, {"unit": body.unit, "amount": body.amount})
    write_audit_event(db, company_id=ctx[0], event_type="field_rep_goal", actor_id=ctx[1],
                      metadata={"rep_id": body.rep_id, "unit": body.unit, "amount": body.amount})
    return {"saved": True}


@router.get("/team-performance")
async def team_performance(response: Response, ctx=Depends(field.access),
                           db=Depends(get_db), adapter=Depends(get_adapter)):
    """One read for the complete reporting line. Scope comes only from field.access."""
    from app.connectors.errors import QuickBooksNotConnected
    from app.api.finance_planning import quickbooks_home_currency
    from app.intelligence.team_performance import dashboard, reporting_reps

    response.headers["Cache-Control"] = "private, no-store"
    if not reporting_reps(ctx):
        raise HTTPException(403, "No reporting team")
    today = company_today(db, ctx[0])
    first = today.replace(day=1)
    lookback = first - timedelta(days=366)
    try:
        inputs = await adapter.get_sales_report_inputs(current=(lookback, today), prior=(lookback, lookback))
        observed = datetime.now(timezone.utc)
        currency = await quickbooks_home_currency(adapter)
        return dict(dashboard(ctx, inputs, today), source_system=adapter.finance_source_system(),
                    source_observed_at=observed, currency=currency, quantity_unit="cases",
                    accounting_reconciled=False)
    except (HTTPException, QuickBooksNotConnected):
        raise
    except Exception as exc:
        log.warning("Team performance unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Team results unavailable. No totals calculated.") from exc
