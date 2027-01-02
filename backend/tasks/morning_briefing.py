"""Morning briefing — a weekday summary at 6 AM in each company's own time zone."""
import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal
from app.config import get_settings
from app.scheduler.briefing_schedule import briefing_due_date
from app.scheduler.finance_document_coverage import read_finance_document_coverage
from app.utils.deployment import collects_live_document_counts
from celery_app import app
from tasks.base import get_supabase, get_active_companies, build_adapter, task_lock, locked_task, automation_paused_for
from app.scheduler.morning_briefing import generate_morning_briefing
from app.scheduler.dashboard_snapshot import compute_dashboard_payload, store_snapshot
from app.scheduler.briefing_figures import read_briefing_figures, sales_sentence
from app.utils.company_date import company_today
from app.scheduler.briefing_alerts import (
    alerts_to_text,
    build_briefing_alerts,
    load_alert_history,
    save_alert_history,
)
from app.intelligence.alert_relevance import load_company_weights
from app.scheduler.alert_routing import held_alerts_for_briefing, held_alerts_to_text

log = logging.getLogger(__name__)
_CLAIM_SECONDS = 36 * 60 * 60


def _redis():
    import redis
    return redis.from_url(get_settings().redis_url, decode_responses=True)


def _claim_key(company_id: str, due) -> str:
    return f"morning_briefing_queued:{company_id}:{due.isoformat()}"


def _release_todays_claim(company: dict) -> None:
    due = briefing_due_date(company, datetime.now(timezone.utc))
    if due is None:
        return
    try:
        _redis().delete(_claim_key(company["id"], due))
    except Exception:
        log.warning("Morning briefing claim not released")


@app.task(name="tasks.morning_briefing.dispatch_due_briefings")
@locked_task("morning_briefing_dispatch", ttl_seconds=600)
def dispatch_due_briefings() -> dict:
    """Runs every 15 minutes; queues each company once when its 6 AM arrives."""
    now = datetime.now(timezone.utc)
    cache = _redis()
    queued = 0
    for company in get_active_companies(get_supabase()):
        due = briefing_due_date(company, now)
        if due is None:
            continue
        claim = _claim_key(company["id"], due)
        claimed = False
        try:
            claimed = bool(cache.set(claim, "1", nx=True, ex=_CLAIM_SECONDS))
            if not claimed:
                continue
            send_morning_briefing_all.apply_async(
                kwargs={"company_id": company["id"]}, expires=3 * 60 * 60)
            queued += 1
        except Exception as exc:
            log.error("Morning briefing not queued for %s: %s", company["id"], type(exc).__name__)
            if claimed:
                try:
                    cache.delete(claim)  # let the next run try again
                except Exception:
                    log.warning("Morning briefing claim not released")
    return {"queued": queued}


async def _dashboard_payload(adapter, company: dict) -> dict:
    payload = await compute_dashboard_payload(adapter)
    if collects_live_document_counts(get_settings(), company):
        payload["finance_document_coverage"] = await read_finance_document_coverage(adapter)
    return payload


@app.task(name="tasks.morning_briefing.send_morning_briefing_all", bind=True, max_retries=2)
@locked_task(lambda self, company_id=None: f"morning_briefing_{company_id}" if company_id else "morning_briefing", ttl_seconds=3600)
def send_morning_briefing_all(self, company_id: str | None = None):
    """
    Generate morning briefings for all active companies (or a single company
    when company_id is provided for on-demand refresh).
    Also computes and stores the dashboard_summary snapshot so employees
    read from the cache for the rest of the day instead of hitting QB.
    """
    db = get_supabase()
    companies = get_active_companies(db)
    if company_id:
        companies = [c for c in companies if c["id"] == company_id]

    for company in companies:
        if automation_paused_for(db, company["id"], "morning_briefing"):
            continue
        try:
            adapter = build_adapter(company)
            # Needed to read inventory sell rates for the snapshot below.
            adapter.set_db(db)

            # Compute dashboard KPIs (expensive QB calls happen here, once per company)
            dashboard_payload = asyncio.run(_dashboard_payload(adapter, company))

            # Persist as the shared dashboard snapshot — all employees read this
            store_snapshot(db, company["id"], "dashboard_summary", dashboard_payload)

            # This year against last year and who is overdue, for the email's charts.
            figures = None
            try:
                figures = asyncio.run(read_briefing_figures(adapter, company_today(db, company["id"])))
            except Exception:
                log.warning("Briefing charts skipped for %s", company["id"])
            # Build text summary for the briefing email
            data_summary = _payload_to_text(dashboard_payload, company["name"], sales_sentence(figures))
            if figures and figures["overdue"]:
                # Said outright, so invoices are not mistaken for customers.
                data_summary += f"\nThe overdue invoices belong to {figures['overdue']['customers']} customers."

            # Proactive alerts: merge duplicates and mark what is new since
            # the last briefing vs. still open. Nothing is hidden.
            alert_result = None
            try:
                now = datetime.now(timezone.utc)
                alert_result = build_briefing_alerts(
                    dashboard_payload.get("inventory_alerts", []),
                    company_id=company["id"],
                    now=now,
                    history=load_alert_history(db, company["id"], now=now),
                    relevance_weights=load_company_weights(db, company["id"], now=now),
                )
                data_summary = (
                    f"{data_summary}\n\n"
                    f"{alerts_to_text(alert_result, company.get('preferred_language') or 'English')}"
                )
            except Exception:
                log.warning("Briefing alert section skipped for %s", company["id"])
            # Routine alerts held during quiet hours wait for this briefing.
            held_text = held_alerts_to_text(
                held_alerts_for_briefing(db, company["id"], now=datetime.now(timezone.utc)))
            if held_text:
                data_summary = f"{data_summary}\n\n{held_text}"

            from app.leadership.briefing import leadership_briefing_additions
            data_summary, briefed_findings = leadership_briefing_additions(
                db, company["id"], data_summary,
            )
            # Pricing health + cost creep from stored results (no QB calls).
            try:
                from app.scheduler.pricing_health import pricing_briefing_section
                pricing_text = pricing_briefing_section(db, company["id"])
                if pricing_text:
                    data_summary = f"{data_summary}\n\n{pricing_text}"
            except Exception:
                log.warning("Briefing pricing section skipped")

            # Switched off in Settings: still written in the app, never emailed.
            email_on = company.get("morning_briefing_enabled") is not False
            asyncio.run(
                generate_morning_briefing(
                    company_id=company["id"],
                    company_name=company["name"],
                    preferred_language=company.get("preferred_language", "English"),
                    data_summary=data_summary,
                    recipient_email=(company.get("alert_email") or "") if email_on else "",
                    figures=figures,
                    inventory_alerts=dashboard_payload.get("inventory_alerts"),
                )
            )
            # Only after the briefing was produced: remember what it reported.
            if alert_result is not None:
                save_alert_history(db, company["id"], alert_result)
            # Short summary by SMS / WhatsApp to leaders who chose those channels.
            _send_briefing_text(db, company["id"], alert_result)
            if briefed_findings:
                try:
                    from app.leadership.research import mark_briefed
                    mark_briefed(db, company["id"], briefed_findings)
                except Exception:
                    log.warning("Briefing research findings not marked as shown")
            log.info(
                "Morning briefing + dashboard snapshot stored for company %s",
                company["id"],
            )
        except Exception as e:
            log.error("Morning briefing failed for %s: %s", company["id"], type(e).__name__)
            # QuickBooks may be back in a few minutes. Giving the claim back
            # lets the next 15-minute check try again, until 9 AM local time.
            _release_todays_claim(company)


def _send_briefing_text(db, company_id: str, alert_result) -> None:
    """Best effort: a failed text never affects the briefing itself."""
    from app.alert_delivery.company_alerts import (
        briefing_key, briefing_text_builder, send_company_text_alert,
    )

    try:
        now = datetime.now(timezone.utc)
        asyncio.run(send_company_text_alert(
            db, company_id=company_id, alert_type="morning_briefing", severity="routine",
            idempotency_key=briefing_key(now), build_text=briefing_text_builder(alert_result),
            now=now,
        ))
    except Exception as exc:
        log.warning("Briefing text not sent for %s: %s", company_id, type(exc).__name__)


def _payload_to_text(payload: dict, company_name: str, sales_text: str | None = None) -> str:
    """Convert the dashboard payload into plain facts for the briefing writer."""
    accounts = payload.get("accounts")
    if not isinstance(accounts, dict):
        return "Data unavailable for briefing."
    lines = [
        f"Customers: {accounts.get('total', 0)} in total.",
        *(f"  {label}: {accounts.get(key, 0)}" for key, label in (
            ("healthy", "Healthy"), ("slowing", "Slowing"), ("at_risk", "At risk"),
            ("dormant", "Dormant"), ("unknown", "Not scored"))),
    ]
    sales = payload.get("sales_30d")
    if sales_text:
        lines.append(sales_text)
    elif isinstance(sales, (int, float)) and not isinstance(sales, bool):
        lines.append(f"Sales in the last 30 days, before tax and after returns: ${sales:,.2f}.")
    else:
        lines.append("Sales total unavailable; do not state one.")
    overdue = payload.get("receivables_overdue")
    if isinstance(overdue, dict):
        lines.append(f"Overdue customer invoices: {overdue['count']}, worth ${Decimal(overdue['amount']):,.2f}.")
    else:
        lines.append("Overdue total unavailable; do not state one.")
    alerts = payload.get("inventory_alerts") or []
    lines.append(f"Products needing attention: {len(alerts)}.")
    for item in alerts[:10]:
        weeks = item.get("weeks_remaining")
        cover = f", about {weeks:.1f} weeks left" if weeks is not None else ""
        lines.append(f"  {item.get('product_name')}: {str(item.get('stock_status')).replace('_', ' ')}{cover}")
    if payload.get("inventory_count_errors"):
        lines.append(f"Products whose count needs checking (below zero): {payload['inventory_count_errors']}.")
    if payload.get("inventory_unassessed"):
        lines.append(f"Products not assessed: {payload['inventory_unassessed']}. Do not call all stock healthy.")
    return "\n".join(lines)
