"""When a company's morning briefing is due: 6 AM on weekdays, in its own time zone."""
from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.scheduler.alert_routing import valid_timezone

log = logging.getLogger(__name__)

BRIEFING_HOUR = 6
# If the servers were down at 6 AM, still send the briefing until this hour.
CATCH_UP_UNTIL_HOUR = 9
# Same as the companies.timezone column default.
DEFAULT_TIMEZONE = "America/New_York"


def company_zone(company: dict) -> ZoneInfo:
    name = company.get("timezone")
    if valid_timezone(name):
        return ZoneInfo(name)
    if name:
        log.warning("Company %s has an unknown time zone; using %s",
                    company.get("id"), DEFAULT_TIMEZONE)
    return ZoneInfo(DEFAULT_TIMEZONE)


def briefing_due_date(company: dict, now: datetime) -> date | None:
    """The company's local date if its briefing is due at ``now``, else None."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(company_zone(company))
    if local.weekday() >= 5 or not BRIEFING_HOUR <= local.hour < CATCH_UP_UNTIL_HOUR:
        return None
    return local.date()
