"""Production team invitations + password recovery, with no real network or mail.

Production sends identity emails to real staff/customer addresses, but only when
live email is explicitly approved and FRONTEND_URL is a clean HTTPS origin.
Staging keeps its single-mailbox lock (covered by the existing staging suites).
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.api import account_security as security
from app.api import identity_email_policy as policy
from app.api import team
from app.auth.jwt import hash_password, verify_password

COMPANY = "89399925-ea7d-43f3-91cd-95f9a5636b73"
OWNER = "54bde80b-3d42-4077-a0af-ed3b7384110d"
STAFF = "d60b1f3e-76b8-4132-bd68-be88151c3554"
ACTOR = {"role": "owner", "sub": OWNER, "company_id": COMPANY}


def _prod_settings(**overrides):
    values = dict(
        secretaryai_deployment_env="production",
        secretaryai_email_delivery_mode="live",
        secretaryai_live_email_delivery_approved=True,
        secretaryai_invite_delivery_enabled=False,
        secretaryai_invite_email_recipient="",
        frontend_url="https://app.lionbi.app",
        resend_api_key="test-only-resend-key", resed_api_key="", sendgrid_api_key="",
        from_email="lola@lionbi.app",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class MemoryRedis:
    def __init__(self):
        self.data = {}

    def setex(self, key, _ttl, value):
        self.data[key] = value
        return True

    def getdel(self, key):
        return self.data.pop(key, None)

    def delete(self, key):
        return int(self.data.pop(key, None) is not None)


class Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.filters, self.to_insert, self.change = {}, None, None

    def select(self, *_): return self
    def limit(self, *_): return self
    def order(self, *_): return self

    def eq(self, key, val):
        self.filters[key] = val
        return self

    def insert(self, row):
        self.to_insert = row
        return self

    def update(self, row):
        self.change = row
        return self

    def execute(self):
        if self.name == "audit_events":
            self.db.events.append(self.to_insert)
            return SimpleNamespace(data=[{"id": "audit-1", **(self.to_insert or {})}])
        if self.to_insert is not None:
            new = {**self.to_insert, "id": f"new-{len(self.db.users)}"}
            self.db.users.append(new)
            return SimpleNamespace(data=[new])
        rows = [r for r in self.db.users if all(r.get(k) == v for k, v in self.filters.items())]
        if self.change is not None:
            for r in rows:
                r.update(self.change)
        return SimpleNamespace(data=[dict(r) for r in rows])


class FakeDB:
    def __init__(self):
        self.events = []
        self.users = [
            {"id": OWNER, "company_id": COMPANY, "email": "owner@distributor.com", "role": "owner",
             "is_active": True, "hashed_password": hash_password("OriginalPassword123")},
            {"id": STAFF, "company_id": COMPANY, "email": "rep@distributor.com", "role": "sales_rep",
             "is_active": True, "hashed_password": hash_password("StaffPassword123")},
        ]

    def table(self, name):
        assert name in {"users", "audit_events"}
        return Query(self, name)


# ── Policy ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("env,expected", [("production", True), ("staging", True),
                                          ("", False), ("dev", False), ("prod", False)])
def test_only_staging_and_production_expose_identity_routes(env, expected):
    settings = SimpleNamespace(secretaryai_deployment_env=env)
    if expected:
        assert policy.require_supported_env(settings) is settings
    else:
        with pytest.raises(HTTPException) as exc:
            policy.require_supported_env(settings)
        assert exc.value.status_code == 404


def test_production_delivery_requires_explicit_live_approval():
    assert policy.delivery_enabled(_prod_settings())
    assert not policy.delivery_enabled(_prod_settings(secretaryai_live_email_delivery_approved=False))
    assert not policy.delivery_enabled(_prod_settings(secretaryai_email_delivery_mode="disabled"))
    assert policy.delivery_enabled(_prod_settings(secretaryai_email_delivery_mode="disabled",
                                                  secretaryai_invite_delivery_enabled=True))


@pytest.mark.parametrize("url", [
    "http://app.lionbi.app", "https://localhost", "https://127.0.0.1", "https://app.lionbi.app:8443",
    "https://user:pw@app.lionbi.app", "https://app.lionbi.app/?x=1", "https://app.lionbi.app/#f",
    "https://app.lionbi.app/admin", "https://secretaryai-web-staging.up.railway.app", "", "app.lionbi.app",
])
def test_production_links_fail_closed_on_unsafe_frontend_url(url):
    with pytest.raises(HTTPException) as exc:
        policy.safe_link(_prod_settings(frontend_url=url), "accept-invite", "t", unsafe_detail="unsafe")
    assert exc.value.status_code == 503


def test_production_links_use_customer_domain_and_fragment_token():
    for url in ("https://app.lionbi.app", "https://APP.lionbi.app/"):
        link = policy.safe_link(_prod_settings(frontend_url=url), "reset-password", "abc", unsafe_detail="x")
        assert link == "https://app.lionbi.app/reset-password#token=abc"


def test_staging_links_remain_locked_to_staging_host():
    staging = SimpleNamespace(secretaryai_deployment_env="staging", frontend_url="https://app.lionbi.app")
    with pytest.raises(HTTPException):
        policy.safe_link(staging, "accept-invite", "t", unsafe_detail="x")


# ── Team invitations ──────────────────────────────────────────────────────────

@pytest.fixture
def prod_team(monkeypatch):
    db, redis, settings, sent = FakeDB(), MemoryRedis(), _prod_settings(), []
    monkeypatch.setattr(team, "_db", lambda: db)
    monkeypatch.setattr(team, "_redis", lambda: redis)
    monkeypatch.setattr(team, "get_settings", lambda: settings)
    monkeypatch.setattr(team, "_send_invite_email",
                        lambda email, name, link, _, role="manager": sent.append((email, name, link, role)))
    monkeypatch.setattr(team, "_audit", Mock())
    finance_audit = Mock()
    monkeypatch.setattr(team, "_require_finance_audit", finance_audit)
    monkeypatch.setattr(team, "_require_invitation_audit", Mock())
    return db, redis, settings, sent, finance_audit


@pytest.mark.asyncio
@pytest.mark.parametrize("role,email", [
    ("sales_rep", "maria@acme-wholesale.com"),
    ("back_office", "ops@another-distributor.net"),
    ("manager", "gm@bigbev.co"),
    ("ar_specialist", "ar@bigbev.co"),
])
async def test_production_owner_invites_real_staff_and_they_activate(prod_team, role, email):
    db, redis, _, sent, finance_audit = prod_team
    result = await team.invite_manager(team.InviteTeamRequest(email=email, full_name="Real Staff", role=role), ACTOR)
    assert result == {"status": "sent", "role": role, "expires_in_hours": 48}
    assert sent[-1][0] == email and sent[-1][3] == role
    assert sent[-1][2].startswith("https://app.lionbi.app/accept-invite#token=")
    assert finance_audit.called is (role in team._FINANCE_ROLES)
    token = sent[-1][2].split("#token=")[1]
    assert token not in repr(result) and all(token not in v for v in redis.data.values())

    accepted = await team.accept_invitation(team.AcceptInviteRequest(token=token, password="NewStaffPass123"))
    assert accepted["role"] == role
    assert db.users[-1]["company_id"] == COMPANY and db.users[-1]["role"] == role
    with pytest.raises(HTTPException) as replay:
        await team.accept_invitation(team.AcceptInviteRequest(token=token, password="NewStaffPass123"))
    assert replay.value.status_code == 400


@pytest.mark.asyncio
async def test_production_invites_fail_closed_without_live_approval_or_owner(prod_team):
    _, redis, settings, sent, _ = prod_team
    invite = team.InviteTeamRequest(email="x@customer.com", full_name="Real Staff", role="sales_rep")
    with pytest.raises(HTTPException) as denied:
        await team.invite_manager(invite, {**ACTOR, "role": "manager"})
    assert denied.value.status_code == 403
    settings.secretaryai_live_email_delivery_approved = False
    with pytest.raises(HTTPException) as disabled:
        await team.invite_manager(invite, ACTOR)
    assert disabled.value.status_code == 503
    settings.secretaryai_live_email_delivery_approved = True
    settings.frontend_url = "http://app.lionbi.app"
    with pytest.raises(HTTPException) as unsafe:
        await team.invite_manager(invite, ACTOR)
    assert unsafe.value.status_code == 503
    assert not redis.data and not sent  # token revoked on failure, nothing sent


@pytest.mark.asyncio
async def test_production_owner_manages_team(prod_team):
    db, _, _, _, _ = prod_team
    members = await team.list_team_members(ACTOR)
    assert {m["id"] for m in members["members"]} == {OWNER, STAFF}
    changed = await team.change_team_member_role(UUID(STAFF), team.ChangeTeamRoleRequest(role="back_office"), ACTOR)
    assert changed["role"] == "back_office" and db.users[1]["role"] == "back_office"
    removed = await team.deactivate_team_member(UUID(STAFF), ACTOR)
    assert removed["status"] == "deactivated" and db.users[1]["is_active"] is False


def test_production_invite_email_is_branded_without_staging(monkeypatch):
    import httpx
    calls = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: calls.append((url, kw)) or SimpleNamespace(status_code=200))
    link = "https://app.lionbi.app/accept-invite#token=test"
    team._send_invite_email("maria@acme-wholesale.com", "Maria Lopez", link, _prod_settings(), "sales_rep")
    payload = calls[0][1]["json"]
    assert payload["to"] == ["maria@acme-wholesale.com"]
    assert payload["subject"] == "Lion BI — Sales Representative invitation"
    assert link in payload["text"] and "staging" not in (payload["subject"] + payload["text"]).lower()
    team._send_invite_email("gm@bigbev.co", "Gina", link, _prod_settings())
    assert calls[1][1]["json"]["subject"] == "Lion BI — Manager invitation"
    with pytest.raises(HTTPException) as exc:
        team._send_invite_email("gm@bigbev.co", "Gina", link,
                                _prod_settings(secretaryai_email_delivery_mode="disabled"))
    assert exc.value.status_code == 503 and len(calls) == 2


# ── Password recovery ─────────────────────────────────────────────────────────

@pytest.fixture
def prod_security(monkeypatch):
    db, redis, settings, sent = FakeDB(), MemoryRedis(), _prod_settings(), []
    monkeypatch.setattr(security, "get_settings", lambda: settings)
    monkeypatch.setattr(security, "_db", lambda: db)
    monkeypatch.setattr(security, "_redis", lambda: redis)
    monkeypatch.setattr(security, "_send_reset_mail", lambda email, url, _: sent.append((email, url)))
    monkeypatch.setattr(security._EMAIL_LIMITER, "is_allowed", lambda _: True)
    monkeypatch.setattr(security._CHANGE_LIMITER, "is_allowed", lambda _: True)
    return db, redis, settings, sent


@pytest.mark.asyncio
async def test_production_forgot_and_reset_password_for_any_registered_user(prod_security):
    db, _, settings, sent = prod_security
    generic = await security.forgot_password(security.ForgotPasswordRequest(email="REP@distributor.com"))
    assert generic["status"] == "ok"
    assert sent[0][0] == "rep@distributor.com"
    assert sent[0][1].startswith("https://app.lionbi.app/reset-password#token=")
    # Non-enumerating: unknown addresses get the identical answer and no mail.
    assert await security.forgot_password(security.ForgotPasswordRequest(email="nobody@x.com")) == generic
    assert len(sent) == 1

    token = sent[0][1].split("#token=")[1]
    done = await security.reset_password(security.ResetPasswordRequest(token=token, new_password="BrandNewPass456"))
    assert done["status"] == "ok"
    assert verify_password("BrandNewPass456", db.users[1]["hashed_password"])
    with pytest.raises(HTTPException) as replay:
        await security.reset_password(security.ResetPasswordRequest(token=token, new_password="AnotherPass789"))
    assert replay.value.status_code == 400

    settings.secretaryai_live_email_delivery_approved = False
    assert await security.forgot_password(security.ForgotPasswordRequest(email="rep@distributor.com")) == generic
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_production_change_password(prod_security):
    db, _, _, _ = prod_security
    result = await security.change_password(
        security.ChangePasswordRequest(current_password="OriginalPassword123", new_password="ChangedPass321"), ACTOR)
    assert result["status"] == "ok" and result["access_token"]
    assert verify_password("ChangedPass321", db.users[0]["hashed_password"])


def test_production_reset_email_is_branded_without_staging(monkeypatch):
    import httpx
    calls = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: calls.append(kw) or SimpleNamespace(status_code=202))
    url = "https://app.lionbi.app/reset-password#token=t"
    security._send_reset_mail("rep@distributor.com", url, _prod_settings())
    payload = calls[0]["json"]
    assert payload["subject"] == "Lion BI — Reset your password"
    assert url in payload["text"] and "staging" not in payload["text"].lower()
