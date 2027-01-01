"""First download of the saved sales copy, at night, only for companies named in SALES_COPY_COMPANY_IDS."""
import asyncio
import logging
from datetime import datetime, timezone

from app.config import get_settings
from app.sales_copy import fill
from celery_app import app
from tasks.base import automation_paused_for, build_adapter, get_active_companies, get_supabase, locked_task

log = logging.getLogger(__name__)


@app.task(name="tasks.sales_copy.fill_all")
@locked_task("sales_copy_fill", ttl_seconds=4 * 3600)
def fill_all():
    """A company that already has its copy is left alone; one that failed is tried again the next night."""
    chosen = {x.strip() for x in get_settings().sales_copy_company_ids.split(",") if x.strip()}
    if not chosen:
        return {}
    db = get_supabase()
    results = {}
    for company in get_active_companies(db):
        company_id = str(company["id"])
        if company_id not in chosen or company.get("qb_type") != "online" or not company.get("qbo_realm_id"):
            continue
        try:
            if automation_paused_for(db, company_id, "sales_copy"):
                continue
            result = asyncio.run(fill(db, company_id, build_adapter(company)._qb, datetime.now(timezone.utc).date()))
        except Exception as exc:  # never the message: it can hold customer data
            log.error("Sales copy failed for company %s: %s", company_id, type(exc).__name__)
            result = {"status": "failed"}
        else:
            log.info("Sales copy for company %s: %s", company_id, result)
        results[company_id] = result
    return results
