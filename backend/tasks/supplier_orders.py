"""Daily check for proformas that did not arrive.

It writes follow-up emails that wait for approval. It never sends anything to a
supplier or writes to QuickBooks.
"""
import asyncio
import logging
from datetime import date

from celery_app import app
from tasks.base import automation_paused_for, get_supabase, locked_task
from tasks.bill_backs import _tell

log = logging.getLogger(__name__)
LEADERS = ("owner", "manager")
EVERY_DAYS, MOST = 4, 3


def check_company(db, company: dict, on: date) -> int:
    from app.bill_backs.requests import rows
    from app.supplier_orders import send

    company_id, written = company["id"], 0
    late = rows(db.table("supplier_orders").select("*").eq("company_id", company_id).eq("status", "sent").lt("expected_by", on.isoformat())
                .order("expected_by").limit(200).execute())
    for order in late:
        number, times = order.get("qb_po_number") or "", int(order.get("reminders") or 0)
        if order.get("reminded_at") and (on - date.fromisoformat(str(order["reminded_at"])[:10])).days < EVERY_DAYS:
            continue
        if times >= MOST:
            _tell(db, company_id, LEADERS, kind="supplier_order_late", title=f"{order['supplier']} has not sent its proforma",
                  body=f"Order {number}: {times} follow-ups were written. Call them, or stop following up under Supplier Orders.", key=f"supplier-order-late:{order['id']}")
            continue
        try:
            asyncio.run(send.draft_follow_up(db, company_id, "lola", order, company.get("name") or ""))
        except Exception as exc:
            log.warning("Supplier order follow-up not written (%s)", type(exc).__name__)
            continue
        written += _tell(db, company_id, LEADERS, kind="supplier_order_follow_up", title=f"Follow-up ready for {order['supplier']}",
                         body=f"The proforma for {number} is late. Approve the email in Pending Approvals to send it.",
                         key=f"supplier-order-follow-up:{order['id']}:{times + 1}")
    return written


@app.task(name="tasks.supplier_orders.daily_all", bind=True, max_retries=1)
@locked_task("supplier_orders_daily", ttl_seconds=3600)
def daily_all(self):
    from app.utils.company_date import company_today
    db, summary, start = get_supabase(), {"checked": 0, "failed": 0, "skipped": 0}, 0
    while True:
        companies = db.table("companies").select("*").order("id").range(start, start + 499).execute().data or []
        for company in companies:
            try:
                if automation_paused_for(db, company["id"], "supplier_orders"):
                    summary["skipped"] += 1
                    continue
                check_company(db, company, company_today(db, company["id"]))
                summary["checked"] += 1
            except Exception as exc:
                log.warning("Supplier order check failed for one company (%s)", type(exc).__name__)
                summary["failed"] += 1
        if len(companies) < 500:
            break
        start += 500
    log.info("Supplier order check complete: %s", summary)
    return summary
