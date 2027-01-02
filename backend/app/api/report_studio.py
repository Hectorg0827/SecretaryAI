"""Report Studio: build a report, save it, download it, and (owner only)
choose who may open which report.

Access is read from the database on every request, before QuickBooks is read
and again before anything is sent back, so taking a report away works at once.
Results are never stored. Read-only towards QuickBooks.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.api import finance_planning
from app.api._desk_access import desk_user
from app.api.deps import get_adapter, get_db
from app.auth.rbac import ROLE_PERMISSIONS
from app.connectors.errors import QuickBooksNotConnected
from app.intelligence.rep_credit import RepCredit, load_rep_credit
from app.intelligence.sales_report import prior_period
from app.reporting import access as rules
from app.reporting import engine
from app.reporting.access import REPORTS, Access, AccessDenied
from app.reporting.engine import ReportDefinition
from app.reporting.exports import MAX_PDF_ROWS, export_csv, export_pdf, export_xlsx
from app.reporting.labels import LABELS
from app.utils.audit import write_audit_event
from app.utils.company_date import company_today

log = logging.getLogger(__name__)
router = APIRouter()
_signed_in = desk_user(frozenset(ROLE_PERMISSIONS))
_owner = desk_user(frozenset({"owner"}))
MAX_SAVED = 100


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


def _no_access() -> HTTPException:
    return HTTPException(403, "You do not have access to this report. The owner can give it to you")


def _load(db, user: dict) -> dict[str, Access]:
    try:
        return rules.load(db, user)
    except Exception as exc:
        log.warning("Report access could not be read (%s)", type(exc).__name__)
        raise HTTPException(503, "Report access could not be checked. Try again") from None


def _allowed(db, user: dict, definition: ReportDefinition) -> Access:
    found = _load(db, user).get(definition.report)
    if found is None:
        raise _no_access()
    try:
        engine.allow(definition, found)
    except AccessDenied:
        raise _no_access() from None
    return found


# ── building a report ─────────────────────────────────────────────────────────

@router.get("/catalog", dependencies=[Depends(_private)])
def catalog(user: dict = Depends(_signed_in), db=Depends(get_db)):
    """What this person can build. No figures."""
    mine = _load(db, user)
    return {
        "reports": [{"report": key, "groups": list(a.groups()), "columns": list(REPORTS[key].columns),
                     "dated": REPORTS[key].dated,
                     "own_customers": None if a.customers is None else len(a.customers)} for key, a in mine.items()],
        "labels": LABELS, "can_manage": user["role"] == "owner",
    }


def _brands(db, user: dict) -> dict:
    from app.api.insights.sales_report import _load_brand_overrides
    brands, available = _load_brand_overrides(db, user["company_id"])
    if not available:  # without them a brand total would disagree with the Sales report
        raise RuntimeError("Brand choices could not be read")
    return brands


async def _read(db, user: dict, definition: ReportDefinition, access: Access) -> tuple[dict, dict]:
    """(table, extra facts about it)"""
    adapter = await run_in_threadpool(get_adapter, user=user, db=db)
    report, facts = definition.report, {}

    async def currency(documents=()) -> str | None:
        settings = await run_in_threadpool(finance_planning.load_settings, db, user["company_id"])
        home = await finance_planning._resolve_currency(None, settings, adapter)
        return engine.one_currency(documents, home)

    if report == "stock":
        return engine.stock_table(definition, access, await adapter.get_inventory_qb()), facts
    if report in ("receivables", "payables"):
        today = await run_in_threadpool(company_today, db, user["company_id"])
        documents = engine.in_scope(await (adapter.get_open_invoice_summaries() if report == "receivables"
                                           else adapter.get_open_bills_read_only()), access)
        table = engine.owed_table(definition, access, documents, today)
        return table, {"currency": await currency(documents), "as_of": today.isoformat()}
    brands = await run_in_threadpool(_brands, db, user)
    if report == "stock_value":
        table = engine.value_table(definition, access, await adapter.get_stock_items_read_only(), brands)
        return table, {"currency": await currency()}
    if report == "stock_movement":
        end = await run_in_threadpool(company_today, db, user["company_id"]) - timedelta(days=1)
        period = (end - timedelta(days=engine.STOCK_DAYS - 1), end)
        inputs = await adapter.get_sales_report_inputs(current=period, prior=(period[0], period[0]))
        table = engine.movement_table(definition, access, await adapter.get_stock_items_read_only(), inputs, brands, period)
        return table, {"start": period[0].isoformat(), "end": period[1].isoformat()}
    period = (definition.start, definition.end)
    credit = (await run_in_threadpool(load_rep_credit, db, user["company_id"])
              if definition.group_by == "rep" else RepCredit())
    if report == "sales":
        prior = prior_period(*period)
        inputs = await adapter.get_sales_report_inputs(current=period, prior=prior)
        table = await run_in_threadpool(engine.sales_table, definition, access, inputs, brands, prior, credit)
    else:
        inputs = await adapter.get_sales_report_inputs(current=period, prior=(period[0], period[0]))
        costs = await adapter.get_item_costs_read_only()
        table = await run_in_threadpool(engine.profit_table, definition, access, inputs, costs, brands, credit)
    # Sales are already turned into the home currency, document by document.
    return table, {"currency": await currency(), "start": period[0].isoformat(), "end": period[1].isoformat()}


async def _run(db, user: dict, definition: ReportDefinition) -> tuple[dict, Access]:
    access = await run_in_threadpool(_allowed, db, user, definition)
    try:
        table, facts = await _read(db, user, definition, access)
    except (HTTPException, QuickBooksNotConnected):
        raise
    except engine.MixedCurrency:
        raise HTTPException(422, "These documents are in more than one currency, so they cannot be added up") from None
    except OverflowError:
        raise HTTPException(422, "This report has too many rows. Choose shorter dates or another grouping") from None
    except Exception as exc:
        log.warning("Report source could not be read (%s)", type(exc).__name__)
        raise HTTPException(503, "QuickBooks could not be read completely, so no report was made. Try again") from None
    await _still_allowed(db, user, definition, access)
    return {"report": definition.report, "currency": None, "start": None, "end": None, "as_of": None, **facts, **table,
            "own_customers": access.customers is not None,
            "read_at": datetime.now(timezone.utc).isoformat()}, access


async def _still_allowed(db, user: dict, definition: ReportDefinition, before: Access) -> None:
    """Reading takes seconds; the owner may have taken the report away meanwhile."""
    await run_in_threadpool(_signed_in, user=user, db=db)
    if await run_in_threadpool(_allowed, db, user, definition) != before:
        raise HTTPException(409, "Your access changed while the report was being made. Run it again")


@router.post("/run", dependencies=[Depends(_private)])
async def run(definition: ReportDefinition, user: dict = Depends(_signed_in), db=Depends(get_db)):
    return (await _run(db, user, definition))[0]


def _clean_name(value: str) -> str:
    value = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    if not value:
        raise ValueError("Give the report a name")
    return value


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition: ReportDefinition
    format: Literal["csv", "xlsx", "pdf"]
    lang: Literal["en", "es"] = "en"
    name: str | None = Field(default=None, max_length=100)


@router.post("/export", dependencies=[Depends(_private)])
async def export(body: ExportRequest, user: dict = Depends(_signed_in), db=Depends(get_db)):
    result, access = await _run(db, user, body.definition)
    if body.format == "pdf":
        if len(result["rows"]) > MAX_PDF_ROWS:
            raise HTTPException(422, "A PDF can hold 1,000 rows. Choose Excel for this report")
        title = " ".join((body.name or "").split()) or LABELS[body.lang][f"report.{result['report']}"]
        try:
            file = await export_pdf(result, title, body.lang)
        except Exception as exc:
            log.warning("Report PDF could not be made (%s)", type(exc).__name__)
            raise HTTPException(503, "The PDF could not be made. Try Excel instead") from None
    else:
        file = await run_in_threadpool(export_csv if body.format == "csv" else export_xlsx, result, body.lang)
    await _still_allowed(db, user, body.definition, access)
    return file


# ── a person's own saved reports ──────────────────────────────────────────────

class SavedReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    definition: ReportDefinition
    _name = field_validator("name")(_clean_name)


def _db_rows(call) -> list[dict]:
    try:
        rows = call().data
    except Exception as exc:
        log.warning("Report storage unavailable (%s)", type(exc).__name__)
        rows = None
    if not isinstance(rows, list):
        raise HTTPException(503, "Saved reports are not available right now. Try again")
    return rows


def _mine(query, user: dict):
    return query.eq("company_id", user["company_id"]).eq("user_id", user["sub"])


@router.get("/saved", dependencies=[Depends(_private)])
def saved(user: dict = Depends(_signed_in), db=Depends(get_db)):
    access = _load(db, user)
    rows = _db_rows(_mine(db.table("saved_reports").select("id,name,definition,updated_at"), user)
                    .order("updated_at", desc=True).limit(MAX_SAVED).execute)
    reports = []
    for row in rows:
        try:
            definition = ReportDefinition.model_validate(row["definition"])
            engine.allow(definition, access[definition.report])
        except (ValidationError, AccessDenied, KeyError):
            continue  # kept in storage: it returns if the access does
        reports.append({"id": row["id"], "name": row["name"], "definition": definition})
    return {"reports": reports}


def _row(body: SavedReport) -> dict:
    return {"name": body.name, "definition": body.definition.model_dump(mode="json"),
            "updated_at": datetime.now(timezone.utc).isoformat()}


@router.post("/saved", status_code=201)
def save(body: SavedReport, user: dict = Depends(_signed_in), db=Depends(get_db)):
    _allowed(db, user, body.definition)
    count = _db_rows(_mine(db.table("saved_reports").select("id"), user).limit(MAX_SAVED).execute)
    if len(count) >= MAX_SAVED:
        raise HTTPException(422, "You have 100 saved reports. Delete one first")
    rows = _db_rows(db.table("saved_reports").insert(
        {**_row(body), "company_id": user["company_id"], "user_id": user["sub"]}).execute)
    if len(rows) != 1:
        raise HTTPException(503, "The report was not saved. Try again")
    return {"id": rows[0]["id"]}


@router.put("/saved/{report_id}")
def update_saved(report_id: UUID, body: SavedReport, user: dict = Depends(_signed_in), db=Depends(get_db)):
    _allowed(db, user, body.definition)
    rows = _db_rows(_mine(db.table("saved_reports").update(_row(body)).eq("id", str(report_id)), user).execute)
    if len(rows) != 1:
        raise HTTPException(404, "Saved report not found")
    return {"id": str(report_id)}


@router.delete("/saved/{report_id}")
def delete_saved(report_id: UUID, user: dict = Depends(_signed_in), db=Depends(get_db)):
    rows = _db_rows(_mine(db.table("saved_reports").delete().eq("id", str(report_id)), user).execute)
    if len(rows) != 1:
        raise HTTPException(404, "Saved report not found")
    return {"deleted": True}


# ── the owner chooses who sees what ───────────────────────────────────────────

def _people(db, company_id: str) -> tuple[list[dict], list[dict]]:
    people = _db_rows(db.table("users").select("id,company_id,full_name,email,role,is_active")
                      .eq("company_id", company_id).eq("is_active", True).order("created_at").limit(500).execute)
    given = _db_rows(db.table("report_access").select("user_id,report,role")
                     .eq("company_id", company_id).limit(1000).execute)
    return people, given


def _person(row: dict, given: list[dict]) -> dict:
    role, own = row["role"], [g for g in given if str(g["user_id"]) == str(row["id"])]
    can_have = list(REPORTS) if role == "owner" else list(rules.can_have(role))
    return {
        "id": str(row["id"]), "name": row.get("full_name") or row.get("email") or "", "role": role,
        "can_have": can_have,
        "reports": can_have if role == "owner" else
        [r for r in can_have if any(g["report"] == r and g["role"] == role for g in own)],
        # Given for an earlier job: switched off until the owner chooses again.
        "job_changed": role != "owner" and any(g["role"] != role for g in own),
    }


@router.get("/access", dependencies=[Depends(_private)])
def who_sees_what(user: dict = Depends(_owner), db=Depends(get_db)):
    people, given = _people(db, user["company_id"])
    return {"reports": list(REPORTS), "people": [_person(p, given) for p in people]}


class AccessChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reports: list[str] = Field(max_length=20)

    @field_validator("reports")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value) or not set(value) <= set(REPORTS):
            raise ValueError("Unknown report")
        return value


@router.put("/access/{person_id}")
def choose(person_id: UUID, body: AccessChoice, user: dict = Depends(_owner), db=Depends(get_db)):
    """The full list this person may open from now on. Reports not in it are taken away."""
    company_id, who = user["company_id"], str(person_id)
    people, given = _people(db, company_id)
    person = next((p for p in people if str(p["id"]) == who), None)
    if person is None:
        raise HTTPException(404, "This person is not on your team")
    role = person["role"]
    if role == "owner":
        raise HTTPException(409, "Owners can always open every report")
    if not set(body.reports) <= set(rules.can_have(role)):
        raise HTTPException(422, "A sales rep cannot be given this report")
    before = _person(person, given)["reports"]
    # Take away first: if the second step fails, the person sees less, never more.
    away = [g["report"] for g in given if str(g["user_id"]) == who
            and (g["report"] not in body.reports or g["role"] != role)]
    if away:
        _db_rows(db.table("report_access").delete().eq("company_id", company_id).eq("user_id", who)
                 .in_("report", away).execute)
    add = [r for r in body.reports if r not in before]
    if add:
        rows = _db_rows(db.table("report_access").upsert(
            [{"company_id": company_id, "user_id": who, "report": r, "role": role, "granted_by": user["sub"],
              "granted_at": datetime.now(timezone.utc).isoformat()} for r in add],
            on_conflict="company_id,user_id,report").execute)
        if len(rows) != len(add):
            raise HTTPException(503, "The change was not confirmed. Refresh and check")
    people, given = _people(db, company_id)
    person = next((p for p in people if str(p["id"]) == who), None)
    now = _person(person, given) if person else None
    write_audit_event(db, company_id=company_id, event_type="report_access_changed", actor_id=user["sub"],
                      metadata={"person_id": who, "before": before, "after": now["reports"] if now else []})
    if now is None or set(now["reports"]) != set(body.reports):
        raise HTTPException(409, "This person's access changed at the same time. Refresh and check")
    return now
