"""When a new price can start in a state that requires price posting.

New York (ABC Law 101-b): prices to retailers are filed by the 5th for the
following month; prices to wholesalers by the 25th for the second month after.
Prices start on the 1st. Other states start on the change date and the
deadline shown is that day: check the state's own calendar.
"""
from __future__ import annotations

from datetime import date, timedelta

NY_SOURCE = "https://www.nysenate.gov/legislation/laws/ABC/101-B"


def _month(day: date, plus: int) -> date:
    index = day.year * 12 + day.month - 1 + plus
    return date(index // 12, index % 12 + 1, 1)


def ny_deadline(price_month: date, posting_type: str) -> date:
    if posting_type == "wholesale":
        return _month(price_month, -2).replace(day=25)
    return _month(price_month, -1).replace(day=5)


def plan(state: str, *, wanted: date, today: date, posting_states: list[str], ny_type: str) -> tuple[date, date | None]:
    """(first day the price can apply, posting deadline or None)."""
    start = max(wanted, today)
    if state not in posting_states:
        return start, None
    if state != "NY":
        return start, start
    month = start.replace(day=1) if start.day == 1 else _month(start, 1)
    while ny_deadline(month, ny_type) < today:
        month = _month(month, 1)
    return month, ny_deadline(month, ny_type)


def days_before(day: date, count: int, *, not_before: date) -> date:
    return max(day - timedelta(days=count), not_before)
