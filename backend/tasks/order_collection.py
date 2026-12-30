"""Gather orders into order entry at the times each company chose (1 PM and 4 PM to start)."""
import asyncio
import logging
from datetime import datetime, timezone

from celery_app import app
from tasks.base import automation_paused_for, build_adapter, get_supabase, locked_task

log = logging.getLogger(__name__)


@app.task(name="tasks.order_collection.dispatch")
def dispatch() -> dict:
    """Runs every 5 minutes; starts each company once when its time arrives."""
    from app.order_entry import store

    db, now, started = get_supabase(), datetime.now(timezone.utc), 0
    for row in store.rows(db.table("order_entry_settings").select("*").eq("collect_on", True).execute()):
        company_id = row["company_id"]
        try:
            companies = store.rows(db.table("companies").select("*").eq("id", company_id).execute())
            slot = store.due_slot(row, companies[0], now) if companies else None
            if not slot or automation_paused_for(db, company_id, "order_collection"):
                continue
            # Only one server can move the row from the old time to this one.
            claimed = store.rows(db.table("order_entry_settings").update({"last_slot": slot})
                                 .eq("company_id", company_id).eq("last_slot", row.get("last_slot") or "").execute())
            if claimed:
                run.apply_async(args=[company_id], expires=2 * 60 * 60)
                started += 1
        except Exception as exc:
            log.warning("Order collection not started for one company (%s)", type(exc).__name__)
    return {"started": started}


@app.task(name="tasks.order_collection.run", soft_time_limit=1500, time_limit=1560)
@locked_task(lambda company_id: f"order_collection:{company_id}", ttl_seconds=1600)
def run(company_id: str) -> dict:
    from app.middleware.subscription_guard import companies_with_access
    from app.order_entry import collect, store

    db = get_supabase()
    companies = store.rows(db.table("companies").select("*").eq("id", company_id).execute())
    if len(companies) != 1 or not companies_with_access(db, companies):
        return {"skipped": True}
    try:
        return asyncio.run(collect.collect(db, company_id, build_adapter(companies[0]), ask=collect.ai_reader(company_id)))
    except Exception as exc:
        log.warning("Order collection failed (%s)", type(exc).__name__)
        store.save_settings(db, company_id, {"last_error": "Orders could not be gathered. Try again, or check the email and QuickBooks connections."})
        return {"failed": True}
