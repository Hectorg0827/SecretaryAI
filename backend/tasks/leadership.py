"""Leadership background jobs.

* research watch: checks each confirmed watch item's feeds and stores new
  findings as UNVERIFIED. Runs only when RESEARCH_WATCH_ENABLED is true.
* monthly portfolio health report: stored in the app for owners/managers;
  nothing is emailed or sent outside the company.

Log lines are constant events (tenant IDs and provider errors stay out).
"""
import asyncio
import logging
from datetime import datetime, timezone

from celery_app import app
from tasks.base import build_adapter, get_active_companies, get_supabase, locked_task
from app.config import get_settings

log = logging.getLogger(__name__)


@app.task(name="tasks.leadership.run_research_watch_all", bind=True, max_retries=0)
@locked_task("leadership_research_watch", ttl_seconds=3600)
def run_research_watch_all(self):
    if not get_settings().research_watch_enabled:
        log.info("Research watch is switched off; nothing checked")
        return {"status": "disabled"}
    from app.leadership.research import RssAtomAdapter, run_research_for_company

    db = get_supabase()
    totals = {"companies": 0, "findings_stored": 0, "failed_companies": 0}
    for company in get_active_companies(db):
        try:
            out = run_research_for_company(db, company["id"], adapters=[RssAtomAdapter()])
            totals["companies"] += 1
            totals["findings_stored"] += out["findings_stored"]
        except Exception:
            log.warning("Research watch failed for one company")
            totals["failed_companies"] += 1
    log.info("Research watch run complete")
    return totals


def run_company_portfolio_report(company: dict, *, db, adapter_factory, now=None) -> dict:
    from app.leadership.health import build_portfolio_report, store_portfolio_report

    try:
        adapter = adapter_factory(company)
        adapter.set_db(db)
    except Exception:
        adapter = None
    try:
        report = asyncio.run(build_portfolio_report(db, adapter, company, now=now))
        store_portfolio_report(db, company["id"], report)
        return {"status": "stored"}
    except Exception:
        log.warning("Portfolio report failed for one company")
        return {"status": "failed"}


@app.task(name="tasks.leadership.monthly_portfolio_report_all", bind=True, max_retries=1)
@locked_task("leadership_portfolio_report", ttl_seconds=3600)
def monthly_portfolio_report_all(self):
    db = get_supabase()
    now = datetime.now(timezone.utc)
    summary = {"stored": 0, "failed": 0}
    for company in get_active_companies(db):
        out = run_company_portfolio_report(company, db=db, adapter_factory=build_adapter, now=now)
        summary["stored" if out["status"] == "stored" else "failed"] += 1
    log.info("Portfolio report run complete")
    return summary


@app.task(name="tasks.leadership.check_assignments", bind=True, max_retries=0)
@locked_task("lola_assignments", ttl_seconds=1800)
def check_assignments(self):
    from app.leadership.assignments import run_due
    db = get_supabase()
    checked = failed = 0
    for company in get_active_companies(db):
        try:
            checked += asyncio.run(run_due(db, company, build_adapter))
        except Exception:
            failed += 1
            log.warning("Assignment check failed for one company")
    return {"checked": checked, "failed_companies": failed}
