"""Team Link sweep — expiry, one reminder, opt-in urgent escalation, busy release.

Runs every 15 minutes (beat schedule in celery_app.py). Idempotent: every
update is a compare-and-set on the request's current status/columns.
"""
import logging

from celery_app import app
from tasks.base import get_supabase, locked_task

log = logging.getLogger(__name__)


@app.task(name="tasks.team_link_sweep.run", bind=True, max_retries=1)
@locked_task("team_link_sweep", ttl_seconds=900)
def run(self):
    from app.team_link.service import sweep

    summary = sweep(get_supabase())
    log.info("Team Link sweep complete: %s", summary)
    return summary
