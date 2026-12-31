"""
One-time registration codes for the QuickBooks Desktop helper.

The helper's first registration used to need the company's long-lived install
secret plus a user session token, and the desktop setup flow supplied
neither. The desktop app's Rust side now asks for a short-lived, single-use,
company-bound code (stored only as a SHA-256 digest) and the helper redeems it
once. These tests pin: expiry, single use, wrong company, replay, revocation,
rate limit, role checks, audit trail, and that the code is never stored or
audited in plain text.
"""
from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from app.api.connectors import (
    RegisterWithCodeRequest,
    issue_registration_code,
    register_with_code,
)
from app.services import connector_registration_codes as codes

COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OTHER_COMPANY = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OWNER = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


class _Query:
    """Stateful stand-in for the PostgREST calls the code paths make."""

    def __init__(self, db, table):
        self.db, self.table = db, table
        self.filters: list = []
        self.mode, self.values = "select", None

    def select(self, *_):
        return self

    def insert(self, values):
        self.mode, self.values = "insert", values
        return self

    def update(self, values):
        self.mode, self.values = "update", values
        return self

    def upsert(self, values, **_):
        self.mode, self.values = "upsert", values
        return self

    def eq(self, key, value):
        self.filters.append(lambda r, k=key, v=value: r.get(k) == v)
        return self

    def is_(self, key, value):
        assert value == "null"
        self.filters.append(lambda r, k=key: r.get(k) is None)
        return self

    def gt(self, key, value):
        self.filters.append(lambda r, k=key, v=value: r.get(k) is not None and r.get(k) > v)
        return self

    def gte(self, key, value):
        self.filters.append(lambda r, k=key, v=value: r.get(k) is not None and r.get(k) >= v)
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def execute(self):
        rows = self.db.rows.setdefault(self.table, [])
        if self.mode in ("insert", "upsert"):
            row = {"id": f"{self.table}-{next(self.db.ids)}", **self.values}
            rows.append(row)
            return SimpleNamespace(data=[dict(row)])
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.mode == "update":
            for row in matched:
                row.update(self.values)
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FakeDB:
    def __init__(self):
        self.ids = itertools.count(1)
        self.rows = {
            "users": [{"id": OWNER, "company_id": COMPANY, "role": "owner", "is_active": True}],
            codes.TABLE: [],
            "connector_registrations": [],
            "audit_events": [],
            "company_subscriptions": [{"company_id": COMPANY, "status": "active"}],
        }

    def table(self, name):
        return _Query(self, name)

    def events(self):
        return [e["event_type"] for e in self.rows["audit_events"]]


def _issue(db, *, now=NOW, user_id=OWNER, role="owner", company_id=COMPANY):
    return codes.issue_code(db, company_id=company_id, user_id=user_id, role=role, now=now)


def _request(code: str, company_id: str = COMPANY) -> RegisterWithCodeRequest:
    return RegisterWithCodeRequest(
        company_id=company_id, connector_type="qb_desktop", connector_id="office-pc",
        version="1.0.6", registration_code=code,
    )


# ── Issue ─────────────────────────────────────────────────────────────────────

def test_issued_code_is_stored_only_as_a_digest_and_never_audited_in_plain_text():
    db = _FakeDB()
    issued = _issue(db)
    assert issued.code.startswith("lbrc_") and len(issued.code) == 48
    assert issued.expires_at == NOW + timedelta(seconds=codes.CODE_TTL_SECONDS)
    (row,) = db.rows[codes.TABLE]
    assert row["code_digest"] == codes.digest(issued.code)
    assert issued.code not in repr(db.rows)
    assert "connector_registration_code_issued" in db.events()


@pytest.mark.parametrize("role", ["viewer", "employee", "", "admin"])
def test_only_owners_and_managers_can_get_a_code(role):
    db = _FakeDB()
    with pytest.raises(codes.CodeError) as refused:
        _issue(db, role=role)
    assert refused.value.status == 403
    assert db.rows[codes.TABLE] == []


def test_a_new_code_revokes_the_same_persons_earlier_unused_code():
    db = _FakeDB()
    first = _issue(db)
    _issue(db, now=NOW + timedelta(seconds=30))
    with pytest.raises(codes.CodeError) as refused:
        codes.redeem_code(db, code=first.code, company_id=COMPANY, now=NOW + timedelta(seconds=60))
    assert refused.value.reason == "revoked"


def test_issuing_is_rate_limited_per_company():
    db = _FakeDB()
    for i in range(codes.MAX_CODES_PER_WINDOW):
        _issue(db, now=NOW + timedelta(seconds=i))
    with pytest.raises(codes.CodeError) as refused:
        _issue(db, now=NOW + timedelta(seconds=10))
    assert refused.value.status == 429
    assert "connector_registration_code_rate_limited" in db.events()
    # Another company is not affected, and the window slides.
    db.rows["users"].append({"id": "other-owner", "company_id": OTHER_COMPANY, "role": "owner", "is_active": True})
    _issue(db, company_id=OTHER_COMPANY, user_id="other-owner", now=NOW + timedelta(seconds=11))
    _issue(db, now=NOW + timedelta(seconds=codes.RATE_WINDOW_SECONDS + 5))


# ── Redeem ────────────────────────────────────────────────────────────────────

def test_a_code_redeems_once_and_a_replay_is_refused():
    db = _FakeDB()
    issued = _issue(db)
    later = NOW + timedelta(minutes=1)
    redeemed = codes.redeem_code(db, code=issued.code, company_id=COMPANY, now=later)
    assert redeemed.company_id == COMPANY and redeemed.issued_by == OWNER
    with pytest.raises(codes.CodeError) as replay:
        codes.redeem_code(db, code=issued.code, company_id=COMPANY, now=later)
    assert replay.value.status == 403 and replay.value.reason == "replayed"
    assert "connector_registration_code_refused" in db.events()


def test_an_expired_code_is_refused():
    db = _FakeDB()
    issued = _issue(db)
    with pytest.raises(codes.CodeError) as refused:
        codes.redeem_code(
            db, code=issued.code, company_id=COMPANY,
            now=NOW + timedelta(seconds=codes.CODE_TTL_SECONDS),
        )
    assert refused.value.reason == "expired"
    assert db.rows[codes.TABLE][0].get("redeemed_at") is None


def test_a_code_for_another_company_is_refused_without_being_used_up():
    db = _FakeDB()
    issued = _issue(db)
    with pytest.raises(codes.CodeError) as refused:
        codes.redeem_code(db, code=issued.code, company_id=OTHER_COMPANY, now=NOW)
    assert refused.value.reason == "wrong_company"
    # The refusal is audited under the company that owns the code.
    assert db.rows["audit_events"][-1]["company_id"] == COMPANY
    # The real owner can still use it.
    codes.redeem_code(db, code=issued.code, company_id=COMPANY, now=NOW)


def test_a_race_between_two_redemptions_lets_only_one_through():
    db = _FakeDB()
    issued = _issue(db)
    original_table = db.table

    def table(name):
        query = original_table(name)
        if name == codes.TABLE:
            original_update = query.update

            def update(values):
                if "redeemed_at" in values:  # another redemption claimed it first
                    db.rows[codes.TABLE][0]["redeemed_at"] = NOW.isoformat()
                return original_update(values)
            query.update = update
        return query

    db.table = table
    with pytest.raises(codes.CodeError) as refused:
        codes.redeem_code(db, code=issued.code, company_id=COMPANY, now=NOW)
    assert refused.value.reason == "replayed"


@pytest.mark.parametrize("code", ["", "lbrc_short", "x" * 48, "lbrc_" + "a" * 42 + "!", None])
def test_malformed_or_unknown_codes_get_the_same_refusal(code):
    db = _FakeDB()
    with pytest.raises(codes.CodeError) as refused:
        codes.redeem_code(db, code=code, company_id=COMPANY, now=NOW)
    assert refused.value.status == 403 and refused.value.message == codes.INVALID_CODE
    with pytest.raises(codes.CodeError) as unknown:
        codes.redeem_code(db, code="lbrc_" + "a" * 43, company_id=COMPANY, now=NOW)
    assert unknown.value.message == codes.INVALID_CODE


# ── Endpoints ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_endpoint_issue_then_register_with_code_gives_a_connector_token_once():
    db = _FakeDB()
    user = {"sub": OWNER, "company_id": COMPANY, "role": "owner"}
    issue_response = Response()
    issued = await issue_registration_code(issue_response, user=user, db=db)
    assert issue_response.headers["Cache-Control"] == "no-store"

    reg_response = Response()
    result = await register_with_code(_request(issued.registration_code), reg_response, db=db)
    assert result.connector_token and result.registration_id
    assert reg_response.headers["Cache-Control"] == "no-store"
    (registration,) = db.rows["connector_registrations"]
    assert registration["company_id"] == COMPANY
    assert db.rows[codes.TABLE][0]["registration_id"] == result.registration_id
    assert "connector_registered" in db.events()

    with pytest.raises(HTTPException) as replay:
        await register_with_code(_request(issued.registration_code), Response(), db=db)
    assert replay.value.status_code == 403
    assert len(db.rows["connector_registrations"]) == 1


@pytest.mark.asyncio
async def test_endpoint_refuses_a_code_used_for_another_company():
    db = _FakeDB()
    issued = codes.issue_code(db, company_id=COMPANY, user_id=OWNER, role="owner")
    with pytest.raises(HTTPException) as refused:
        await register_with_code(_request(issued.code, OTHER_COMPANY), Response(), db=db)
    assert refused.value.status_code == 403
    assert db.rows["connector_registrations"] == []


@pytest.mark.asyncio
async def test_endpoint_refuses_when_the_issuer_was_removed_or_demoted():
    db = _FakeDB()
    issued = codes.issue_code(db, company_id=COMPANY, user_id=OWNER, role="owner")
    db.rows["users"][0]["role"] = "viewer"
    with pytest.raises(HTTPException) as refused:
        await register_with_code(_request(issued.code), Response(), db=db)
    assert refused.value.status_code == 403
    assert db.rows["connector_registrations"] == []


@pytest.mark.asyncio
async def test_endpoint_rate_limit_is_a_429():
    db = _FakeDB()
    user = {"sub": OWNER, "company_id": COMPANY, "role": "manager"}
    db.rows["users"][0]["role"] = "manager"
    for _ in range(codes.MAX_CODES_PER_WINDOW):
        await issue_registration_code(Response(), user=user, db=db)
    with pytest.raises(HTTPException) as limited:
        await issue_registration_code(Response(), user=user, db=db)
    assert limited.value.status_code == 429


@pytest.mark.asyncio
async def test_endpoint_refuses_registration_without_an_active_subscription(monkeypatch):
    from app.middleware import subscription_guard
    monkeypatch.setattr(subscription_guard, "get_settings", lambda: SimpleNamespace(billing_enabled=True))
    db = _FakeDB()
    issued = codes.issue_code(db, company_id=COMPANY, user_id=OWNER, role="owner")
    db.rows["company_subscriptions"] = []
    with pytest.raises(HTTPException) as refused:
        await register_with_code(_request(issued.code), Response(), db=db)
    assert refused.value.status_code == 402
    assert db.rows["connector_registrations"] == []


def test_register_with_code_rejects_unexpected_fields():
    with pytest.raises(ValueError):
        RegisterWithCodeRequest(
            company_id=COMPANY, connector_type="qb_desktop", connector_id="pc",
            version="1", registration_code="x", install_secret="nope",
        )


def test_over_http_the_helper_needs_no_user_token_but_the_code_must_be_valid():
    """Through the real app and its middleware: no Authorization header is
    needed (the code is the credential), the answer is never cached, and a
    used code is refused."""
    from unittest.mock import patch

    from fastapi.testclient import TestClient

    from app.api.deps import get_db
    from app.main import app

    db = _FakeDB()
    issued = codes.issue_code(db, company_id=COMPANY, user_id=OWNER, role="owner")
    body = {
        "company_id": COMPANY, "connector_type": "qb_desktop", "connector_id": "office-pc",
        "version": "1.0.6", "registration_code": issued.code,
    }
    app.dependency_overrides[get_db] = lambda: db
    try:
        with patch("app.middleware.module_guard.get_settings",
                   return_value=SimpleNamespace(local_connector_enabled=True)):
            client = TestClient(app)
            first = client.post("/api/connectors/register-with-code", json=body)
            again = client.post("/api/connectors/register-with-code", json=body)
            anonymous_issue = client.post("/api/connectors/registration-code", json={})
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert first.status_code == 200, first.text
    assert first.json()["connector_token"]
    assert first.headers["cache-control"] == "no-store"
    assert again.status_code == 403
    assert anonymous_issue.status_code == 401
