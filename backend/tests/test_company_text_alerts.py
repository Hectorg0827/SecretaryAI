"""Morning briefing summary and stock alerts by SMS / WhatsApp (alert_delivery.company_alerts)."""
from datetime import datetime, timezone

from app.alert_delivery import company_alerts
from app.alert_delivery.providers import SendResult
from alert_delivery_fakes import TWILIO_ON, FakeDB, settings

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
BILLING_ON = settings(billing_enabled=True, secretaryai_push_delivery_enabled=True, **TWILIO_ON)


def users():
    return [
        {"id": "owner-a", "company_id": "co-a", "role": "owner", "is_active": True, "email": "o@a.com"},
        {"id": "mgr-a", "company_id": "co-a", "role": "manager", "is_active": True, "email": "m@a.com"},
        {"id": "rep-a", "company_id": "co-a", "role": "sales_rep", "is_active": True, "email": "r@a.com"},
        {"id": "owner-b", "company_id": "co-b", "role": "owner", "is_active": True, "email": "o@b.com"},
    ]


def prefs(user, *, urgent=(), routine=(), language="en", company="co-a"):
    return {"company_id": company, "user_id": user, "language": language,
            "urgent_channels": list(urgent), "routine_channels": list(routine)}


def contact(user, channel, address, status="active", company="co-a"):
    return {"id": f"{user}-{channel}", "company_id": company, "user_id": user, "channel": channel,
            "provider": "twilio", "address": address, "status": status,
            "consented_at": NOW.isoformat(), "verified_at": NOW.isoformat()}


def plan(plan_id, company="co-a"):
    return {"company_id": company, "plan_id": plan_id, "status": "active", "created_at": NOW.isoformat()}


class Recorder:
    def __init__(self):
        self.calls = []

    def all(self):
        def sender(channel):
            async def send(settings_, recipient, rendered, **kw):
                self.calls.append((channel, recipient.get("address") or recipient.get("id"), rendered["text"]))
                return SendResult(ok=True, provider_message_id="m")
            return send
        return {c: sender(c) for c in ("push", "email", "sms", "whatsapp", "telegram")}


async def no_sleep(_):
    return None


async def send_stock(db, rec, *, critical=("Malta Goya",), low=(), cfg=BILLING_ON):
    critical, low = list(critical), list(low)
    return await company_alerts.send_company_text_alert(
        db, company_id="co-a", alert_type="inventory_alert",
        severity="urgent" if critical else "routine",
        idempotency_key=company_alerts.stock_alert_key(critical, low, NOW),
        build_text=company_alerts.stock_text_builder(critical, low),
        settings=cfg, senders=rec.all(), sleep=no_sleep, now=NOW,
    )


async def send_briefing(db, rec, alert_result, cfg=BILLING_ON):
    return await company_alerts.send_company_text_alert(
        db, company_id="co-a", alert_type="morning_briefing", severity="routine",
        idempotency_key=company_alerts.briefing_key(NOW),
        build_text=company_alerts.briefing_text_builder(alert_result),
        settings=cfg, senders=rec.all(), sleep=no_sleep, now=NOW,
    )


BRIEFING = {"new": [{"x": 1}, {"x": 2}], "ongoing": [{"x": 3}]}


async def test_briefing_summary_sent_by_sms_on_starter():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("starter")],
        "alert_channel_preferences": [prefs("owner-a", routine=["push", "sms"])],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123")],
    })
    rec = Recorder()
    report = await send_briefing(db, rec, BRIEFING)
    assert report["sent"] == 1
    # Only the text channel: push stays with the existing paths, nobody else is messaged.
    assert [(c[0], c[1]) for c in rec.calls] == [("sms", "+13055550123")]
    text = rec.calls[0][2]
    assert "Morning briefing ready" in text and "2 new, 1 still open" in text
    assert len(text) <= 480 and "STOP" in text
    row = db.tables["alert_deliveries"][0]
    assert row["alert_type"] == "morning_briefing" and row["idempotency_key"] == "morning_briefing:2026-12-22"


async def test_briefing_text_is_sent_once_per_day():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("starter")],
        "alert_channel_preferences": [prefs("owner-a", routine=["sms"])],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123")],
    })
    rec = Recorder()
    await send_briefing(db, rec, BRIEFING)
    again = await send_briefing(db, rec, BRIEFING)
    assert again["sent"] == 0 and len(rec.calls) == 1
    assert [o["status"] for o in again["outcomes"]] == ["duplicate"]


async def test_stock_alert_sent_by_whatsapp_on_professional():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("professional")],
        "alert_channel_preferences": [prefs("owner-a", urgent=["whatsapp"])],
        "alert_contact_points": [contact("owner-a", "whatsapp", "+13055550199")],
    })
    rec = Recorder()
    report = await send_stock(db, rec, critical=["Malta Goya", "Kola Champagne"], low=["Jupiña"])
    assert report["whatsapp_allowed"] is True and report["sent"] == 1
    assert [(c[0], c[1]) for c in rec.calls] == [("whatsapp", "+13055550199")]
    text = rec.calls[0][2]
    assert "Stock alert" in text and "2 critically low, 1 low" in text and "Malta Goya" in text
    assert db.tables["alert_deliveries"][0]["severity"] == "urgent"


async def test_whatsapp_refused_on_starter_falls_back_to_sms_then_push():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("starter")],
        "alert_channel_preferences": [prefs("owner-a", urgent=["whatsapp"]),
                                      prefs("mgr-a", urgent=["whatsapp"])],
        "alert_contact_points": [contact("owner-a", "whatsapp", "+13055550199"),
                                 contact("owner-a", "sms", "+13055550123"),
                                 contact("mgr-a", "whatsapp", "+13055550177")],
    })
    rec = Recorder()
    report = await send_stock(db, rec)
    assert report["whatsapp_allowed"] is False
    assert "whatsapp" not in {c[0] for c in rec.calls}
    assert sorted((c[0], c[1]) for c in rec.calls) == [("push", "mgr-a"), ("sms", "+13055550123")]
    outcomes = sorted((o["user_id"], o["channel"], o["status"]) for o in report["outcomes"])
    assert outcomes == [
        ("mgr-a", "push", "sent"), ("mgr-a", "whatsapp", "plan_excluded"),
        ("owner-a", "sms", "sent"), ("owner-a", "whatsapp", "plan_excluded"),
    ]


async def test_whatsapp_not_used_when_plan_cannot_be_read():
    db = FakeDB({
        "users": users(),
        "alert_channel_preferences": [prefs("owner-a", urgent=["whatsapp", "sms"])],
        "alert_contact_points": [contact("owner-a", "whatsapp", "+13055550199"),
                                 contact("owner-a", "sms", "+13055550123")],
    })
    db.fail_tables.add("company_subscriptions")
    rec = Recorder()
    report = await send_stock(db, rec)
    assert [c[0] for c in rec.calls] == ["sms"] and report["whatsapp_allowed"] is False


async def test_billing_off_allows_whatsapp_without_a_subscription():
    db = FakeDB({
        "users": users(),
        "alert_channel_preferences": [prefs("owner-a", urgent=["whatsapp"])],
        "alert_contact_points": [contact("owner-a", "whatsapp", "+13055550199")],
    })
    rec = Recorder()
    cfg = settings(billing_enabled=False, **TWILIO_ON)
    report = await send_stock(db, rec, cfg=cfg)
    assert [c[0] for c in rec.calls] == ["whatsapp"] and report["whatsapp_allowed"] is True


async def test_nothing_sent_when_no_channel_is_verified():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("professional")],
        "alert_channel_preferences": [prefs("owner-a", urgent=["sms", "whatsapp"]),
                                      prefs("mgr-a", urgent=["sms"])],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123", status="pending"),
                                 contact("owner-a", "whatsapp", "+13055550199", status="revoked"),
                                 # Verified, but for another company: never used.
                                 contact("mgr-a", "sms", "+13055550155", company="co-b")],
    })
    rec = Recorder()
    report = await send_stock(db, rec)
    assert rec.calls == [] and report["sent"] == 0
    assert {o["status"] for o in report["outcomes"]} == {"no_consent"}


async def test_no_dispatch_when_nobody_chose_a_text_channel():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("professional")],
        "alert_channel_preferences": [prefs("owner-a", urgent=["push", "email"])],
    })
    rec = Recorder()
    report = await send_stock(db, rec)
    assert rec.calls == [] and report["outcomes"] == []
    assert "alert_deliveries" not in db.tables and "action_log" not in db.tables


async def test_spanish_text_when_language_is_spanish():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("professional")],
        "alert_channel_preferences": [prefs("owner-a", urgent=["sms"], language="es"),
                                      prefs("mgr-a", urgent=["sms"], language="en")],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123"),
                                 contact("mgr-a", "sms", "+13055550155")],
    })
    rec = Recorder()
    await send_stock(db, rec, critical=["Malta Goya"], low=["Jupiña"])
    texts = {c[1]: c[2] for c in rec.calls}
    spanish, english = texts["+13055550123"], texts["+13055550155"]
    assert "URGENTE" in spanish and "Alerta de inventario" in spanish
    assert "1 en nivel crítico, 1 en nivel bajo" in spanish and "Responda STOP" in spanish
    assert "URGENT" in english and "Stock alert" in english and "Alerta" not in english


async def test_spanish_briefing_summary():
    db = FakeDB({
        "users": users(),
        "company_subscriptions": [plan("starter")],
        "alert_channel_preferences": [prefs("owner-a", routine=["sms"], language="es")],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123")],
    })
    rec = Recorder()
    await send_briefing(db, rec, None)
    text = rec.calls[0][2]
    assert "Su resumen matutino está listo" in text and "Su resumen completo está en Lion BI." in text


def quiet_tables(**extra):
    # New York quiet hours 20:00-07:00 local; NOW (12:00 UTC) is 07:00 local,
    # so use 07:00 UTC (02:00 in New York) as the send time.
    quiet = {"company_id": "co-a", "user_id": "owner-a", "timezone": "America/New_York",
             "quiet_hours_enabled": True, "quiet_start": "20:00", "quiet_end": "07:00",
             "quiet_weekends": False}
    tables = {
        "users": users(),
        "company_subscriptions": [plan("starter")],
        "alert_channel_preferences": [prefs("owner-a", urgent=["sms"], routine=["sms"])],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123")],
        "lola_alert_preferences": [quiet],
    }
    tables.update(extra)
    return tables


NIGHT = datetime(2026, 12, 22, 7, 0, tzinfo=timezone.utc)      # 02:00 in New York
MORNING = datetime(2026, 12, 22, 12, 5, tzinfo=timezone.utc)   # 07:05 in New York


async def briefing_at(db, rec, when):
    return await company_alerts.send_company_text_alert(
        db, company_id="co-a", alert_type="morning_briefing", severity="routine",
        idempotency_key=company_alerts.briefing_key(when),
        build_text=company_alerts.briefing_text_builder(BRIEFING),
        settings=BILLING_ON, senders=rec.all(), sleep=no_sleep, now=when,
    )


def release_with(monkeypatch, rec):
    """Run the real release task logic with fake senders and test settings."""
    from app.alert_delivery import dispatcher
    from app.scheduler import alert_routing

    monkeypatch.setattr(dispatcher, "DEFAULT_SENDERS", rec.all())
    monkeypatch.setattr("app.config.get_settings", lambda: BILLING_ON)

    async def release(db, now):
        return await alert_routing.release_due_alerts(db, now=now)
    return release


async def test_routine_text_in_quiet_hours_is_held_not_dropped_and_urgent_goes_now():
    rec = Recorder()
    db = FakeDB(quiet_tables())
    routine = await briefing_at(db, rec, NIGHT)
    assert routine["sent"] == 0 and routine["held"] == ["owner-a"] and rec.calls == []
    [held] = db.tables["lola_deferred_alerts"]
    assert held["alert_type"] == "text.morning_briefing" and held["user_id"] == "owner-a"
    assert held["release_at"] == "2026-12-22T12:00:00+00:00"  # 07:00 New York
    assert held["data"] == {"delivery": "text", "alert_type": "morning_briefing",
                            "idempotency_key": "morning_briefing:2026-12-22"}
    # The company-readable row never holds a phone number or contact id.
    assert "+1305" not in str(held) and "owner-a-sms" not in str(held)
    assert "Morning briefing ready" in held["title"]

    urgent_db = FakeDB(quiet_tables())
    urgent = await company_alerts.send_company_text_alert(
        urgent_db, company_id="co-a", alert_type="inventory_alert", severity="urgent",
        idempotency_key=company_alerts.stock_alert_key(["Malta"], [], NIGHT),
        build_text=company_alerts.stock_text_builder(["Malta"], []),
        settings=BILLING_ON, senders=rec.all(), sleep=no_sleep, now=NIGHT,
    )
    assert urgent["sent"] == 1 and urgent["held"] == [] and [c[0] for c in rec.calls] == ["sms"]
    assert "lola_deferred_alerts" not in urgent_db.tables


async def test_quiet_hours_recipient_gets_text_after_quiet_hours_end(monkeypatch):
    rec = Recorder()
    db = FakeDB(quiet_tables())
    await briefing_at(db, rec, NIGHT)
    release = release_with(monkeypatch, rec)

    early = await release(db, NIGHT.replace(hour=11))  # 06:00 New York: still quiet
    assert rec.calls == [] and "texts" not in early

    out = await release(db, MORNING)
    assert out["texts"] == {"due": 1, "released": 1, "sent": 1, "returned_for_retry": 0}
    assert [(c[0], c[1]) for c in rec.calls] == [("sms", "+13055550123")]
    assert "Morning briefing ready" in rec.calls[0][2]
    assert db.tables["lola_deferred_alerts"][0]["released_at"]
    delivery = db.tables["alert_deliveries"][0]
    assert delivery["idempotency_key"] == "morning_briefing:2026-12-22" and delivery["status"] == "sent"
    # Held texts are not also listed in the morning briefing.
    from app.scheduler.alert_routing import held_alerts_for_briefing
    db.tables["lola_deferred_alerts"][0]["released_at"] = None
    assert held_alerts_for_briefing(db, "co-a", now=MORNING) == []


async def test_held_text_is_not_sent_twice(monkeypatch):
    rec = Recorder()
    db = FakeDB(quiet_tables())
    # Held twice in one night (for example an on-demand briefing refresh).
    await briefing_at(db, rec, NIGHT)
    await briefing_at(db, rec, NIGHT.replace(hour=8))
    assert len(db.tables["lola_deferred_alerts"]) == 2
    release = release_with(monkeypatch, rec)
    first = await release(db, MORNING)
    second = await release(db, MORNING.replace(minute=20))
    assert len(rec.calls) == 1
    assert first["texts"]["released"] == 2 and first["texts"]["sent"] == 1
    assert "texts" not in second  # everything already claimed
    # Sending again later the same day is still a duplicate.
    again = await briefing_at(db, rec, MORNING.replace(hour=14))
    assert again["sent"] == 0 and len(rec.calls) == 1


async def test_held_text_returned_for_retry_on_unexpected_error(monkeypatch):
    rec = Recorder()
    db = FakeDB(quiet_tables())
    await briefing_at(db, rec, NIGHT)
    release = release_with(monkeypatch, rec)

    async def boom(*a, **k):
        raise RuntimeError("dispatcher down")

    monkeypatch.setattr(company_alerts, "release_held_text", boom)
    out = await release(db, MORNING)
    assert out["texts"]["returned_for_retry"] == 1
    assert db.tables["lola_deferred_alerts"][0]["released_at"] is None


async def test_held_text_sent_even_while_push_delivery_is_off(monkeypatch):
    rec = Recorder()
    db = FakeDB(quiet_tables())
    await briefing_at(db, rec, NIGHT)
    release_with(monkeypatch, rec)
    from app.scheduler import alert_routing
    no_push = settings(billing_enabled=True, secretaryai_push_delivery_enabled=False, **TWILIO_ON)
    monkeypatch.setattr("app.config.get_settings", lambda: no_push)
    out = await alert_routing.release_due_alerts(db, now=MORNING)
    assert out["push_disabled"] is True and out["texts"]["sent"] == 1
    assert [c[0] for c in rec.calls] == ["sms"]


async def test_failed_hold_sends_now_instead_of_losing_the_text():
    rec = Recorder()
    db = FakeDB(quiet_tables())
    db.fail_tables.add("lola_deferred_alerts")
    out = await briefing_at(db, rec, NIGHT)
    assert out["held"] == [] and out["sent"] == 1 and [c[0] for c in rec.calls] == ["sms"]


async def test_stock_key_is_stable_for_the_same_products_on_the_same_day():
    a = company_alerts.stock_alert_key(["B", "A"], ["C"], NOW)
    b = company_alerts.stock_alert_key(["A", "B"], ["C"], NOW)
    c = company_alerts.stock_alert_key(["A"], ["C"], NOW)
    assert a == b != c and a.startswith("inventory_alert:2026-12-22:")


async def test_stock_text_is_short_and_lists_at_most_three_products():
    build = company_alerts.stock_text_builder([f"Product {i} " + "x" * 80 for i in range(6)], [])
    title, body = build("English")
    assert title == "Stock alert" and "+3 more" in body and len(body) <= 300


def test_inventory_task_sends_urgent_text_for_critical_items(monkeypatch):
    import tasks.inventory_alerts as task

    seen = []

    async def fake_send(db, **kw):
        seen.append(kw)
        return {"sent": 1}

    monkeypatch.setattr(company_alerts, "send_company_text_alert", fake_send)
    task._send_stock_text(object(), "co-a", {"critical": ["Malta"], "low": ["Kola"]})
    task._send_stock_text(object(), "co-a", {"critical": [], "low": ["Kola"]})
    task._send_stock_text(object(), "co-a", {"critical": [], "low": []})
    assert [s["severity"] for s in seen] == ["urgent", "routine"]
    assert all(s["company_id"] == "co-a" and s["alert_type"] == "inventory_alert" for s in seen)


def test_briefing_task_text_failure_never_raises(monkeypatch):
    import tasks.morning_briefing as task

    async def boom(db, **kw):
        raise RuntimeError("provider down")

    monkeypatch.setattr(company_alerts, "send_company_text_alert", boom)
    task._send_briefing_text(object(), "co-a", BRIEFING)  # logged, not raised
