"""
Workflow runner task — checks for pending workflow triggers and advances stalled runs.
Runs every hour.
"""
import asyncio
import logging
from celery_app import app
from tasks.base import get_supabase, get_active_companies, build_adapter, task_lock, locked_task, automation_paused_for

log = logging.getLogger(__name__)


@app.task(name="tasks.workflow_runner.run_all", bind=True, max_retries=2)
@locked_task("workflow_runner", ttl_seconds=3600)
def run_all(self):
    """Draft from new alerts, close reviewed runs and expire timed-out ones."""
    db = get_supabase()
    companies = get_active_companies(db)

    for company in companies:
        if automation_paused_for(db, company["id"], "workflow_runner"):
            continue
        try:
            _process_company(db, company)
        except Exception as e:
            log.error("Workflow runner failed for %s: %s", company["id"], type(e).__name__)

    return {"companies": len(companies)}


def _process_company(db, company: dict) -> None:
    from app.workflows.auto_drafts import AutoDrafter, close_reviewed_runs
    from datetime import datetime, timedelta, timezone

    company_id = company["id"]

    # Record decisions first, so an approved run is never timed out below.
    close_reviewed_runs(db, company_id)
    created = asyncio.run(AutoDrafter(db, company, build_adapter).run())
    if created:
        log.info("Workflow runner created %d draft(s) for company %s", created, company_id)

    # Expire timed-out awaiting-approval runs (default 48h)
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    (
        db.table("workflow_runs")
        .update({"status": "cancelled", "completed_at": datetime.now(timezone.utc).isoformat()})
        .eq("company_id", company_id)
        .eq("status", "awaiting_approval")
        .lt("started_at", cutoff)
        .execute()
    )
