"""Morning briefing: 6 AM on weekdays in each company's own time zone."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

import tasks.morning_briefing as mb
from app.api.settings import CompanySettings
from app.scheduler.briefing_schedule import briefing_due_date


@contextmanager
def _fake_lock(*_a, **_k):
    yield True


def _utc(day, hour, minute=0, month=12):
    return datetime(2026, month, day, hour, minute, tzinfo=timezone.utc)


# 2026-12-21 is a Monday.
@pytest.mark.parametrize(("zone", "now", "due"), [
    ("America/New_York", _utc(21, 11), date(2026, 12, 21)),
    ("America/New_York", _utc(21, 10, 45), None),        # 5:45 AM
    ("America/New_York", _utc(21, 7), None),             # the old 7 AM UTC = 2 AM
    ("America/New_York", _utc(20, 10, month=7), date(2026, 7, 20)),  # summer time
    ("America/Los_Angeles", _utc(21, 14), date(2026, 12, 21)),
    ("America/Los_Angeles", _utc(21, 11), None),
    ("Asia/Kolkata", _utc(21, 0, 30), date(2026, 12, 21)),   # half-hour zone
    ("Asia/Kathmandu", _utc(21, 0, 15), date(2026, 12, 21)),  # 45-minute zone
    ("Australia/Sydney", _utc(20, 19), date(2026, 12, 21)),   # Sunday UTC, Monday there
    ("Australia/Sydney", _utc(25, 19), None),                  # Friday UTC, Saturday there
    ("America/New_York", _utc(19, 11), None),                  # Saturday
    ("America/New_York", _utc(21, 13, 45), date(2026, 12, 21)),  # catch-up, 8:45 AM
    ("America/New_York", _utc(21, 14), None),                  # too late, 9 AM
    ("Not/AZone", _utc(21, 11), date(2026, 12, 21)),           # falls back to New York
    (None, _utc(21, 11), date(2026, 12, 21)),
])
def test_due_only_at_six_local_on_weekdays(zone, now, due):
    assert briefing_due_date({"id": "c", "timezone": zone}, now) == due


class _Cache:
    def __init__(self):
        self.keys = {}

    def set(self, key, value, *, nx, ex):
        if key in self.keys:
            return None
        self.keys[key] = value
        return True

    def delete(self, key):
        self.keys.pop(key, None)


def _dispatch(cache, companies, now, send):
    clock = MagicMock()
    clock.now.return_value = now
    with patch.object(mb, "task_lock", _fake_lock), patch.object(mb, "datetime", clock), \
         patch.object(mb, "_redis", return_value=cache), patch.object(mb, "get_supabase"), \
         patch.object(mb, "get_active_companies", return_value=companies), \
         patch.object(mb.send_morning_briefing_all, "apply_async", send):
        return mb.dispatch_due_briefings.run()


def test_each_company_is_queued_once_at_its_own_six_am():
    cache, send = _Cache(), MagicMock()
    companies = [{"id": "ny", "timezone": "America/New_York"},
                 {"id": "la", "timezone": "America/Los_Angeles"}]
    for hour in range(24):
        for minute in (0, 15, 30, 45):
            _dispatch(cache, companies, _utc(21, hour, minute), send)
    assert [c.kwargs["kwargs"]["company_id"] for c in send.call_args_list] == ["ny", "la"]


def test_failed_queueing_is_retried_and_does_not_block_other_companies():
    cache = _Cache()
    companies = [{"id": "a", "timezone": "America/New_York"},
                 {"id": "b", "timezone": "America/New_York"}]
    assert _dispatch(cache, companies, _utc(21, 11),
                     MagicMock(side_effect=[RuntimeError("down"), None])) == {"queued": 1}
    retry = MagicMock()
    assert _dispatch(cache, companies, _utc(21, 11, 15), retry) == {"queued": 1}
    assert retry.call_args.kwargs["kwargs"] == {"company_id": "a"}


def test_schedule_checks_often_enough_for_every_time_zone():
    import celery_app
    entry = celery_app.app.conf.beat_schedule["morning-briefing"]
    assert entry["task"] == mb.dispatch_due_briefings.name
    assert entry["schedule"].minute == {0, 15, 30, 45}
    assert len(entry["schedule"].hour) == 24 and len(entry["schedule"].day_of_week) == 7


@pytest.mark.parametrize(("setting", "recipient"), [
    (True, "owner@example.com"), (None, "owner@example.com"), (False, ""),
])
def test_switched_off_briefing_is_not_emailed_but_dashboard_still_refreshes(setting, recipient):
    company = {"id": "c", "name": "Co", "alert_email": "owner@example.com",
               "morning_briefing_enabled": setting}
    generate = AsyncMock(return_value="briefing")
    with patch.object(mb, "task_lock", _fake_lock), patch.object(mb, "get_supabase"), \
         patch.object(mb, "automation_paused_for", return_value=False), \
         patch.object(mb, "get_active_companies", return_value=[company]), \
         patch.object(mb, "build_adapter"), \
         patch.object(mb, "compute_dashboard_payload", AsyncMock(return_value={"accounts": {}})), \
         patch.object(mb, "store_snapshot") as store, \
         patch.object(mb, "load_alert_history", return_value={}), \
         patch.object(mb, "save_alert_history"), \
         patch.object(mb, "generate_morning_briefing", generate):
        mb.send_morning_briefing_all.run(company_id="c")
    store.assert_called_once()
    assert generate.await_args.kwargs["recipient_email"] == recipient


def test_settings_accepts_only_real_time_zones():
    assert CompanySettings(timezone="America/Chicago").timezone == "America/Chicago"
    for bad in ("", "EST5EDT; drop", "../etc/passwd", "Mars/Base"):
        with pytest.raises(ValidationError):
            CompanySettings(timezone=bad)
