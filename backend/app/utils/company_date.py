"""Today's date where the company is.

The servers run on UTC, which is already tomorrow in New York from 7 or 8 PM.
Due dates, "days late" and report periods must use the company's own day.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone

log = logging.getLogger(__name__)


def company_today(db, company_id: str | None, *, now: datetime | None = None) -> date:
    """The company's local date. Falls back to the default time zone; never fails."""
    from app.scheduler.briefing_schedule import company_zone

    row: dict = {}
    if db is not None and company_id:
        try:
            found = db.table("companies").select("id,timezone").eq("id", company_id).limit(1).execute().data
            if isinstance(found, list) and found and isinstance(found[0], dict):
                row = found[0]
        except Exception:
            log.warning("Company time zone lookup failed; using the default")
    return (now or datetime.now(timezone.utc)).astimezone(company_zone(row)).date()
