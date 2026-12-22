"""Daily low-cash alert — runs at 8:25 AM UTC (see app/scheduler/cash_alert_check.py)."""
import asyncio
import logging

from celery_app import app
from tasks.base import automation_paused_for, build_adapter, get_active_companies, get_supabase, locked_task

log = logging.getLogger(__name__)


@app.task(name="tasks.cash_alerts.check_all", bind=True, max_retries=1)
@locked_task("cash_alerts", ttl_seconds=3600)
def check_all(self):
    from app.config import get_settings
    from app.scheduler.cash_alert_check import check_company_cash

    db = get_supabase()
    billing_enabled = get_settings().billing_enabled
    summary = {"checked": 0, "low": 0, "notified": 0, "unavailable": 0, "errors": 0}
    for company in get_active_companies(db):
        if automation_paused_for(db, company["id"], "cash_alerts"):
            continue
        try:
            result = asyncio.run(check_company_cash(
                db, company, build_adapter, billing_enabled=billing_enabled))
        except Exception as exc:
            summary["errors"] += 1
            log.error("Cash alert check failed for %s: %s", company["id"], type(exc).__name__)
            continue
        summary["checked"] += 1
        status = result.get("status")
        if status == "low":
            summary["low"] += 1
            summary["notified"] += 1 if result.get("notified") else 0
        elif status == "unavailable":
            summary["unavailable"] += 1
    log.info("Cash alert check complete: %s", summary)
    return summary
