"""Outbound watchdog: deterministic second check before anything leaves."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.safety.outbound_watchdog import (
    Allowlist,
    Attachment,
    OutboundBlocked,
    OutboundMessage,
    OutboundWatchdog,
    contains_sensitive_pii,
)

COMPANY = "22222222-2222-4222-8222-222222222222"


class Running:
    def is_paused(self, _cid):
        return False


class Paused:
    def is_paused(self, _cid):
        return True


class Counter:
    def __init__(self, start=0, broken=False):
        self.n, self.broken = start, broken

    def increment(self, _key):
        if self.broken:
            raise ConnectionError
        self.n += 1
        return self.n


def allow(*_a):
    return Allowlist(
        addresses=frozenset({"buyer@customer.test"}),
        domains=frozenset({"supplier.test"}),
        phones=frozenset({"+15555550123"}),
        internal_addresses=frozenset({"owner@ourco.test"}),
    )


class AuditDB:
    def __init__(self, broken=False):
        self.rows, self.broken = [], broken

    def table(self, name):
        assert name == "action_log"
        db = self

        class T:
            def insert(self, row):
                if db.broken:
                    raise ConnectionError
                db.rows.append(row)
                return self

            def execute(self):
                return MagicMock(data=[])
        return T()


def wd(db=None, **kw):
    kw.setdefault("kill_switch", Running())
    kw.setdefault("allowlist_loader", allow)
    kw.setdefault("counter", Counter())
    return OutboundWatchdog(db or AuditDB(), **kw)


def msg(**kw):
    base = dict(company_id=COMPANY, channel="email", recipients=("buyer@customer.test",),
                subject="Your order", body="Your pallet ships Tuesday.", approval_id="draft-1")
    base.update(kw)
    return OutboundMessage(**base)


def test_clean_approved_email_passes_and_is_recorded():
    db = AuditDB()
    verdict = wd(db).check(msg())
    assert verdict.allowed and verdict.rule is None
    row = db.rows[0]
    assert row["actor"] == "outbound_watchdog" and row["status"] == "approved"
    assert row["data_involved"]["external_recipients"] == ["buyer@customer.test"]


def test_kill_switch_blocks():
    v = wd(kill_switch=Paused()).check(msg())
    assert not v.allowed and v.rule == "W1_kill_switch"


def test_unknown_channel_and_missing_approval():
    assert wd().check(msg(channel="fax")).rule == "W2_channel"
    assert wd().check(msg(approval_id=None)).rule == "W3_approval"


@pytest.mark.parametrize("to", ["stranger@evil.test", "not-an-address", "buyer@customer.test.evil.test"])
def test_recipient_not_on_allowlist_blocked(to):
    v = wd().check(msg(recipients=(to,)))
    assert v.rule == "W4_recipients"


def test_domain_and_subdomain_and_internal_allowed():
    assert wd().check(msg(recipients=("ap@supplier.test", "x@eu.supplier.test"))).allowed
    assert wd().check(msg(recipients=("owner@ourco.test",))).allowed


def test_allowlist_unreadable_fails_closed():
    def broken(*_a):
        raise ConnectionError
    assert wd(allowlist_loader=broken).check(msg()).rule == "W4_recipients"


def test_empty_recipients_blocked():
    assert wd().check(msg(recipients=())).rule == "W4_recipients"


def test_sms_requires_allowlisted_e164():
    assert wd().check(msg(channel="sms", recipients=("+15555550123",))).allowed
    assert wd().check(msg(channel="whatsapp", recipients=("+15555550999",))).rule == "W4_recipients"
    assert wd().check(msg(channel="sms", recipients=("555-0123",))).rule == "W4_recipients"


def test_financial_data_to_external_needs_explicit_approval():
    body = "Your balance due is $12,480.00 on invoice 1043."
    v = wd().check(msg(body=body))
    assert v.rule == "W5_financial"
    assert wd().check(msg(body=body, financial_disclosure_approved=True)).allowed
    # Internal team member may receive financial figures.
    assert wd().check(msg(body=body, recipients=("owner@ourco.test",))).allowed


def test_financial_attachment_counts_as_financial():
    att = Attachment("AR_aging_dec.xlsx", 2048, "clean")
    assert wd().check(msg(attachments=(att,))).rule == "W5_financial"


@pytest.mark.parametrize("text,kind", [
    ("SSN 123-45-6789", "social security number"),
    ("card 4111 1111 1111 1111", "payment card number"),
    ("IBAN DE89370400440532013000", "IBAN"),
    ("routing number 021000021", "bank routing/account number"),
])
def test_sensitive_pii_always_blocked(text, kind):
    assert kind in contains_sensitive_pii(text)
    v = wd().check(msg(body=text, financial_disclosure_approved=True,
                       recipients=("owner@ourco.test",)))
    assert v.rule == "W6_pii"


def test_non_luhn_digits_are_not_card_numbers():
    assert contains_sensitive_pii("PO 1234 5678 9012 3456") == []


@pytest.mark.parametrize("att", [
    Attachment("invoice.exe", 100, "clean"),
    Attachment("noextension", 100, "clean"),
    Attachment("photo.jpg", 0, "clean"),
    Attachment("photo.jpg", 50 * 1024 * 1024, "clean"),
    Attachment("photo.jpg", 100, "unscanned"),
    Attachment("photo.jpg", 100, "infected"),
])
def test_bad_attachments_blocked(att):
    assert wd().check(msg(attachments=(att,))).rule == "W7_attachments"


def test_too_many_attachments_blocked():
    atts = tuple(Attachment(f"p{i}.jpg", 10, "clean") for i in range(6))
    assert wd().check(msg(attachments=atts)).rule == "W7_attachments"


def test_rate_limit_and_counter_failure():
    assert wd(counter=Counter(start=50)).check(msg()).rule == "W8_rate_limit"
    assert wd(counter=Counter(broken=True)).check(msg()).rule == "W8_rate_limit"


def test_blocked_sends_do_not_consume_quota():
    counter = Counter()
    wd(counter=counter).check(msg(recipients=("stranger@evil.test",)))
    assert counter.n == 0


def test_computer_use_submit_portal_must_be_allowlisted():
    ok = msg(channel="computer_use_submit", recipients=("https://portal.supplier.test/orders",),
             body="Submit PO form")
    assert wd().check(ok).allowed
    bad = msg(channel="computer_use_submit", recipients=("https://phish.test/login",))
    assert wd().check(bad).rule == "W4_recipients"


def test_unrecorded_verdict_never_allows_delivery():
    v = wd(AuditDB(broken=True)).check(msg())
    assert not v.allowed and v.rule == "W0_audit"


def test_enforce_raises_and_records_block():
    db = AuditDB()
    with pytest.raises(OutboundBlocked) as exc:
        wd(db).enforce(msg(recipients=("stranger@evil.test",)))
    assert exc.value.verdict.rule == "W4_recipients"
    assert db.rows[0]["status"] == "blocked" and "allowlist" in db.rows[0]["reason"]


@pytest.mark.asyncio
async def test_gateway_finalizes_failed_and_never_sends_when_watchdog_blocks():
    from app.workflows.approved_execution import run_approved_external_action

    gateway = MagicMock()
    gateway.enqueue = AsyncMock(return_value="e1")
    gateway.claim = AsyncMock(return_value="t1")
    gateway.finish = AsyncMock(return_value=True)
    effect = AsyncMock()
    with pytest.raises(OutboundBlocked):
        await run_approved_external_action(
            gateway=gateway, company_id=COMPANY, draft_id="d", idempotency_key="k",
            worker_id="w", external_action=effect,
            outbound=msg(recipients=("stranger@evil.test",)), watchdog=wd(),
            automation_guard=lambda *_: None,
        )
    effect.assert_not_awaited()
    gateway.finish.assert_awaited_once_with(COMPANY, "e1", "t1", "failed")


@pytest.mark.asyncio
async def test_gateway_requires_watchdog_and_matching_company():
    from app.workflows.approved_execution import run_approved_external_action

    with pytest.raises(ValueError):
        await run_approved_external_action(
            gateway=MagicMock(), company_id=COMPANY, draft_id="d", idempotency_key="k",
            worker_id="w", external_action=AsyncMock(), outbound=None, watchdog=None)
    with pytest.raises(ValueError):
        await run_approved_external_action(
            gateway=MagicMock(), company_id=COMPANY, draft_id="d", idempotency_key="k",
            worker_id="w", external_action=AsyncMock(),
            outbound=msg(company_id="other"), watchdog=wd())


@pytest.mark.asyncio
async def test_email_worker_watchdog_checks_the_claimed_snapshot(monkeypatch):
    from app.workflows.approved_email_worker import simulate_approved_email

    monkeypatch.setenv("SECRETARYAI_EMAIL_WORKER_MODE", "simulate")
    monkeypatch.setenv("SECRETARYAI_TEST_DATABASE_ONLY", "1")
    g = MagicMock()
    g.claim_email = AsyncMock(return_value={
        "claimed": True, "claim_token": "c", "recipient": "stranger@evil.test",
        "subject": "s", "body": "b", "payload_sha256": "a" * 64})
    g.finish = AsyncMock(return_value=True)
    send = AsyncMock()
    with pytest.raises(OutboundBlocked):
        await simulate_approved_email(gateway=g, company_id=COMPANY, execution_id="e",
                                      worker_id="w", synthetic_delivery=send, watchdog=wd())
    send.assert_not_awaited()
    g.finish.assert_awaited_once_with(COMPANY, "e", "c", "failed")


def _resend_settings():
    return MagicMock(alert_email_allowlist="", resend_api_key="re_test_123", resed_api_key="",
                     sendgrid_api_key="", from_email="lola@lionbi.app")


@pytest.mark.asyncio
async def test_real_alert_email_delivery_passes_the_watchdog():
    """send_alert_email (the live Resend/SendGrid path) is checked before sending."""
    from unittest.mock import patch
    from app.actions import email_actions

    db = AuditDB()
    watchdog = wd(db)
    client_factory = MagicMock(side_effect=AssertionError("must not reach the provider"))
    with patch.object(email_actions, "settings", _resend_settings()), \
         patch.object(email_actions, "_outbound_watchdog", return_value=watchdog), \
         patch("app.actions.email_actions.httpx.AsyncClient", client_factory):
        out = await email_actions.send_alert_email(
            {"to_email": "stranger@evil.test", "subject": "Stock", "body": "Low stock"}, COMPANY)
    assert out["status"] == "blocked" and out["rule"] == "W4_recipients"
    client_factory.assert_not_called()
    assert db.rows[0]["status"] == "blocked" and db.rows[0]["actor"] == "outbound_watchdog"


@pytest.mark.asyncio
async def test_alert_email_with_pii_blocked_even_to_team():
    from unittest.mock import patch
    from app.actions import email_actions

    client_factory = MagicMock(side_effect=AssertionError("must not reach the provider"))
    with patch.object(email_actions, "settings", _resend_settings()), \
         patch.object(email_actions, "_outbound_watchdog", return_value=wd()), \
         patch("app.actions.email_actions.httpx.AsyncClient", client_factory):
        out = await email_actions.send_alert_email(
            {"to_email": "owner@ourco.test", "subject": "x", "body": "SSN 123-45-6789"}, COMPANY)
    assert out["rule"] == "W6_pii"
    client_factory.assert_not_called()


@pytest.mark.asyncio
async def test_alert_email_to_team_member_is_sent_after_watchdog():
    from unittest.mock import patch
    from app.actions import email_actions

    db = AuditDB()
    client = AsyncMock()
    client.post.return_value = MagicMock(status_code=200)
    cm = AsyncMock()
    cm.__aenter__.return_value = client
    with patch.object(email_actions, "settings", _resend_settings()), \
         patch.object(email_actions, "_outbound_watchdog", return_value=wd(db)), \
         patch("app.actions.email_actions.httpx.AsyncClient", return_value=cm):
        out = await email_actions.send_alert_email(
            {"to_email": "owner@ourco.test", "subject": "Stock", "body": "Low stock"}, COMPANY)
    assert out["status"] == "sent"
    assert db.rows[0]["status"] == "approved"
    client.post.assert_awaited_once()


@pytest.mark.asyncio
async def test_alert_email_fails_closed_when_watchdog_unavailable():
    from unittest.mock import patch
    from app.actions import email_actions

    client_factory = MagicMock(side_effect=AssertionError("must not reach the provider"))
    with patch.object(email_actions, "settings", _resend_settings()), \
         patch.object(email_actions, "_outbound_watchdog", side_effect=RuntimeError("no db")), \
         patch("app.actions.email_actions.httpx.AsyncClient", client_factory):
        out = await email_actions.send_alert_email(
            {"to_email": "owner@ourco.test", "subject": "s", "body": "b"}, COMPANY)
    assert out["status"] == "blocked"
    client_factory.assert_not_called()
