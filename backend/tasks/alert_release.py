"""Release routine alerts held during users' quiet hours (every 15 minutes).

Only rows a user's own quiet-hours setting created exist; with no quiet hours
configured this task finds nothing and sends nothing.
"""
import asyncio
import logging

from celery_app import app
from tasks.base import get_supabase, locked_task

log = logging.getLogger(__name__)


@app.task(name="tasks.alert_release.release_due", bind=True, max_retries=1)
@locked_task("alert_release", ttl_seconds=600)
def release_due(self):
    from app.scheduler.alert_routing import release_due_alerts

    summary = asyncio.run(release_due_alerts(get_supabase()))
    log.info("Held alerts: %d due, %d released, %d users notified",
             summary["due"], summary["released"], summary["users_notified"])
    return summary
