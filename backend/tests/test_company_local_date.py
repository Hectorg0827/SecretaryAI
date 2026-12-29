"""Finance and Sales Desk use the company's own day, not the server's UTC day."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.utils.company_date import company_today

EVENING = datetime(2026, 12, 29, 1, 50, tzinfo=timezone.utc)  # 8:50 PM December 28 in New York


class _DB:
    def __init__(self, rows=None, fail=False):
        self.rows, self.fail, self.filters = rows or [], fail, []

    def table(self, name):
        assert name == "companies"
        return self

    def select(self, *_):
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def limit(self, *_):
        return self

    def execute(self):
        if self.fail:
            raise RuntimeError("down")
        return SimpleNamespace(data=self.rows)


@pytest.mark.parametrize("zone,expected", [
    ("America/New_York", date(2026, 12, 28)),
    ("America/Los_Angeles", date(2026, 12, 28)),
    ("Europe/Madrid", date(2026, 12, 29)),
    ("not/a-zone", date(2026, 12, 28)),
    (None, date(2026, 12, 28)),
])
def test_uses_the_company_time_zone(zone, expected):
    db = _DB([{"id": "c1", "timezone": zone}])
    assert company_today(db, "c1", now=EVENING) == expected
    assert db.filters == [("id", "c1")]


@pytest.mark.parametrize("db,company", [(_DB(fail=True), "c1"), (_DB([]), "c1"), (None, None)])
def test_falls_back_instead_of_failing(db, company):
    assert company_today(db, company, now=EVENING) == date(2026, 12, 28)
