"""Pricing health tasks — monthly report and daily cost creep check.

Analysis only: results are stored for the app and Lola's briefing. No email,
no price change, no QuickBooks write. One company's outage never stops others.
Log lines are constant events (tenant ids and provider errors stay out).
"""
import asyncio
import logging
from datetime import datetime, timezone

from celery_app import app
from tasks.base import build_adapter, get_active_companies, get_supabase, locked_task
from app.scheduler.pricing_health import (
    COST_CREEP_SNAPSHOT, compute_cost_creep, compute_pricing_health, default_report_month,
    store_pricing_health_report,
)

log = logging.getLogger(__name__)


@app.task(name="tasks.pricing_health.monthly_report_all", bind=True, max_retries=1)
@locked_task("pricing_health_monthly", ttl_seconds=3600)
def monthly_report_all(self):
    db = get_supabase()
    today = datetime.now(timezone.utc).date()
    summary = {"stored": 0, "failed": 0}
    for company in get_active_companies(db):
        outcome = run_company_pricing_health(company, db=db, adapter_factory=build_adapter, today=today)
        summary["stored" if outcome == "stored" else "failed"] += 1
    log.info("Pricing health monthly run complete")
    return summary


def run_company_pricing_health(company: dict, *, db, adapter_factory, today) -> str:
    try:
        adapter = adapter_factory(company)
        adapter.set_db(db)
        report = asyncio.run(compute_pricing_health(
            adapter, db, company["id"], report_month=default_report_month(today), today=today,
        ))
        store_pricing_health_report(db, company["id"], report)
        return "stored"
    except Exception:
        log.warning("Pricing health report failed for one company")
        return "failed"


@app.task(name="tasks.pricing_health.cost_creep_all", bind=True, max_retries=1)
@locked_task("pricing_cost_creep", ttl_seconds=3600)
def cost_creep_all(self):
    from app.scheduler.dashboard_snapshot import store_snapshot

    db = get_supabase()
    today = datetime.now(timezone.utc).date()
    summary = {"stored": 0, "failed": 0}
    for company in get_active_companies(db):
        try:
            result = compute_cost_creep(db, company["id"], today=today)
            store_snapshot(db, company["id"], COST_CREEP_SNAPSHOT, result)
            summary["stored"] += 1
        except Exception:
            log.warning("Cost creep check failed for one company")
            summary["failed"] += 1
    return summary
