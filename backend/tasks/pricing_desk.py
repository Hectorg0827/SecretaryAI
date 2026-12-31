"""Pricing autopilot jobs.

* monthly_review_all: 1st of the month, every law, tax, tariff and fee.
* follow_up_all: daily, chases late steps and postings, retires replaced
  rates, syncs QuickBooks products and compares QuickBooks prices.
"""
import asyncio
import logging

from celery_app import app
from tasks.base import automation_paused_for, build_adapter, get_supabase, locked_task

log = logging.getLogger(__name__)


def _companies(db) -> list[dict]:
    """Every company: this must run for those without QuickBooks too."""
    rows, start = [], 0
    while True:
        page = db.table("companies").select("*").order("id").range(start, start + 499).execute().data or []
        rows += page
        if len(page) < 500:
            return rows
        start += 500


def _uses_desk(db, company_id: str) -> bool:
    return bool(db.table("pricing_product_cards").select("sku,company_id").eq("company_id", company_id).limit(1).execute().data)


@app.task(name="tasks.pricing_desk.monthly_review_all", bind=True, max_retries=1)
@locked_task("pricing_desk_monthly_review", ttl_seconds=7200)
def monthly_review_all(self):
    from app.config import get_settings
    from app.pricing_desk.review import run_review

    if not get_settings().rate_review_enabled:
        return {"status": "disabled"}
    db = get_supabase()
    summary = {"reviewed": 0, "failed": 0, "skipped": 0}
    for company in _companies(db):
        try:
            if automation_paused_for(db, company["id"], "pricing_desk_review") or not _uses_desk(db, company["id"]):
                summary["skipped"] += 1
                continue
            run_review(db, company["id"])
            summary["reviewed"] += 1
        except Exception as exc:
            log.warning("Monthly rate review failed for one company (%s)", type(exc).__name__)
            summary["failed"] += 1
    log.info("Monthly rate review complete: %s", summary)
    return summary


def follow_up_company(db, company: dict, adapter_factory) -> dict:
    from app.api.pricing_desk import check_published
    from app.pricing_desk import published, quickbooks_sync, store, workflow

    company_id, today = company["id"], workflow.today()
    out = {"retired": workflow.retire_replaced_rates(db, company_id), **workflow.chase(db, company_id)}
    if company.get("qb_connection_status") in (None, "", "disconnected"):
        return out
    adapter = adapter_factory(company)
    synced = asyncio.run(quickbooks_sync.sync(db, adapter, company_id, None, on=today))
    out["quickbooks"] = {k: synced[k] for k in ("sent", "conflicts", "waiting")}
    market = (store.read_settings(db, company_id)["posting_states"] or ["NY"])[0]
    cards = {c["sku"]: c for c in store.read_cards(db, company_id, include_archived=True)}
    expected = published.expected_prices(store.read_book(db, company_id), cards, market=market, month=today)
    if expected:
        items = asyncio.run(adapter_factory(company).get_product_items())
        out["prices"] = check_published(db, company_id, None, source="quickbooks", label="", market=market, month=today, expected=expected,
                                        rows=published.quickbooks_rows(items, expected))["summary"]
    return out


@app.task(name="tasks.pricing_desk.follow_up_all", bind=True, max_retries=1)
@locked_task("pricing_desk_follow_up", ttl_seconds=3600)
def follow_up_all(self):
    db = get_supabase()
    summary = {"checked": 0, "failed": 0, "skipped": 0}
    for company in _companies(db):
        try:
            if automation_paused_for(db, company["id"], "pricing_desk_follow_up") or not _uses_desk(db, company["id"]):
                summary["skipped"] += 1
                continue
            follow_up_company(db, company, build_adapter)
            summary["checked"] += 1
        except Exception as exc:
            log.warning("Pricing follow-up failed for one company (%s)", type(exc).__name__)
            summary["failed"] += 1
    log.info("Pricing follow-up complete: %s", summary)
    return summary
