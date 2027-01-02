"""Daily compliance desk: prepares finished tax reports and spots new products.

It only prepares and tells people. It never files a return, sends an email or
writes to QuickBooks.
"""
import asyncio
import logging

from celery_app import app
from tasks.base import automation_paused_for, build_adapter, get_supabase, locked_task

log = logging.getLogger(__name__)
PEOPLE = ("owner", "manager", "compliance")


def check_company(db, company: dict, adapter_factory) -> dict:
    from app.api import compliance_desk as desk
    from app.api.compliance_department import T_DRAFTS, T_JOURNEY
    from app.intelligence.compliance.department import confirmed
    from tasks.bill_backs import _tell

    company_id, told = company["id"], {"reports": 0, "products": 0}
    if company.get("qb_connection_status") in (None, "", "disconnected"):
        return told
    adapter = adapter_factory(company)
    owners = [u for u in db.table("users").select("id,company_id,role,is_active").eq("company_id", company_id).eq("is_active", True).execute().data or []
              if u.get("role") == "owner"]
    rules = confirmed.read_own_rules(db, company_id)
    drafts = db.table(T_DRAFTS).select("*").eq("company_id", company_id).execute().data or []
    # A state is only prepared after someone confirmed its deadline, which is
    # how a company says it files there.
    for rule in confirmed.deadline_rules(rules, company_id):
        state = rule.jurisdiction_code[3:]
        start, end, due = desk._period(rules, company_id, state)
        if not owners or due is None or due < desk._today() or any(
                d["jurisdiction_code"] == rule.jurisdiction_code and str(d["period_end"])[:10] == end.isoformat() for d in drafts):
            continue
        draft, found = asyncio.run(desk.build_report(db, adapter, company_id, state, start, end))
        if draft:
            # The table needs a person as the author, so the owner is recorded there.
            # The label and the history (no person) say that Lola prepared it.
            desk.save_report(db, company_id, author=str(owners[0]["id"]), actor=None, draft=draft, found=found, label="Prepared by Lola from QuickBooks")
            problems = len(draft["blockers"])
            body = (f"{problems} thing{'s' if problems != 1 else ''} to fix before it can be finished." if problems
                    else f"Tax calculated: ${draft['grand_total_tax_due']}. Review it, then file it yourself.")
        else:
            body = "QuickBooks shows no alcohol sales there. The state may still want a zero return."
        told["reports"] += _tell(db, company_id, PEOPLE, kind="tax_report_ready", title=f"{state} alcohol tax report for {start} to {end}, due {due}",
                                 body=f"{body} Open Compliance, Tax reports.", key=f"tax-report:{state}:{end}")
    items = db.table(T_JOURNEY).select("*").eq("company_id", company_id).execute().data or []
    # Quiet until the company opens its first file, so an existing catalog is not announced as new.
    if desk._filed_items(items):
        for group in desk.unfiled(asyncio.run(adapter.get_product_items()), items)[:10]:
            told["products"] += _tell(db, company_id, PEOPLE, kind="new_product_compliance", title=f"New product: {group['brand']}",
                                      body="It has no compliance file yet. Open Compliance, New products, to start it.",
                                      key=f"new-product:{group['products'][0]['item_id']}")
    return told


@app.task(name="tasks.compliance_desk.daily_all", bind=True, max_retries=1)
@locked_task("compliance_desk_daily", ttl_seconds=3600)
def daily_all(self):
    from app.config import get_settings

    if not get_settings().compliance_enabled:
        return {"status": "disabled"}
    db, summary, start = get_supabase(), {"checked": 0, "failed": 0, "skipped": 0}, 0
    while True:
        companies = db.table("companies").select("*").order("id").range(start, start + 499).execute().data or []
        for company in companies:
            try:
                if automation_paused_for(db, company["id"], "compliance_desk"):
                    summary["skipped"] += 1
                    continue
                # This monitoring is independent of a QuickBooks connection.
                from app.intelligence.compliance.department.operational_controls import attention
                from tasks.bill_backs import _tell
                from app.utils.company_date import company_today
                for item in attention(db, company["id"], company_today(db, company["id"])):
                    _tell(db, company["id"], PEOPLE, kind=item["kind"], title=item["title"],
                          body=item["detail"], key=item["key"], urgent=item["urgent"])
                check_company(db, company, build_adapter)
                summary["checked"] += 1
            except Exception as exc:
                log.warning("Compliance desk check failed for one company (%s)", type(exc).__name__)
                summary["failed"] += 1
        if len(companies) < 500:
            break
        start += 500
    log.info("Compliance desk check complete: %s", summary)
    return summary
