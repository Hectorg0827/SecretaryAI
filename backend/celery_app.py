"""
Celery application — background task queue and beat scheduler.
Start worker:  celery -A celery_app worker -l info
Start beat:    celery -A celery_app beat -l info
Combined:      celery -A celery_app worker --beat -l info -S celery.beat.PersistentScheduler
"""
from celery import Celery
from celery.schedules import crontab
from kombu import Queue

from app.config import get_settings
from app.utils.log_safety import configure_safe_transport_logging

configure_safe_transport_logging()
settings = get_settings()

app = Celery(
    "secretaryai",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=[
        "tasks.overnight",
        "tasks.morning_briefing",
        "tasks.dashboard_refresh",
        "tasks.weekly_report",
        "tasks.sync_check",
        "tasks.account_health",
        "tasks.inventory_alerts",
        "tasks.file_ingestion",
        "tasks.workflow_runner",
        "tasks.proactive_insights",
        "tasks.compliance_alerts",
        "tasks.compliance_desk",
        "tasks.qbo_token_refresh",
        "tasks.workflow_reaper",
        "tasks.connector_health",
        "tasks.ingestion_scheduler",
        "tasks.cu_worker",
        "tasks.alert_release",
        "tasks.team_task_reminders",
        "tasks.leadership",
        "tasks.team_link_sweep",
        "tasks.vessel_tracking",
        "tasks.pricing_health",
        "tasks.pricing_desk",
        "tasks.cash_alerts",
        "tasks.bill_backs",
        "tasks.supplier_orders",
        "tasks.approved_email_delivery",
        "tasks.mail_monitor",
        "tasks.order_collection",
        "tasks.sales_copy",
    ],
)

app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,           # Only ack after task completes (safer)
    worker_prefetch_multiplier=1,  # Don't prefetch — tasks can be slow
    result_expires=3600,
    # A worker started without --queues reads every queue listed here. Without
    # this list it read only "celery", so refreshes asked for by QuickBooks sat
    # in "dashboard_refresh" and no worker ever picked them up.
    task_default_queue="celery",
    task_queues=[Queue("celery"), Queue("dashboard_refresh")],
)

# ─── Beat schedule ─────────────────────────────────────────────────────────────
# Alias used by app/api/actions.py and app/api/webhooks.py
celery_app = app

# ─── Beat schedule ─────────────────────────────────────────────────────────────
app.conf.beat_schedule = {
    "lola-assignments": {
        "task": "tasks.leadership.check_assignments",
        "schedule": crontab(minute="*/15"),
    },
    "mail-monitor": {
        "task": "tasks.mail_monitor.dispatch",
        "schedule": crontab(minute="*/10"),
    },
    # Gather orders into order entry at each company's own times (1 PM and 4 PM to start)
    "order-collection": {
        "task": "tasks.order_collection.dispatch",
        "schedule": crontab(minute="*/5"),
    },
    # Full overnight scan — 2 AM UTC every night
    "overnight-scan": {
        "task": "tasks.overnight.run_overnight_scan_all_companies",
        "schedule": crontab(hour=2, minute=0),
    },
    # Morning briefing — weekdays at 6 AM in each company's own time zone.
    # Checked every 15 minutes because some zones are 30 or 45 minutes off UTC.
    "morning-briefing": {
        "task": "tasks.morning_briefing.dispatch_due_briefings",
        "schedule": crontab(minute="*/15"),
    },
    # Weekly leadership report — Sunday 6 AM UTC
    "weekly-report": {
        "task": "tasks.weekly_report.send_weekly_report_all",
        "schedule": crontab(hour=6, minute=0, day_of_week="sun"),
    },
    # Sync health check — every 4 hours
    "sync-check": {
        "task": "tasks.sync_check.run_sync_check_all",
        "schedule": crontab(minute=0, hour="*/4"),
    },
    # Account health refresh — every night at midnight
    "account-health-refresh": {
        "task": "tasks.account_health.refresh_all",
        "schedule": crontab(hour=0, minute=30),
    },
    # Inventory alert check — every 6 hours
    "inventory-alerts": {
        "task": "tasks.inventory_alerts.check_all",
        "schedule": crontab(minute=0, hour="*/6"),
    },
    # File ingestion — every 30 minutes
    "file-ingestion": {
        "task": "tasks.file_ingestion.ingest_watched_files_all",
        "schedule": crontab(minute="*/30"),
    },
# Workflow runner — every hour
    "workflow-runner": {
        "task": "tasks.workflow_runner.run_all",
        "schedule": crontab(minute=0),
    },
    # Proactive insights — 8 AM UTC daily
    "proactive-insights": {
        "task": "tasks.proactive_insights.generate_all",
        "schedule": crontab(hour=8, minute=0),
    },
    # Compliance alert check — 8:15 AM UTC daily
    "compliance-alerts": {
        "task": "tasks.compliance_alerts.check_all",
        "schedule": crontab(hour=8, minute=15),
    },
    # Compliance desk: finished tax reports and new products — daily 12:50 PM UTC
    "compliance-desk": {
        "task": "tasks.compliance_desk.daily_all",
        "schedule": crontab(hour=12, minute=50),
    },
    # QBO token refresh — every 50 minutes to keep access tokens fresh
    "qbo-token-refresh": {
        "task": "tasks.qbo_token_refresh.refresh_expiring_tokens",
        "schedule": crontab(minute="*/50"),
    },
    # Team task reminders — hourly, in-app history entries only (no email/SMS)
    "team-task-reminders": {
        "task": "tasks.team_task_reminders.send_all",
        "schedule": crontab(minute=20),
    },
    # Workflow reaper — every 30 minutes, fails stuck runs
    "workflow-reaper": {
        "task": "tasks.workflow_reaper.reap_stuck_runs",
        "schedule": crontab(minute="*/30"),
    },
    # Team Link — every 15 minutes: expiry, one reminder, opt-in escalation
    "team-link-sweep": {
        "task": "tasks.team_link_sweep.run",
        "schedule": crontab(minute="*/15"),
    },
    # Connector health — every 5 minutes, marks stale connectors
    "connector-health": {
        "task": "tasks.connector_health.check_all",
        "schedule": crontab(minute="*/5"),
    },
    # Hardened ingestion scheduler — every 15 minutes, dedup-safe
    "ingestion-scheduler": {
        "task": "tasks.ingestion_scheduler.run",
        "schedule": crontab(minute="*/15"),
    },
    # CU worker — every 2 minutes, processes one pending CU job per company
    "cu-worker": {
        "task": "tasks.cu_worker.process_pending_jobs",
        "schedule": crontab(minute="*/2"),
    },
    # Held alerts — every 15 minutes, releases routine alerts after quiet hours
    "alert-release": {
        "task": "tasks.alert_release.release_due",
        "schedule": crontab(minute="*/15"),
    },
    # Watch-item research — 5:20 AM UTC daily; the task itself does nothing
    # unless RESEARCH_WATCH_ENABLED is true. Items are checked per their frequency.
    "leadership-research-watch": {
        "task": "tasks.leadership.run_research_watch_all",
        "schedule": crontab(hour=5, minute=20),
    },
    # Monthly portfolio health report — 1st of the month, 6:40 AM UTC (stored in-app only)
    "leadership-portfolio-report": {
        "task": "tasks.leadership.monthly_portfolio_report_all",
        "schedule": crontab(hour=6, minute=40, day_of_month=1),
    },
    # Ocean container ETA poll — every 6 hours; no-op unless explicitly enabled
    "vessel-tracking": {
        "task": "tasks.vessel_tracking.poll_all",
        "schedule": crontab(minute=20, hour="*/6"),
    },
    # Pricing health report for the month that ended — 1st of month, 5:10 AM UTC
    "pricing-health-monthly": {
        "task": "tasks.pricing_health.monthly_report_all",
        "schedule": crontab(day_of_month=1, hour=5, minute=10),
    },
    # Monthly law, tax, tariff and fee review — 1st of the month, 7:15 AM UTC
    "pricing-desk-monthly-review": {
        "task": "tasks.pricing_desk.monthly_review_all",
        "schedule": crontab(day_of_month=1, hour=7, minute=15),
    },
    # Late rate-change steps, price postings and QuickBooks sync — daily 12:10 PM UTC
    "pricing-desk-follow-up": {
        "task": "tasks.pricing_desk.follow_up_all",
        "schedule": crontab(hour=12, minute=10),
    },
    # Low-cash warning from QuickBooks bank balances — daily 8:25 AM UTC.
    # Only companies that set a minimum cash amount; at most once a day each.
    "cash-alerts": {
        "task": "tasks.cash_alerts.check_all",
        "schedule": crontab(hour=8, minute=25),
    },
    # Approved drafts (customer replies, purchase orders, payment reminders):
    # every 2 minutes send the approved emails that are due, once each.
    # Does nothing until the server's live-email switch and the execution
    # database credential are set (see tasks/approved_email_delivery.py).
    "approved-email-delivery": {
        "task": "tasks.approved_email_delivery.deliver_due",
        "schedule": crontab(minute="*/2"),
    },
    # Cost creep check from stored shipment costs — daily 5:40 AM UTC (DB only)
    "pricing-cost-creep": {
        "task": "tasks.pricing_health.cost_creep_all",
        "schedule": crontab(hour=5, minute=40),
    },
    # Bill-back deadlines, late suppliers and missing arrangements — daily 12:40 PM UTC
    "bill-backs-daily": {
        "task": "tasks.bill_backs.daily_all",
        "schedule": crontab(hour=12, minute=40),
    },
    # Follow-ups for supplier proformas that are late (drafts for approval) — daily 12:50 PM UTC
    "supplier-orders-daily": {
        "task": "tasks.supplier_orders.daily_all",
        "schedule": crontab(hour=12, minute=50),
    },
    # First download of the saved sales copy: 7:20 AM UTC is the middle of the night in the US.
    # Does nothing until SALES_COPY_COMPANY_IDS names a company, and once per company.
    "sales-copy-fill": {
        "task": "tasks.sales_copy.fill_all",
        "schedule": crontab(hour=7, minute=20),
    },
}
