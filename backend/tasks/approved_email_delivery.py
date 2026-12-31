"""Send approved drafts (customer replies, purchase orders, payment reminders).

Runs every 2 minutes from Celery beat. Each run sends the approved emails that
are due, exactly once each; see app/workflows/approved_email_worker.py for the
safety checks. Nothing is sent unless the server is set up for it:

* production: SECRETARYAI_DEPLOYMENT_ENV=production and the platform live-email
  switch (SECRETARYAI_EMAIL_DELIVERY_MODE=live and
  SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED=1, the same switch the morning
  briefing email uses);
* staging: additionally SECRETARYAI_STAGING_EMAIL_PILOT_ENABLED=1 and exactly
  one test mailbox in SECRETARYAI_STAGING_EMAIL_RECIPIENT, which the database
  allowlist must also contain;
* both: the dedicated execution database credential
  SECRETARYAI_EXECUTION_DATABASE_URL (role secretary_executor).

Until then approved emails simply stay queued; nothing is lost.
"""
import asyncio
import logging
import os
import socket
from typing import Optional

from celery_app import app
from tasks.base import build_adapter, get_supabase, locked_task

log = logging.getLogger(__name__)


def delivery_target() -> tuple[bool, Optional[str], str]:
    """(enabled, staging recipient or None, plain reason)."""
    live = (os.getenv("SECRETARYAI_EMAIL_DELIVERY_MODE", "").strip().lower() == "live"
            and os.getenv("SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED", "").strip() == "1")
    if not live:
        return False, None, "live email switch is off"
    env = os.getenv("SECRETARYAI_DEPLOYMENT_ENV", "").strip().lower()
    if env == "production":
        return True, None, "production"
    if env == "staging":
        recipient = os.getenv("SECRETARYAI_STAGING_EMAIL_RECIPIENT", "").strip()
        if (os.getenv("SECRETARYAI_STAGING_EMAIL_PILOT_ENABLED") == "1" and recipient
                and not any(ch in recipient for ch in ",; \t\r\n")):
            return True, recipient, "staging test mailbox only"
        return False, None, "staging needs one allowlisted test mailbox"
    return False, None, "not a production or staging server"


@app.task(name="tasks.approved_email_delivery.deliver_due", bind=True, max_retries=0)
@locked_task("approved_email_delivery", ttl_seconds=600)
def deliver_due(self):
    from app.workflows.approved_email_worker import (
        company_mailbox_sender, deliver_due_approved_emails,
    )
    from app.workflows.execution_gateway import (
        ExecutionDatabaseUnavailable, PostgresDurableGateway,
    )

    enabled, staging_recipient, why = delivery_target()
    if not enabled:
        log.info("Approved email delivery skipped: %s", why)
        return {"skipped": True, "reason": why}
    try:
        gateway = PostgresDurableGateway.from_environment()
    except ExecutionDatabaseUnavailable:
        log.warning("Approved email delivery skipped: execution database not configured")
        return {"skipped": True, "reason": "execution database not configured"}

    db = get_supabase()
    worker_id = f"celery:{socket.gethostname()}:{os.getpid()}"[:120]
    try:
        summary = asyncio.run(deliver_due_approved_emails(
            gateway=gateway, db=db, worker_id=worker_id,
            send_email=company_mailbox_sender(db, build_adapter),
            staging_recipient=staging_recipient,
        ))
    except ExecutionDatabaseUnavailable:
        log.error("Approved email delivery: execution database unavailable")
        return {"skipped": True, "reason": "execution database unavailable"}
    log.info("Approved email delivery: %s", summary)
    return summary
