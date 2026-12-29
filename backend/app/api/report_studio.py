"""Permission-scoped, read-only Report Studio endpoints.

Source grants are externally provisioned; no user can grant themselves access.
Saved report definitions contain no records or credentials.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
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
from app.reporting.engine import ReportDefinition, allow, envelope, sales_rows, snapshot_rows
from app.reporting.exports import export_report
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
    format: Literal["csv", "xlsx"]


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


async def _execute(db, user, definition):
    await _check(user)
    grant = await _grant(db, user, definition.dataset)
    try:
        allow(definition, grant)
        adapter = await run_in_threadpool(_adapter, db, grant)
        if definition.dataset == "sales":
            period = (definition.start, definition.end)
            prior = prior_period(*period)
            inputs = await adapter.get_sales_report_inputs(current=period, prior=prior)
            for k in ("current_invoices", "current_receipts", "current_credits",
                      "prior_invoices", "prior_receipts", "prior_credits"):
                for doc in inputs[k]:
                    currency = doc.get("currency") if isinstance(doc, dict) else getattr(doc, "currency", None)
                    if currency is not None and currency != grant.currency:
                        raise ValueError("Mixed source currency")
            # Company brand edits are deliberately not used: only source
            # categorization is shown in this provider-scoped path.
            data = await run_in_threadpool(
                build_sales_facts, **{k: inputs[k] for k in (
                    "current_invoices", "current_receipts", "current_credits",
                    "prior_invoices", "prior_receipts", "prior_credits")},
                current=period, prior=prior, items=inputs["items"], brand_overrides={})
            data["rep_field"] = inputs.get("rep_field")
            rows = await run_in_threadpool(sales_rows, data, definition, grant)
        else:
            source = await (adapter.get_inventory_qb() if definition.dataset == "inventory" else adapter.get_all_customers())
            rows = await run_in_threadpool(snapshot_rows, source, definition, grant)
    except ReportAccessDenied:
        raise _deny() from None
    except Exception as exc:
        log.warning("Report source unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Complete verified report data unavailable") from None
    await _recheck(db, user, grant)
    return envelope(definition, grant, rows), grant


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
        datasets.append({"dataset": dataset, "fields": sorted(g.fields), "scope": g.scope})
    return {"datasets": datasets}


@router.post("/preview")
async def preview(definition: ReportDefinition, response: Response,
                  user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    result, _ = await _execute(db, user, definition)
    return result


@router.post("/export")
async def export(body: ExportRequest, response: Response,
                 user=Depends(get_current_user), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    result, grant = await _execute(db, user, body.definition)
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
    for row in rows:
        if row.get("company_id") != user["company_id"] or row.get("user_id") != user["sub"]:
            raise _deny()
        try:
            definition = ReportDefinition.model_validate(row["definition"])
            grant = await _grant(db, user, definition.dataset)
            allow(definition, grant)
        except ReportAccessDenied:
            continue
        except HTTPException as exc:
            if exc.status_code == 403:
                continue
            raise
        except ValueError:
            continue
        output.append({"id": row["id"], "name": row["name"], "definition": definition})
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
