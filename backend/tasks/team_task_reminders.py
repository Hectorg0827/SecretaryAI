"""Hourly in-app reminders for team tasks (no outbound email or SMS)."""
import logging

from celery_app import app
from tasks.base import get_supabase, locked_task

log = logging.getLogger(__name__)


@app.task(name="tasks.team_task_reminders.send_all", bind=True, max_retries=1)
@locked_task("team_task_reminders", ttl_seconds=3000)
def send_all(self):
    from app.scheduler.team_task_reminders import send_due_reminders

    summary = send_due_reminders(get_supabase())
    log.info("Team task reminders: %s", summary)
    return summary
