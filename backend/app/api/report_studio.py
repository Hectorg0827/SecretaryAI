"""Permission-scoped, read-only Report Studio endpoints.

Source grants are externally provisioned; no user can grant themselves access.
Saved report definitions contain no records or credentials.
"""
from __future__ import annotations

import hmac
import json
import logging
from dataclasses import fields
from datetime import date, datetime, timezone, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.config import get_settings
from app.middleware.active_session_boundary import _session_check
from app.reporting.access import DATASETS, ReportAccessDenied, ReportGrant, assert_unchanged, load_grant
from app.reporting.engine import ReportDefinition, allow, envelope, sales_rows, snapshot_rows, receivables_rows, payables_rows
from app.reporting.inventory import movement_rows, valuation_rows
from app.reporting.profitability import profitability_rows
from app.reporting.exports import export_report, export_pdf
from app.reporting.overview import confirmed_target, overview_values, periods
from app.intelligence.sales_report import build_sales_facts, prior_period
from app.utils.encryption import decrypt

router = APIRouter()
log = logging.getLogger(__name__)


class SavedReport(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    definition: ReportDefinition


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition: ReportDefinition
    format: Literal["csv", "xlsx", "pdf"]


class AccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: str = Field(min_length=1, max_length=32)


def _deny():
    return HTTPException(403, "Verified QuickBooks reporting access required")


async def _check(user):
    failure = await run_in_threadpool(_session_check, user)
    if failure:
        raise HTTPException(*failure)


async def _grant(db, user, dataset):
    try:
        return await run_in_threadpool(load_grant, db, user, dataset)
    except ReportAccessDenied:
        raise _deny() from None
    except Exception as exc:
        log.warning("Report grant lookup unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Reporting access verification unavailable") from None


async def _recheck(db, user, grant):
    await _check(user)
    try:
        await run_in_threadpool(assert_unchanged, db, user, grant)
    except ReportAccessDenied:
        raise _deny() from None
    except Exception:
        raise HTTPException(503, "Reporting access verification unavailable") from None


def _adapter(db, grant: ReportGrant):
    # Construct only the verified QuickBooks Online connector; never refresh
    # Google or open the AccessRouter to other credentials.
    from app.connectors.unified_adapter import UnifiedDataAdapter
    rows = db.table("companies").select(
        "id,qb_type,qb_connection_status,qbo_realm_id,qbo_connected_at,"
        "qbo_access_token,qbo_refresh_token"
    ).eq("id", grant.company_id).limit(2).execute().data
    if not isinstance(rows, list) or len(rows) != 1:
        raise ReportAccessDenied()
    row = rows[0]
    stamp = datetime.fromisoformat(row["qbo_connected_at"].replace("Z", "+00:00"))
    if (row["id"] != grant.company_id or row["qb_type"] != "online"
            or row["qb_connection_status"] != "connected"
            or row["qbo_realm_id"] != grant.realm or stamp != grant.connected_at):
        raise ReportAccessDenied()
    settings = get_settings()
    # Sandbox or production-only live books. Never cross provider environments.
    from app.utils.deployment import quickbooks_document_counts_allowed
    if settings.intuit_environment != grant.environment or not quickbooks_document_counts_allowed(settings):
        raise ReportAccessDenied()
    cfg = {"id": grant.company_id, "company_id": grant.company_id, "qb_type": "online",
           "_qbo_only": True, "qbo_realm_id": grant.realm,
           "qbo_client_id": settings.intuit_client_id,
           "qbo_client_secret": settings.intuit_client_secret,
           "qbo_access_token": decrypt(row["qbo_access_token"], settings.secret_key),
           "qbo_refresh_token": decrypt(row["qbo_refresh_token"], settings.secret_key),
           "_qbo_expected_refresh_ciphertext": row["qbo_refresh_token"]}
    return UnifiedDataAdapter(cfg)


async def _sales_facts(adapter, grant, period):
    prior = prior_period(*period)
    inputs = await adapter.get_sales_report_inputs(current=period, prior=prior)
    # Check opaque provider IDs BEFORE detailed_sales infers representatives
    # or build_sales_facts cleans labels. Never bucket a restricted document
    # with an allowed customer by whitespace folding or length truncation.
    scoped = {}
    for k in ("current_invoices", "current_receipts", "current_credits",
              "prior_invoices", "prior_receipts", "prior_credits"):
        scoped[k] = []
        for doc in inputs[k]:
            cid = doc.get("customer_id") if isinstance(doc, dict) else getattr(doc, "customer_id", None)
            if grant.scope == "customers":
                if not isinstance(cid, str) or not cid.strip() or not grant.permits_id(cid):
                    continue
                # Fact keys must round-trip unchanged for the second scope check.
                if (len(cid) > 64 or not cid.isprintable() or " ".join(cid.split()) != cid
                        or cid == "(blank)"):
                    raise ValueError("Invalid scoped sales identity")
            currency = doc.get("currency") if isinstance(doc, dict) else getattr(doc, "currency", None)
            if currency is not None and currency != grant.currency:
                raise ValueError("Mixed source currency")
            scoped[k].append(doc)
    # Company brand edits are deliberately not used: only source
    # categorization is shown in this provider-scoped path.
    data = await run_in_threadpool(
        build_sales_facts, **scoped,
        current=period, prior=prior, items=inputs["items"], brand_overrides={})
    data["rep_field"] = inputs.get("rep_field")
    return data


async def _execute(db, user, definition):
    await _check(user)
    grant = await _grant(db, user, definition.dataset)
    try:
        allow(definition, grant)
        adapter = await run_in_threadpool(_adapter, db, grant)
        if definition.dataset == "sales":
            data = await _sales_facts(adapter, grant, (definition.start, definition.end))
            rows = await run_in_threadpool(sales_rows, data, definition, grant)
        elif definition.dataset == "inventory_movement":
            end = datetime.now(timezone.utc).date() - timedelta(days=1)
            start = end - timedelta(days=29)
            source = await adapter.get_inventory_movement_inputs_read_only(start, end)
            rows = await run_in_threadpool(movement_rows, source, definition, grant, start, end)
        elif definition.dataset == "inventory_valuation":
            source = await adapter.get_inventory_valuation_inputs_read_only()
            rows = await run_in_threadpool(valuation_rows, source, definition, grant)
        elif definition.dataset == "profitability":
            source = await adapter.get_profitability_inputs_read_only(definition.start, definition.end)
            rows = await run_in_threadpool(profitability_rows, source, definition, grant)
        elif definition.dataset == "receivables":
            as_of = datetime.now(timezone.utc).date()
            source = await adapter.get_open_invoice_summaries()
            rows = await run_in_threadpool(receivables_rows, source, definition, grant, as_of)
        elif definition.dataset == "payables":
            as_of = datetime.now(timezone.utc).date()
            source = await adapter.get_open_bill_summaries_read_only()
            rows = await run_in_threadpool(payables_rows, source, definition, grant, as_of)
        else:
            source = await (adapter.get_inventory_qb() if definition.dataset == "inventory" else adapter.get_all_customers())
            rows = await run_in_threadpool(snapshot_rows, source, definition, grant)
    except ReportAccessDenied:
        raise _deny() from None
    except Exception as exc:
        log.warning("Report source unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Complete verified report data unavailable") from None
    await _recheck(db, user, grant)
    result = envelope(definition, grant, rows)
    if definition.dataset in ("receivables", "payables"):
        result["aging_date"] = as_of.isoformat()
    if definition.dataset == "inventory_movement":
        result.update(start=start.isoformat(), end=end.isoformat(), uom="QBO native item units")
    if definition.dataset == "inventory_valuation":
        result["uom"] = "QBO native item units"
    return result, grant


def _display_access(grant: ReportGrant) -> dict:
    """Opaque comparison value only. Never accepted as authorization or a session."""
    # Include the entire verified grant, including entity restrictions and the
    # connection generation. Sorting makes it stable across worker processes.
    values = {}
    for field in fields(grant):
        value = getattr(grant, field.name)
        if isinstance(value, frozenset):
            value = sorted(value)
        if isinstance(value, datetime):
            value = value.isoformat()
        values[field.name] = value
    payload = json.dumps(values, separators=(",", ":"), sort_keys=True).encode()
    stamp = hmac.digest(get_settings().secret_key.encode(), b"report-display-v1:" + payload, "sha256")
    remaining = grant.expires_at - datetime.now(timezone.utc)
    ttl_ms = min(40_000, remaining // timedelta(milliseconds=1))
    if ttl_ms <= 0:
        raise _deny()
    return {"dataset": grant.dataset, "revision": stamp.hex(), "ttl_ms": ttl_ms}


@router.post("/access-status")
async def access_status(body: AccessRequest, response: Response,
                        user=Depends(get_current_user), db=Depends(get_db)):
    """Revalidate an open view without querying financial records again."""
    response.headers["Cache-Control"] = "no-store"
    if body.dataset not in DATASETS:
        raise _deny()
    await _check(user)
    grant = await _grant(db, user, body.dataset)
    return _display_access(grant)


@router.get("/catalog")
async def catalog(response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    await _check(user)
    datasets = []
    for dataset in DATASETS:
        try:
            g = await _grant(db, user, dataset)
        except HTTPException as exc:
            if exc.status_code == 403:
                continue
            raise
        if dataset == "receivables" and ("customer" not in g.fields or len(g.fields) < 2):
            continue
        if dataset == "payables" and ("vendor" not in g.fields or len(g.fields) < 2):
            continue
        if dataset == "profitability":
            dimensions = g.fields & {"customer", "product", "brand", "rep"}
            independent = g.fields & {"product_line_sales", "estimated_cost", "uncosted_lines"}
            derived = g.fields & {"estimated_profit", "estimated_margin_pct"} if g.permits({"product_line_sales", "estimated_cost", "estimated_profit"}) else set()
            if not dimensions or not (independent or derived):
                continue
        if dataset == "inventory_movement":
            visible = g.fields & {"sku", "brand", "quantity_on_hand", "reorder_point", "billed_units_30d"}
            if g.permits({"quantity_on_hand", "billed_units_30d"}):
                visible |= g.fields & {"cover_days", "movement_status"}
            if g.permits({"quantity_on_hand", "reorder_point"}):
                visible |= g.fields & {"reorder_status"}
            if "name" not in g.fields or not visible:
                continue
        if dataset == "inventory_valuation":
            derived = g.fields & {"estimated_stock_value", "uncosted_items"} if g.permits({"quantity_on_hand", "unit_purchase_cost"}) else set()
            item_view = "name" in g.fields and bool(g.fields & {"sku", "brand", "supplier", "quantity_on_hand", "unit_purchase_cost"} or derived)
            grouped = bool(g.fields & {"brand", "supplier"} and derived)
            if not item_view and not grouped:
                continue
        datasets.append({"dataset": dataset, "fields": sorted(g.fields), "scope": g.scope})
    return {"datasets": datasets}


@router.get("/overview")
async def overview(response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    await _check(user)
    grant = await _grant(db, user, "sales")
    if not grant.permits({"net_sales"}):
        raise _deny()
    today = date.today()
    ystart, qstart, qend = periods(today)
    try:
        adapter = await run_in_threadpool(_adapter, db, grant)
        data = await _sales_facts(adapter, grant, (ystart, today))
        values = await run_in_threadpool(overview_values, data, grant, today)
        goals = []
        if grant.scope == "company" and grant.permits({"goal_target"}):
            # Bounded scan: a truncated/ambiguous goal set must not look unique.
            try:
                rows = await run_in_threadpool(lambda: db.table("owner_goals").select(
                    "company_id,period_start,deadline,metric,goal_type,currency,status,confirmed_at,brands,states,target_value"
                ).eq("company_id", grant.company_id).eq("metric", "net_sales")
                    .in_("period_start", [ystart.isoformat(), qstart.isoformat()]).limit(201).execute().data)
                if isinstance(rows, list) and len(rows) <= 200 and all(isinstance(r, dict) for r in rows):
                    goals = rows
            except Exception:
                log.warning("Report goal storage unavailable")
        values["goals"] = {
            "ytd": confirmed_target(goals, grant, ystart, date(today.year, 12, 31), values["ytd"]),
            "qtd": confirmed_target(goals, grant, qstart, qend, values["qtd"]),
        }
    except ReportAccessDenied:
        raise _deny() from None
    except Exception as exc:
        log.warning("Report overview source unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Complete verified report data unavailable") from None
    await _recheck(db, user, grant)
    # Only offer drill-downs for an authorized dimension. The destination
    # revalidates its definition against the recipient's current permissions.
    group = next((d for d in ("customer", "product", "brand", "rep")
                  if d in grant.fields and (d != "rep" or data.get("rep_field") == "configured")), None)
    return {**values, "access": _display_access(grant), "as_of_date": today.isoformat(),
            "sales_dimension": group, "scope": grant.scope, "currency": grant.currency, "source": "quickbooks_online",
            "as_of": datetime.now(timezone.utc).isoformat(), "accounting_reconciled": False}


@router.post("/preview")
async def preview(definition: ReportDefinition, response: Response,
                  user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    result, grant = await _execute(db, user, definition)
    return {**result, "access": _display_access(grant)}


@router.post("/export")
async def export(body: ExportRequest, response: Response,
                 user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    result, grant = await _execute(db, user, body.definition)
    if body.format == "pdf":
        if len(result["rows"]) > 1000:
            raise HTTPException(422, "PDF limited to 1000 rows; choose CSV or Excel")
        try:
            file = await export_pdf(result)
        except Exception:
            raise HTTPException(503, "PDF rendering unavailable") from None
    else:
        file = await run_in_threadpool(export_report, result, body.format)
    await _recheck(db, user, grant)
    return file


def _owner_query(db, _user):
    return db.table("personal_report_definitions")


@router.get("/saved")
async def saved(response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    await _check(user)
    rows = await run_in_threadpool(lambda: _owner_query(db, user).select(
        "id,name,definition,company_id,user_id").eq("company_id", user["company_id"])
        .eq("user_id", user["sub"]).order("updated_at", desc=True).limit(100).execute().data)
    if not isinstance(rows, list):
        raise HTTPException(503, "Saved reports unavailable")
    output = []
    # Cache only for this request. Revalidate every grant used before delivery.
    grants: dict[str, ReportGrant] = {}
    denied: set[str] = set()
    for row in rows:
        if row.get("company_id") != user["company_id"] or row.get("user_id") != user["sub"]:
            raise _deny()
        try:
            definition = ReportDefinition.model_validate(row["definition"])
            if definition.dataset in denied:
                continue
            if definition.dataset not in grants:
                grants[definition.dataset] = await _grant(db, user, definition.dataset)
            allow(definition, grants[definition.dataset])
        except ReportAccessDenied:
            continue
        except HTTPException as exc:
            if exc.status_code == 403:
                denied.add(definition.dataset)
                continue
            raise
        except ValueError:
            continue
        output.append({"id": row["id"], "name": row["name"], "definition": definition})
    for grant in grants.values():
        await _recheck(db, user, grant)
    await _check(user)
    return {"reports": output}


@router.post("/saved", status_code=201)
async def create_saved(body: SavedReport, response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    await _check(user)
    grant = await _grant(db, user, body.definition.dataset)
    try:
        allow(body.definition, grant)
    except ReportAccessDenied:
        raise _deny() from None
    await _recheck(db, user, grant)
    row = {"company_id": user["company_id"], "user_id": user["sub"], "name": body.name,
           "definition": body.definition.model_dump(mode="json"), "updated_at": datetime.now(timezone.utc).isoformat()}
    rows = await run_in_threadpool(lambda: _owner_query(db, user).insert(row).execute().data)
    if not isinstance(rows, list) or len(rows) != 1 or any(rows[0].get(k) != row[k] for k in ("company_id", "user_id")):
        raise HTTPException(503, "Saved report not confirmed")
    return {"id": rows[0]["id"]}


@router.put("/saved/{report_id}")
async def update_saved(report_id: UUID, body: SavedReport, response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    await _check(user)
    grant = await _grant(db, user, body.definition.dataset)
    try:
        allow(body.definition, grant)
    except ReportAccessDenied:
        raise _deny() from None
    await _recheck(db, user, grant)
    changes = {"name": body.name, "definition": body.definition.model_dump(mode="json"),
               "updated_at": datetime.now(timezone.utc).isoformat()}
    rows = await run_in_threadpool(lambda: _owner_query(db, user).update(changes)
        .eq("id", str(report_id)).eq("company_id", user["company_id"]).eq("user_id", user["sub"]).execute().data)
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("company_id") != user["company_id"] or rows[0].get("user_id") != user["sub"]:
        raise HTTPException(404, "Saved report not found")
    return {"id": str(report_id)}


@router.delete("/saved/{report_id}")
async def delete_saved(report_id: UUID, response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    await _check(user)
    rows = await run_in_threadpool(lambda: _owner_query(db, user).delete()
        .eq("id", str(report_id)).eq("company_id", user["company_id"]).eq("user_id", user["sub"]).execute().data)
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("company_id") != user["company_id"] or rows[0].get("user_id") != user["sub"]:
        raise HTTPException(404, "Saved report not found")
    return {"deleted": True}
