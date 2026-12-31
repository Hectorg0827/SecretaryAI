"""Daily bill-back check: deadlines, late suppliers, unknown arrangements, money that arrived.

It tells people, and writes follow-up emails that wait for approval. It never
sends anything to a supplier or writes to QuickBooks.
"""
import asyncio
import logging
from datetime import timedelta

from celery_app import app
from tasks.base import automation_paused_for, build_adapter, get_supabase, locked_task

log = logging.getLogger(__name__)

PRICING, FINANCE = ("owner", "manager", "pricing_billbacks"), ("owner", "manager", "pricing_billbacks", "finance_controller", "ap_specialist")


def _tell(db, company_id: str, roles: tuple[str, ...], *, kind: str, title: str, body: str, key: str, urgent: bool = False) -> bool:
    """Once per ``key``: in the app, and on the channels each person chose."""
    if db.table("feed_events").select("id").eq("company_id", company_id).eq("entity_id", key[:200]).limit(1).execute().data:
        return False
    db.table("feed_events").insert({"company_id": company_id, "event_type": kind, "title": title[:200], "body": body[:1000],
                                    "priority": "high" if urgent else "medium", "entity_id": key[:200]}).execute()
    from app.alert_delivery.channels import ALL_CHANNELS, channel_enabled
    from app.alert_delivery.dispatcher import dispatch_alert
    from app.config import get_settings

    people = db.table("users").select("id,company_id,role,is_active").eq("company_id", company_id).eq("is_active", True).execute().data or []
    ids = [str(p["id"]) for p in people if p.get("role") in roles]
    if ids and any(channel_enabled(get_settings(), c) for c in ALL_CHANNELS):
        try:
            asyncio.run(dispatch_alert(db, company_id=company_id, alert_type=kind, severity="urgent" if urgent else "routine",
                                       title=title, body=body, idempotency_key=key, user_ids=ids))
        except Exception as exc:
            log.warning("Bill back alert could not be sent (%s)", type(exc).__name__)
    return True


REMIND_EVERY_DAYS = 7


def _write_reminders(db, company: dict, facts: dict, on) -> int:
    """Write a follow-up for each late bill back, at most weekly. A person approves it before it goes."""
    from app.bill_backs import core, send, service

    company_id, written = company["id"], 0
    due = [c for c in facts["late"] if not c.get("reminded_at") or (on - core.day(c["reminded_at"])).days >= REMIND_EVERY_DAYS]
    if not due:
        return 0
    known = service.arrangements(db, company_id)
    for claim in due:
        to = claim.get("qb_sent_to") or (known.get(core.key(claim["supplier_ref"])) or {}).get("contact_email")
        if not to:
            continue
        try:
            asyncio.run(send.draft_reminder(db, company_id, "lola", claim, to, company.get("name") or ""))
        except Exception as exc:
            log.warning("Bill back follow-up not written (%s)", type(exc).__name__)
            continue
        written += _tell(db, company_id, FINANCE, kind="bill_back_reminder", title=f"Follow-up ready for {claim['supplier_ref']}",
                         body=f"{claim['claim_number']} is late. Approve the email in Pending Approvals to send it.",
                         key=f"bill-back-reminder:{claim['id']}:{on.isoformat()}")
    return written


def check_company(db, company: dict, adapter_factory) -> dict:
    from app.bill_backs import core, service

    company_id, on = company["id"], service.today()
    facts, told = service.overview(db, company_id, on=on), {"deadline": 0, "question": 0, "late": 0, "payment": 0}
    asked: set[str] = set()
    for item in facts["unclaimed"]:
        name, supplier = item["promotion"]["name"], item["supplier"]
        if item["ended"] and item["days_left"] is not None and item["days_left"] <= 14:
            passed = item["days_left"] < 0
            told["deadline"] += _tell(
                db, company_id, PRICING, kind="bill_back_deadline", urgent=True,
                title=f"{supplier}: the bill back deadline has passed" if passed else f"{supplier}: bill back due by {item['claim_by']}",
                body=f"“{name}” has not been billed. " + ("Ask the supplier if it still accepts it." if passed else "Open Bill Backs and create it."),
                key=f"bill-back-deadline:{item['promotion']['id']}:{'passed' if passed else 'soon'}")
        open_questions = [q for q in item["questions"] if q != "supplier"]
        if supplier and open_questions and core.key(supplier) not in asked:
            asked.add(core.key(supplier))
            told["question"] += _tell(
                db, company_id, PRICING, kind="bill_back_question", title=f"How does {supplier} pay its bill backs?",
                body=" ".join(core.QUESTIONS[q] for q in open_questions) + " Answer once in Bill Backs, under Suppliers.",
                key=f"bill-back-question:{core.key(supplier)[:80]}:{on:%Y-%m}")
        elif not supplier:
            told["question"] += _tell(db, company_id, PRICING, kind="bill_back_question", title=f"Which supplier pays for “{name}”?",
                                      body="It is marked as paid by the supplier, but no supplier is recorded.", key=f"bill-back-supplier:{item['promotion']['id']}")
    for claim in facts["late"]:
        days = (on - core.day(claim["expected_by"])).days
        told["late"] += _tell(db, company_id, FINANCE, kind="bill_back_late", title=f"{claim['supplier_ref']} is late on {claim['claim_number']}",
                              body=f"“{claim['title']}” was expected by {claim['expected_by']}. Open Bill Backs to follow up.",
                              key=f"bill-back-late:{claim['id']}:{days // 14}")
    told["reminder"] = _write_reminders(db, company, facts, on)
    waiting = [c for c in facts["claims"] if c["status"] in core.OPEN and c.get("sent_on")]
    if waiting and company.get("qb_connection_status") not in (None, "", "disconnected"):
        since = min(core.day(c["sent_on"]) for c in waiting) - timedelta(days=7)
        received = asyncio.run(adapter_factory(company).get_supplier_money_received(since))
        for claim in waiting:
            for match in [m for m in service.suggested_payments(db, company_id, claim, received) if m["strong"]][:1]:
                told["payment"] += _tell(
                    db, company_id, FINANCE, kind="bill_back_payment", title=f"{claim['supplier_ref']} may have paid {claim['claim_number']}",
                    body=f"QuickBooks shows a {match['kind']} that looks like it. Open Bill Backs and confirm.",
                    key=f"bill-back-payment:{claim['id']}:{match['kind']}:{match['id']}")
    return told


@app.task(name="tasks.bill_backs.daily_all", bind=True, max_retries=1)
@locked_task("bill_backs_daily", ttl_seconds=3600)
def daily_all(self):
    db, summary, start = get_supabase(), {"checked": 0, "failed": 0, "skipped": 0}, 0
    while True:
        companies = db.table("companies").select("*").order("id").range(start, start + 499).execute().data or []
        for company in companies:
            try:
                if automation_paused_for(db, company["id"], "bill_backs"):
                    summary["skipped"] += 1
                    continue
                check_company(db, company, build_adapter)
                summary["checked"] += 1
            except Exception as exc:
                log.warning("Bill back check failed for one company (%s)", type(exc).__name__)
                summary["failed"] += 1
        if len(companies) < 500:
            break
        start += 500
    log.info("Bill back check complete: %s", summary)
    return summary
