"""Dispatcher: routing by severity, consent, tenant scoping, idempotency, retries, limits, logs."""
from datetime import timedelta

import pytest

from app.alert_delivery import dispatcher, store
from app.alert_delivery.providers import SendResult
from alert_delivery_fakes import TELEGRAM_ON, TWILIO_ON, FakeDB, settings

ON = settings(secretaryai_push_delivery_enabled=True, email_alerts_enabled=True, resend_api_key="re_x",
              **TWILIO_ON, **TELEGRAM_ON)
NOW = store.utcnow()


def users():
    return [
        {"id": "owner-a", "company_id": "co-a", "role": "owner", "is_active": True, "email": "o@a.com"},
        {"id": "mgr-a", "company_id": "co-a", "role": "manager", "is_active": True, "email": "m@a.com"},
        {"id": "rep-a", "company_id": "co-a", "role": "sales_rep", "is_active": True, "email": "r@a.com"},
        {"id": "gone-a", "company_id": "co-a", "role": "owner", "is_active": False, "email": "g@a.com"},
        {"id": "owner-b", "company_id": "co-b", "role": "owner", "is_active": True, "email": "o@b.com"},
    ]


def contact(user, channel, address, status="active", company="co-a"):
    return {"id": f"{user}-{channel}", "company_id": company, "user_id": user, "channel": channel,
            "provider": "twilio", "address": address, "status": status,
            "consented_at": NOW.isoformat(), "verified_at": NOW.isoformat()}


class Recorder:
    def __init__(self, results=None):
        self.calls, self.results = [], list(results or [])

    def sender(self, channel):
        async def send(settings_, recipient, rendered, **kw):
            self.calls.append((channel, recipient.get("address") or recipient.get("id"), rendered["text"]))
            return self.results.pop(0) if self.results else SendResult(ok=True, provider_message_id="m")
        return send

    def all(self):
        return {c: self.sender(c) for c in ("push", "email", "sms", "whatsapp", "telegram")}


async def no_sleep(_):
    return None


async def run(db, rec, **kw):
    args = dict(company_id="co-a", alert_type="low_stock", severity="urgent", title="Malta low",
                body="12 cases left", idempotency_key="low_stock:MALT:1", settings=ON,
                senders=rec.all(), sleep=no_sleep)
    args.update(kw)
    return await dispatcher.dispatch_alert(db, **args)


async def test_urgent_goes_to_leaders_on_preferred_consented_channels_only():
    db = FakeDB({
        "users": users(),
        "alert_channel_preferences": [{"company_id": "co-a", "user_id": "owner-a", "language": "es",
                                       "urgent_channels": ["push", "sms", "whatsapp"], "routine_channels": []}],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123"),
                                 contact("owner-a", "whatsapp", "+13055550199", status="revoked")],
    })
    rec = Recorder()
    report = await run(db, rec)
    sent = sorted((o.user_id, o.channel, o.status) for o in report.outcomes)
    assert sent == [
        ("mgr-a", "email", "sent"), ("mgr-a", "push", "sent"),
        ("owner-a", "push", "sent"), ("owner-a", "sms", "sent"), ("owner-a", "whatsapp", "no_consent"),
    ]
    # Never the sales rep, the inactive owner or the other company.
    assert {c[1] for c in rec.calls} <= {"owner-a", "mgr-a", "+13055550123"}
    sms_text = next(c[2] for c in rec.calls if c[0] == "sms")
    assert "URGENTE" in sms_text  # owner chose Spanish
    rows = db.tables["alert_deliveries"]
    assert all(r["status"] == "sent" and r["attempts"] == 1 for r in rows) and len(rows) == 4
    audit = db.tables["action_log"][-1]
    assert audit["action_type"] == "alert_delivery" and audit["autonomy_level"] == "notify"
    assert "+13055550123" not in str(audit) and "12 cases" not in str(audit)


async def test_routine_defaults_to_push_only_and_disabled_channels_are_skipped():
    db = FakeDB({"users": users()})
    rec = Recorder()
    report = await run(db, rec, severity="routine",
                       settings=settings(secretaryai_push_delivery_enabled=False))
    assert {o.status for o in report.outcomes} == {"channel_disabled"}
    assert rec.calls == [] and "alert_deliveries" not in db.tables


async def test_explicit_user_ids_cannot_reach_another_company_or_inactive_users():
    db = FakeDB({"users": users()})
    rec = Recorder()
    report = await run(db, rec, user_ids=["owner-b", "gone-a", "rep-a"])
    assert {o.user_id for o in report.outcomes} == {"rep-a"}
    assert await run(db, Recorder(), user_ids=[], idempotency_key="k2") is not None
    empty = await run(FakeDB({"users": users()}), Recorder(), user_ids=[])
    assert empty.outcomes == []


async def test_idempotency_key_prevents_duplicate_sends():
    db = FakeDB({"users": users()})
    rec = Recorder()
    await run(db, rec)
    first_calls = len(rec.calls)
    again = await run(db, rec)
    assert len(rec.calls) == first_calls
    assert {o.status for o in again.outcomes} == {"duplicate"}
    assert "feed_events" not in db.tables


async def test_retries_with_exponential_backoff_then_success():
    db = FakeDB({"users": [users()[0]]})
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    rec = Recorder([SendResult(ok=False, retryable=True, error_code="http_503"),
                    SendResult(ok=False, retryable=True, error_code="http_503"),
                    SendResult(ok=True, provider_message_id="m")])
    report = await run(db, rec, sleep=sleep, settings=settings(secretaryai_push_delivery_enabled=True))
    assert waits == [1.0, 2.0]
    assert report.outcomes[0].status == "sent" and report.outcomes[0].attempts == 3
    assert db.tables["alert_deliveries"][0]["attempts"] == 3


async def test_permanent_failure_is_not_retried_and_urgent_failure_reaches_feed():
    db = FakeDB({"users": [users()[0]]})
    rec = Recorder([SendResult(ok=False, retryable=False, error_code="push_not_accepted")])
    report = await run(db, rec, settings=settings(secretaryai_push_delivery_enabled=True))
    assert report.outcomes[0].status == "failed" and report.outcomes[0].attempts == 1
    assert db.tables["alert_deliveries"][0]["status"] == "failed"
    feed = db.tables["feed_events"][0]
    assert feed["company_id"] == "co-a" and feed["priority"] == "high"
    assert db.tables["action_log"][-1]["status"] == "blocked"


async def test_retry_budget_exhausted_marks_failed():
    db = FakeDB({"users": [users()[0]]})
    rec = Recorder([SendResult(ok=False, retryable=True)] * 5)
    report = await run(db, rec, settings=settings(secretaryai_push_delivery_enabled=True))
    assert report.outcomes[0].attempts == dispatcher.MAX_ATTEMPTS and report.outcomes[0].status == "failed"


async def test_provider_opt_out_revokes_consent():
    db = FakeDB({
        "users": [users()[0]],
        "alert_channel_preferences": [{"company_id": "co-a", "user_id": "owner-a", "language": "en",
                                       "urgent_channels": ["sms"], "routine_channels": []}],
        "alert_contact_points": [contact("owner-a", "sms", "+13055550123")],
    })
    rec = Recorder([SendResult(ok=False, error_code="twilio_21610", recipient_opted_out=True)])
    await run(db, rec)
    point = db.tables["alert_contact_points"][0]
    assert point["status"] == "revoked" and point["revoked_via"] == "provider_opt_out"


async def test_per_user_rate_limit_records_rate_limited():
    old = [{"company_id": "co-a", "user_id": "owner-a", "channel": "push", "status": "sent",
            "idempotency_key": f"k{i}", "created_at": (NOW - timedelta(minutes=5)).isoformat()}
           for i in range(3)]
    db = FakeDB({"users": [users()[0]], "alert_deliveries": old})
    rec = Recorder()
    s = settings(secretaryai_push_delivery_enabled=True, alert_user_channel_max_per_hour=3)
    report = await run(db, rec, settings=s)
    assert report.outcomes[0].status == "rate_limited" and rec.calls == []
    assert db.tables["alert_deliveries"][-1]["status"] == "rate_limited"


async def test_sender_exception_is_contained():
    db = FakeDB({"users": [users()[0]]})

    async def boom(*_a, **_k):
        raise RuntimeError("provider exploded with secret token")

    report = await dispatcher.dispatch_alert(
        db, company_id="co-a", alert_type="t", severity="routine", title="x", body="y",
        idempotency_key="k", settings=settings(secretaryai_push_delivery_enabled=True),
        senders={"push": boom}, sleep=no_sleep)
    assert report.outcomes[0].status == "failed" and report.outcomes[0].error_code == "sender_exception"


@pytest.mark.parametrize("kw", [{"severity": "high"}, {"alert_type": "Bad Type!"}, {"idempotency_key": ""}])
async def test_rejects_bad_inputs(kw):
    with pytest.raises(ValueError):
        await run(FakeDB({"users": users()}), Recorder(), **kw)
