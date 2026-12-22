"""Lola alert actions, learning, findings format, quiet hours and urgency routing."""
from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from lola_alert_fakes import FakeDB

from app.api import alert_actions as aa
from app.intelligence.alert_relevance import compute_weights, rank_items
from app.intelligence.finding_format import (
    format_compliance_alert, format_feed_event, safe_official_url,
)
from app.scheduler import alert_routing as ar
from app.scheduler.briefing_alerts import build_briefing_alerts

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
CO, OTHER = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
OWNER = {"sub": "u-owner", "company_id": CO, "role": "owner"}
REP = {"sub": "u-rep", "company_id": CO, "role": "sales_rep"}
VIEWER = {"sub": "u-view", "company_id": CO, "role": "viewer"}


def tap(alert_type, action, days_ago=1):
    return {"alert_type": alert_type, "action": action,
            "created_at": (NOW - timedelta(days=days_ago)).isoformat()}


def feed_event(eid="ev1", company=CO, **kw):
    row = {"id": eid, "company_id": company, "event_type": "dormant_account",
           "title": "Acme Bar stopped ordering", "body": "No order in 45 days",
           "priority": "medium", "action_label": "Draft Outreach",
           "action_type": "draft_customer_email",
           "action_data": {"account_name": "Acme Bar"}, "entity_id": "Acme Bar",
           "is_read": False, "is_dismissed": False, "created_at": "2026-12-20T10:00:00+00:00"}
    row.update(kw)
    return row


def run(coro):
    return asyncio.run(coro)


# ── Learning ────────────────────────────────────────────────────────────────

def test_weights_are_deterministic_decimal_and_clamped():
    taps = [tap("low_stock", "not_relevant")] * 5 + [tap("dormant_account", "do_it")] * 6
    taps += [tap("overdue_invoice", "edit"), tap("overdue_invoice", "not_relevant"),
             tap("overdue_invoice", "snooze"), tap("overdue_invoice", "tell_me_more")]
    w = compute_weights(taps, now=NOW)
    assert w["low_stock"].weight == Decimal("0.25") and w["low_stock"].at_floor
    assert w["dormant_account"].weight == Decimal("2.00")
    assert w["overdue_invoice"].weight == Decimal("1.00") and w["overdue_invoice"].other == 2
    assert isinstance(w["low_stock"].weight, Decimal)
    assert "not relevant 5 times" in w["low_stock"].explanation()
    assert compute_weights(list(reversed(taps)), now=NOW) == w


def test_old_future_and_bad_taps_are_ignored():
    taps = [tap("x", "not_relevant", days_ago=91), tap("x", "not_relevant", days_ago=-1),
            {"alert_type": "x", "action": "hack", "created_at": NOW.isoformat()},
            {"alert_type": "x", "action": "do_it", "created_at": "2026-12-20T10:00:00"}]
    assert compute_weights(taps, now=NOW) == {}


def test_ranking_lowers_dismissed_types_but_never_hides_high_or_urgent():
    weights = compute_weights([tap("low_stock", "not_relevant")] * 4
                              + [tap("dormant_account", "do_it")] * 2, now=NOW)
    items = [
        {"id": "a", "event_type": "low_stock", "priority": "medium", "created_at": "1"},
        {"id": "b", "event_type": "low_stock", "priority": "high", "created_at": "2"},
        {"id": "c", "event_type": "dormant_account", "priority": "medium", "created_at": "3"},
        {"id": "d", "event_type": "low_stock", "priority": "low", "created_at": "4", "urgent": True},
    ]
    shown, held = rank_items(items, weights, is_urgent=lambda i: i.get("urgent"))
    assert [i["id"] for i in shown] == ["c", "b", "d"]
    assert [i["id"] for i in held] == ["a"] and held[0]["relevance"]["held_back"] is True


def test_briefing_relevance_reorders_only_within_same_severity():
    alerts = [{"item_id": "1", "product_name": "Gin", "stock_status": "low", "weeks_remaining": 1.5},
              {"item_id": "2", "product_name": "Rum", "stock_status": "low", "weeks_remaining": 1.2},
              {"item_id": "3", "product_name": "Vodka", "stock_status": "out_of_stock"}]
    weights = compute_weights([tap("inventory_low", "do_it")] * 2
                              + [tap("inventory_out_of_stock", "not_relevant")] * 4, now=NOW)
    result = build_briefing_alerts(alerts, company_id=CO, now=NOW, relevance_weights=weights)
    assert result["new"][0]["severity"] == "critical"  # severity always wins over learning
    from app.scheduler.briefing_alerts import _order_by_relevance
    crafted = [{"anomaly_type": "a_type", "severity": "medium"},
               {"anomaly_type": "b_type", "severity": "medium"},
               {"anomaly_type": "c_type", "severity": "high"}]
    w = compute_weights([tap("a_type", "not_relevant")] * 2 + [tap("b_type", "do_it")], now=NOW)
    assert [a["anomaly_type"] for a in _order_by_relevance(crafted, w)] == ["c_type", "b_type", "a_type"]


# ── Finding format ──────────────────────────────────────────────────────────

def test_feed_finding_has_three_lines_and_record_link():
    f = format_feed_event(feed_event())
    assert f["what_happened"].startswith("Acme Bar stopped ordering")
    assert f["why_it_matters"] and f["suggested_step"] == "Draft Outreach."
    assert f["sources"][0]["url"] == "/accounts?focus=Acme%20Bar"
    assert f["needs_human_confirmation"] is False


def test_compliance_finding_needs_person_and_shows_only_https_official_link():
    f = format_compliance_alert({"id": "c1", "alert_type": "license_expiry", "item_name": "TX permit",
                                 "days_until": 10, "message": "Renew",
                                 "renewal_url": "https://www.tabc.texas.gov/"})
    assert f["needs_human_confirmation"] is True
    assert f["official_url"] == "https://www.tabc.texas.gov/"
    assert "Needs a person to confirm" in f["confirmation_note"]
    g = format_compliance_alert({"id": "c2", "alert_type": "x", "renewal_url": "javascript:alert(1)"})
    assert g["official_url"] is None and "No official link is on file" in g["confirmation_note"]
    assert safe_official_url("http://example.gov") is None


# ── Quiet hours and urgency ─────────────────────────────────────────────────

NY_NIGHT = ar.QuietHours(timezone="America/New_York", enabled=True,
                         start=time(20, 0), end=time(7, 0))


def test_quiet_window_is_timezone_aware_and_crosses_midnight():
    assert ar.is_quiet(NY_NIGHT, datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc))  # 22:00 NY
    assert not ar.is_quiet(NY_NIGHT, datetime(2026, 12, 22, 17, 0, tzinfo=timezone.utc))  # noon
    release = ar.next_release(NY_NIGHT, datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc))
    assert release == datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)  # 07:00 NY


def test_quiet_weekends_release_on_monday_morning():
    prefs = ar.QuietHours(timezone="UTC", enabled=True, weekends=True)
    sat = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
    assert ar.is_quiet(prefs, sat)
    assert ar.next_release(prefs, sat) == datetime(2026, 12, 28, 7, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("alert_type,data,expected", [
    ("container_late", {}, "urgent"),
    ("low_stock", {"weeks_remaining": "0.5"}, "urgent"),
    ("low_stock", {"weeks_remaining": "3"}, "routine"),
    ("compliance_alert", {"critical": 1}, "urgent"),
    ("compliance_alert", {"critical": 0, "warning": 2}, "routine"),
    ("license", {"expiry_date": "2026-12-22T12:00:00+00:00"}, "urgent"),
    ("license", {"days_until": 30}, "routine"),
    ("weekly_report_ready", {}, "routine"),
])
def test_urgency_rules(alert_type, data, expected):
    assert ar.classify_urgency(alert_type, data, now=NOW)[0] == expected


def _prefs_row(uid, **kw):
    row = {"user_id": uid, "company_id": CO, "timezone": "UTC", "quiet_hours_enabled": True,
           "quiet_start": "20:00", "quiet_end": "07:00", "quiet_weekends": False}
    row.update(kw)
    return row


def test_routine_alert_deferred_for_quiet_user_urgent_goes_now():
    night = datetime(2026, 12, 22, 23, 0, tzinfo=timezone.utc)
    db = FakeDB(lola_alert_preferences=[_prefs_row("u1")])
    routed = ar.route_recipients(db, CO, ["u1", "u2"], title="Report ready", body="b",
                                 data={"type": "weekly_report_ready"},
                                 alert_type="weekly_report_ready", now=night)
    assert routed["immediate"] == ["u2"] and routed["deferred"] == ["u1"]
    held = db.tables["lola_deferred_alerts"][0]
    assert held["release_at"] == "2026-12-23T07:00:00+00:00" and held["company_id"] == CO
    urgent = ar.route_recipients(db, CO, ["u1"], title="Stockout", body="b",
                                 data={"stock_status": "out_of_stock"}, alert_type="low_stock",
                                 now=night)
    assert urgent["immediate"] == ["u1"] and urgent["urgency"] == "urgent"


def test_routing_fails_loud_when_preferences_or_deferral_unavailable():
    night = datetime(2026, 12, 22, 23, 0, tzinfo=timezone.utc)
    db = FakeDB(lola_alert_preferences=[_prefs_row("u1")])
    db.fail_tables.add("lola_deferred_alerts")
    assert ar.route_recipients(db, CO, ["u1"], title="t", body="b", data={},
                               alert_type="x", now=night)["immediate"] == ["u1"]
    db2 = FakeDB()
    db2.fail_tables.add("lola_alert_preferences")
    assert ar.route_recipients(db2, CO, ["u1"], title="t", body="b", data={},
                               alert_type="x", now=night)["immediate"] == ["u1"]


def test_leader_push_honours_quiet_hours():
    from app.api.notifications import send_push_to_company_leaders
    db = FakeDB(users=[{"id": "u1", "company_id": CO, "role": "owner", "is_active": True}],
                lola_alert_preferences=[_prefs_row("u1", quiet_start="00:00", quiet_end="23:59")])
    with patch("app.api.notifications.send_push_notifications", new=AsyncMock(return_value=True)) as push:
        assert run(send_push_to_company_leaders(db, CO, "t", "b", data={"type": "weekly_report_ready"})) is False
    push.assert_not_called()
    assert len(db.tables["lola_deferred_alerts"]) == 1


def test_company_alert_without_quiet_hours_keeps_company_wide_push():
    db = FakeDB()
    with patch("app.api.notifications.send_push_notifications", new=AsyncMock(return_value=True)) as push:
        run(ar.dispatch_company_alert(db, CO, title="t", body="b", data={"critical": 0},
                                      alert_type="compliance_alert"))
    assert "user_ids" not in push.call_args.kwargs


def test_release_due_alerts_claims_once_and_summarizes():
    db = FakeDB(lola_deferred_alerts=[
        {"id": "h1", "company_id": CO, "user_id": "u1", "title": "A", "released_at": None,
         "release_at": "2026-12-21T07:00:00+00:00"},
        {"id": "h2", "company_id": CO, "user_id": "u1", "title": "B", "released_at": None,
         "release_at": "2026-12-21T07:00:00+00:00"},
        {"id": "h3", "company_id": CO, "user_id": "u1", "title": "Later", "released_at": None,
         "release_at": "2026-12-22T07:00:00+00:00"}])
    with _push_enabled(), \
            patch("app.api.notifications.send_push_notifications", new=AsyncMock(return_value=True)) as push:
        first = run(ar.release_due_alerts(db, now=NOW))
        second = run(ar.release_due_alerts(db, now=NOW))
    assert first == {"due": 2, "released": 2, "users_notified": 1, "returned_for_retry": 0}
    assert second["released"] == 0 and push.call_count == 1
    assert push.call_args.kwargs["user_ids"] == ["u1"]
    assert ar.held_alerts_to_text([{"title": "A"}]).endswith("- A")
    assert [r["id"] for r in ar.held_alerts_for_briefing(db, CO, now=NOW)] == []  # all released


def _push_enabled(enabled=True):
    from types import SimpleNamespace
    return patch("app.config.get_settings",
                 return_value=SimpleNamespace(secretaryai_push_delivery_enabled=enabled))


def _held_db():
    return FakeDB(lola_deferred_alerts=[
        {"id": "h1", "company_id": CO, "user_id": "u1", "title": "A", "released_at": None,
         "release_at": "2026-12-21T07:00:00+00:00"}])


@pytest.mark.parametrize("push_mock", [AsyncMock(return_value=False), AsyncMock(side_effect=RuntimeError)])
def test_failed_release_push_returns_alert_for_retry_and_briefing(push_mock):
    db = _held_db()
    with _push_enabled(), patch("app.api.notifications.send_push_notifications", new=push_mock):
        out = run(ar.release_due_alerts(db, now=NOW))
    assert out["released"] == 0 and out["returned_for_retry"] == 1
    assert db.tables["lola_deferred_alerts"][0]["released_at"] is None
    assert [r["id"] for r in ar.held_alerts_for_briefing(db, CO, now=NOW)] == ["h1"]
    with _push_enabled(), patch("app.api.notifications.send_push_notifications",
                                new=AsyncMock(return_value=True)):
        retry = run(ar.release_due_alerts(db, now=NOW + timedelta(minutes=15)))
    assert retry["released"] == 1 and db.tables["lola_deferred_alerts"][0]["released_at"]


def test_release_claims_nothing_while_push_delivery_is_off():
    db = _held_db()
    with _push_enabled(False), patch("app.api.notifications.send_push_notifications",
                                     new=AsyncMock(return_value=True)) as push:
        out = run(ar.release_due_alerts(db, now=NOW))
    assert out["push_disabled"] is True and push.await_count == 0
    assert db.tables["lola_deferred_alerts"][0]["released_at"] is None


# ── One-tap API ─────────────────────────────────────────────────────────────

def _db():
    return FakeDB(feed_events=[feed_event(), feed_event("ev-other", company=OTHER),
                               feed_event("ev-po", event_type="low_stock",
                                          action_type="draft_purchase_order",
                                          action_data={"item_id": "9", "product_name": "Gin"})],
                  policy_rules=[], drafts=[], lola_alert_taps=[], audit_events=[])


def _tap(db, user=OWNER, **body):
    return run(aa.tap_alert(aa.TapRequest(**body), user=user, db=db))


EMAIL = {"to": "buyer@acmebar.example", "subject": "Checking in", "body": "Hi, how are things?"}
ALLOW = type("D", (), {"effect": "allow"})()


def test_do_it_creates_pending_draft_after_policy_and_never_executes():
    db = _db()
    with patch("app.domain.policy.PolicyEngine.evaluate", new=AsyncMock(return_value=ALLOW)) as policy:
        out = _tap(db, source="feed", item_id="ev1", action="edit", edited_content=EMAIL)
        again = _tap(db, source="feed", item_id="ev1", action="edit", edited_content=EMAIL)
    assert out["status"] == "queued_for_approval" and policy.await_count == 2
    draft = db.tables["drafts"][0]
    assert draft["status"] == "pending" and draft["company_id"] == CO
    # Same format the approval endpoint accepts for email: {to, subject, body}.
    assert draft["action_type"] == "email_reply"
    assert {k: draft["content"][k] for k in ("to", "subject", "body")} == EMAIL
    assert again["already_queued"] is True and len(db.tables["drafts"]) == 1
    assert db.tables["lola_alert_taps"][0]["alert_type"] == "dormant_account"


@pytest.mark.parametrize("edits", [None, {"subject": "Hi"},
                                   {**EMAIL, "to": "not-an-email"}, {**EMAIL, "body": "  "}])
def test_email_alert_never_claims_a_draft_without_recipient_subject_and_body(edits):
    db = _db()
    action = "edit" if edits else "do_it"
    with patch("app.domain.policy.PolicyEngine.evaluate", new=AsyncMock(return_value=ALLOW)):
        out = _tap(db, source="feed", item_id="ev1", action=action, edited_content=edits)
    assert out["status"] == "needs_edit" and out["fields"]
    assert db.tables["drafts"] == []


def test_feed_low_stock_do_it_uses_purchase_order_draft_format():
    db = _db()
    with patch("app.domain.policy.PolicyEngine.evaluate", new=AsyncMock(return_value=ALLOW)):
        first = _tap(db, source="feed", item_id="ev-po", action="do_it")
        out = _tap(db, source="feed", item_id="ev-po", action="edit", edited_content={"qty": "24"})
    assert first["status"] == "needs_edit" and first["fields"] == ["qty"]
    draft = db.tables["drafts"][0]
    assert out["status"] == "queued_for_approval" and draft["action_type"] == "purchase_order"
    assert draft["content"]["qty"] == 24 and draft["content"]["product_name"] == "Gin"


def test_briefing_lines_cannot_be_snoozed():
    with pytest.raises(HTTPException) as exc:
        _tap(_db(), source="briefing", item_id="aggregate-risk", action="snooze", snooze_preset="1h")
    assert exc.value.status_code == 422


def test_inbox_hides_items_the_user_snoozed():
    from app.api.inbox import get_inbox_feed
    db = _db()
    db.tables["inventory"] = [
        {"id": "r1", "qb_item_id": "9", "company_id": CO, "product_name": "Gin",
         "stock_status": "critical", "total_qty": 3, "weeks_remaining": 0.5},
        {"id": "r2", "qb_item_id": "10", "company_id": CO, "product_name": "Rum",
         "stock_status": "critical", "total_qty": 3, "weeks_remaining": 0.6}]
    _tap(db, source="inbox", item_id="alert:inv:9", action="snooze", snooze_preset="1h")
    with patch("supabase.create_client", return_value=db):
        mine = run(get_inbox_feed(filter_type=None, limit=50, user=OWNER))
        other = run(get_inbox_feed(filter_type=None, limit=50,
                                   user={"sub": "u-2", "company_id": CO, "role": "owner"}))
    assert [i.id for i in mine.items if i.type == "alert"] == ["alert:inv:10"]
    assert {i.id for i in other.items if i.type == "alert"} == {"alert:inv:9", "alert:inv:10"}


def test_do_it_denied_by_policy_or_policy_failure_queues_nothing():
    db = _db()
    with patch("app.domain.policy.PolicyEngine.evaluate",
               new=AsyncMock(return_value=type("D", (), {"effect": "deny"})())):
        with pytest.raises(HTTPException) as exc:
            _tap(db, source="feed", item_id="ev1", action="edit", edited_content=EMAIL)
    assert exc.value.status_code == 403
    with patch("app.domain.policy.PolicyEngine.evaluate", new=AsyncMock(side_effect=RuntimeError)):
        with pytest.raises(HTTPException):
            _tap(db, source="feed", item_id="ev1", action="edit", edited_content=EMAIL)
    assert db.tables["drafts"] == []


def test_cross_tenant_and_role_checks():
    db = _db()
    with pytest.raises(HTTPException) as exc:
        _tap(db, source="feed", item_id="ev-other", action="not_relevant")
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        _tap(db, user=VIEWER, source="feed", item_id="ev1", action="not_relevant")
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        _tap(db, user=REP, source="feed", item_id="ev1", action="not_relevant")
    assert exc.value.status_code == 403


def test_edit_validates_fields_and_rejects_floats():
    db = _db()
    with pytest.raises(HTTPException):
        _tap(db, source="feed", item_id="ev1", action="edit", edited_content={"company_id": OTHER})
    with pytest.raises(HTTPException):
        _tap(db, source="feed", item_id="ev-po", action="edit", edited_content={"qty": 1.5})


def test_inventory_do_it_needs_quantity_then_edit_drafts_po():
    db = _db()
    db.tables["inventory"] = [{"id": "row1", "qb_item_id": "9", "company_id": CO,
                               "product_name": "Gin", "stock_status": "critical"}]
    first = _tap(db, user=REP, source="inbox", item_id="alert:inv:9", action="do_it")
    assert first["status"] == "needs_edit" and db.tables["drafts"] == []
    # sales reps cannot draft purchase orders
    with pytest.raises(HTTPException):
        _tap(db, user=REP, source="inbox", item_id="alert:inv:9", action="edit",
             edited_content={"qty": "12"})
    with patch("app.domain.policy.PolicyEngine.evaluate",
               new=AsyncMock(return_value=type("D", (), {"effect": "allow"})())):
        out = _tap(db, source="inbox", item_id="alert:inv:9", action="edit",
                   edited_content={"qty": "12"})
    assert out["status"] == "queued_for_approval"
    assert db.tables["drafts"][0]["content"]["qty"] == 12


def test_compliance_do_it_needs_person_never_drafts():
    db = _db()
    db.tables["report_snapshots"] = [{"company_id": CO, "report_type": "compliance_alerts",
                                      "generated_at": NOW.isoformat(), "generated_by": "scheduler",
                                      "payload": {"alerts": [{"id": "c1", "alert_type": "license",
                                                              "item_name": "TX", "priority": "critical",
                                                              "renewal_url": "https://tabc.texas.gov"}]}}]
    out = _tap(db, source="compliance", item_id="c1", action="do_it")
    assert out["status"] == "needs_person" and out["official_url"] == "https://tabc.texas.gov"
    assert db.tables["drafts"] == []


def test_snooze_not_relevant_and_tell_me_more():
    db = _db()
    with patch.object(aa, "_now", return_value=NOW):
        snoozed = _tap(db, source="feed", item_id="ev1", action="snooze", snooze_preset="1h")
        assert snoozed["snooze_until"] == "2026-12-21T13:00:00+00:00"
        listed = run(aa.list_findings(include_held=False, user=OWNER, db=db))
        assert [i["item_id"] for i in listed["items"]] == ["ev-po"] and listed["snoozed_count"] == 1
    more = _tap(db, source="feed", item_id="ev-po", action="tell_me_more")
    exp = more["explanation"]
    assert len(exp["summary"]) == 3 and exp["facts"] and "<<<ALERT_DATA" in exp["lola_prompt"]
    _tap(db, source="feed", item_id="ev-po", action="not_relevant")
    assert next(e for e in db.tables["feed_events"] if e["id"] == "ev-po")["is_dismissed"] is True
    with pytest.raises(HTTPException):
        _tap(db, source="feed", item_id="ev1", action="snooze")


def test_feed_list_is_ranked_and_decorated():
    from app.api.feed import list_feed
    db = _db()
    db.tables["lola_alert_taps"] = [
        {"company_id": CO, "user_id": "x", "alert_type": "dormant_account", "action": "do_it",
         "created_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()}]
    out = run(list_feed(limit=20, unread_only=False, user=OWNER, db=db))
    assert out["events"][0]["id"] == "ev1" and "finding" in out["events"][0]
    assert all(e["company_id"] == CO for e in out["events"]) and out["held_back_count"] == 0


def test_checked_this_week_and_quiet_hours_roundtrip():
    db = FakeDB(report_snapshots=[
        {"company_id": CO, "report_type": "inventory_alerts", "generated_by": "scheduler",
         "generated_at": datetime.now(timezone.utc).isoformat(),
         "payload": {"critical": ["Gin"], "low": ["Rum", "Tequila"]}},
        {"company_id": OTHER, "report_type": "compliance_alerts", "generated_by": "scheduler",
         "generated_at": datetime.now(timezone.utc).isoformat(), "payload": {"critical_count": 9}}])
    out = run(aa.checked_this_week(user=OWNER, db=db))
    assert out["checked"][0]["results"] == {"critical": 1, "low": 2}
    assert {e["scan"] for e in out["not_checked_this_week"]} >= {"compliance_alerts"}
    saved = run(aa.put_quiet_hours(aa.QuietHoursRequest(timezone="America/Chicago",
                                                        quiet_hours_enabled=True), user=OWNER, db=db))
    assert saved["timezone"] == "America/Chicago" and saved["quiet_hours_enabled"] is True
    assert db.tables["lola_alert_preferences"][0]["company_id"] == CO
    with pytest.raises(HTTPException):
        run(aa.put_quiet_hours(aa.QuietHoursRequest(timezone="Mars/Base"), user=OWNER, db=db))


def test_migration_enables_rls_and_never_grants_truncate():
    sql = next(Path(__file__).resolve().parents[1].glob(
        "supabase/migrations/20261221010000_*.sql")).read_text()
    for table in ("lola_alert_taps", "lola_alert_preferences", "lola_deferred_alerts"):
        assert f"ALTER TABLE public.{table}" in sql and "ENABLE ROW LEVEL SECURITY" in sql
        assert f"REVOKE ALL ON TABLE public.{table}" in sql
    code = [ln for ln in sql.splitlines() if not ln.lstrip().startswith("--")]
    assert not any("TRUNCATE" in ln for ln in code)
    assert "auth.jwt() ->> 'company_id'" in sql
