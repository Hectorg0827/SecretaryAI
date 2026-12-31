"""Password reset, team invitations and finance counts on the production server."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException, Response
from pydantic import ValidationError

import tasks.morning_briefing as mb
from app.api import account_security as security
from app.api import team
from app.api import workspace
from app.api.finance_workspace import get_finance_workspace
from app.connectors.qb_online import QBOnlineAdapter
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.utils import deployment

COMPANY = "89399925-ea7d-43f3-91cd-95f9a5636b73"
OWNER = "54bde80b-3d42-4077-a0af-ed3b7384110d"
ACTOR = {"role": "owner", "sub": OWNER, "company_id": COMPANY}


def _settings(**changes):
    return SimpleNamespace(**{
        "secretaryai_deployment_env": "production", "secretaryai_invite_delivery_enabled": True,
        "secretaryai_invite_email_recipient": "", "frontend_url": "https://app.example.com",
        "resend_api_key": "synthetic", "resed_api_key": "", "sendgrid_api_key": "",
        "from_email": "lola@example.com", "intuit_environment": "production", **changes,
    })


class _Redis(dict):
    def setex(self, key, _ttl, value):
        self[key] = value
        return True

    def getdel(self, key):
        return self.pop(key, None)

    def delete(self, key):
        self.pop(key, None)


def _db(users):
    db = MagicMock()

    def query(*_a, **_k):
        filters, q = {}, MagicMock()
        q.eq.side_effect = lambda k, v: (filters.__setitem__(k, v), q)[1]
        q.limit.return_value = q
        q.execute.side_effect = lambda: SimpleNamespace(data=[
            u for u in users if all(u.get(k) == v for k, v in filters.items())])
        return q

    db.table.return_value.select.side_effect = query
    return db


@pytest.fixture
def mail():
    with patch("httpx.post", return_value=SimpleNamespace(status_code=200)) as post:
        yield post


@pytest.mark.parametrize("url", [
    "http://app.example.com", "https://user@app.example.com", "https://app.example.com:444",
    "https://app.example.com/?next=x", "https://app.example.com/path", "https://localhost", "",
    "https://app.example.com:bad", "https://secretaryai-web-staging.up.railway.app",
])
def test_unsafe_or_staging_web_address_is_refused_in_production(url):
    assert deployment.trusted_web_origin(_settings(frontend_url=url)) is None


def test_staging_stays_locked_to_its_host_and_mailbox():
    staging = _settings(secretaryai_deployment_env="staging",
                        secretaryai_invite_email_recipient="pilot@example.com")
    assert deployment.trusted_web_origin(staging) is None
    assert deployment.identity_email_allowed(staging, "pilot@example.com")
    assert not deployment.identity_email_allowed(staging, "someone@example.com")
    staging.secretaryai_invite_email_recipient = ""
    assert not deployment.identity_email_allowed(staging, "")


def test_unknown_environment_gets_nothing():
    unknown = _settings(secretaryai_deployment_env="")
    assert not deployment.identity_email_allowed(unknown, "a@example.com")
    assert deployment.trusted_web_origin(unknown) is None
    for module, gate in ((security, "_settings"), (team, "_team_settings")):
        with patch.object(module, "get_settings", return_value=unknown):
            with pytest.raises(HTTPException) as error:
                getattr(module, gate)()
        assert error.value.status_code == 404


@pytest.fixture
def recovery(monkeypatch):
    store = _Redis()
    settings = _settings()
    monkeypatch.setattr(security, "get_settings", lambda: settings)
    monkeypatch.setattr(security, "_redis", lambda: store)
    monkeypatch.setattr(security, "_EMAIL_LIMITER", MagicMock(is_allowed=lambda _k: True))
    monkeypatch.setattr(security, "_require_audit", MagicMock())
    monkeypatch.setattr(security, "_db", lambda: _db([{
        "id": OWNER, "company_id": COMPANY, "email": "owner@example.com",
        "hashed_password": "hash", "is_active": True}]))
    return settings, store


@pytest.mark.asyncio
async def test_production_reset_replies_first_then_emails_only_real_accounts(recovery, mail):
    _, store = recovery
    replies = []
    for address in ("Owner@Example.com", "nobody@example.com"):
        background = BackgroundTasks()
        replies.append(await security.forgot_password(
            security.ForgotPasswordRequest(email=address), background))
        mail.assert_not_called() if not store else None
        await background()
    assert replies[0] == replies[1]
    assert mail.call_count == 1 and len(store) == 1
    sent = mail.call_args.kwargs["json"]
    assert sent["to"] == ["owner@example.com"]
    assert "https://app.example.com/reset-password#token=" in sent["text"]
    assert "staging" not in json.dumps(sent).lower()


@pytest.mark.asyncio
async def test_production_says_so_when_account_email_is_off(recovery, mail):
    recovery[0].secretaryai_invite_delivery_enabled = False
    for address in ("owner@example.com", "nobody@example.com"):
        with pytest.raises(HTTPException) as error:
            await security.forgot_password(security.ForgotPasswordRequest(email=address))
        assert error.value.status_code == 503
    mail.assert_not_called()


@pytest.fixture
def inviting(monkeypatch):
    settings, store = _settings(), _Redis()
    monkeypatch.setattr(team, "get_settings", lambda: settings)
    monkeypatch.setattr(team, "_redis", lambda: store)
    monkeypatch.setattr(team, "_db", lambda: _db([{
        "id": OWNER, "company_id": COMPANY, "role": "owner", "is_active": True,
        "email_verified_at": "2026-12-01T00:00:00+00:00"}]))
    monkeypatch.setattr(team, "_require_invitation_audit", MagicMock())
    monkeypatch.setattr(team, "_audit", MagicMock())
    monkeypatch.setattr(team, "_COMPANY_INVITE_LIMITER", MagicMock(is_allowed=lambda _k: True))
    return settings, store


def _invite():
    return team.invite_manager(
        team.InviteTeamRequest(email="new@example.com", full_name="New Person"), ACTOR)


@pytest.mark.asyncio
async def test_production_owner_can_invite_a_real_address(inviting, mail):
    assert (await _invite())["status"] == "sent"
    sent = mail.call_args.kwargs["json"]
    assert sent["to"] == ["new@example.com"]
    assert "https://app.example.com/accept-invite#token=" in sent["text"]
    assert "staging" not in json.dumps(sent).lower()


@pytest.mark.asyncio
async def test_production_invitations_need_the_switch_and_a_daily_allowance(inviting, mail, monkeypatch):
    monkeypatch.setattr(team, "_COMPANY_INVITE_LIMITER", MagicMock(is_allowed=lambda _k: False))
    with pytest.raises(HTTPException) as error:
        await _invite()
    assert error.value.status_code == 429
    inviting[0].secretaryai_invite_delivery_enabled = False
    with pytest.raises(HTTPException) as error:
        await _invite()
    assert error.value.status_code == 503
    mail.assert_not_called()
    assert not inviting[1]


@pytest.mark.parametrize("name", ["Win https://bad.example", "Ann\nClick here"])
def test_invitation_name_cannot_carry_a_link_or_extra_lines(name):
    with pytest.raises(ValidationError):
        team.InviteTeamRequest(email="new@example.com", full_name=name)


@pytest.mark.asyncio
@pytest.mark.parametrize(("environment", "allowed"), [("production", True), ("staging", False), ("", False)])
async def test_live_quickbooks_counts_only_from_the_production_server(environment, allowed):
    adapter = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
    adapter._qb = MagicMock(spec=QBOnlineAdapter)
    adapter._qb.get_invoice_headers_read_only = AsyncMock(return_value=[])
    with patch("app.config.get_settings",
               return_value=_settings(secretaryai_deployment_env=environment)):
        if allowed:
            assert await adapter.get_qbo_finance_document_headers_read_only("ar") == []
        else:
            with pytest.raises(RuntimeError):
                await adapter.get_qbo_finance_document_headers_read_only("ar")
            adapter._qb.get_invoice_headers_read_only.assert_not_called()


@pytest.mark.asyncio
async def test_production_finance_page_shows_live_counts_from_the_daily_refresh():
    """The daily refresh gathers the counts, and the page then displays them."""
    from datetime import datetime, timezone
    settings = _settings()
    adapter = MagicMock()
    adapter.get_qbo_finance_document_headers_read_only = AsyncMock(return_value=[
        {"id": "1", "balance": "10", "due_date": None}])
    base = {"source_read_status": "completed", "source_quality": "partial"}
    with patch.object(mb, "get_settings", return_value=settings), \
         patch.object(mb, "compute_dashboard_payload",
                      AsyncMock(side_effect=lambda _a: dict(base))):
        payload = await mb._dashboard_payload(adapter, {"qb_type": "online"})
        desktop = await mb._dashboard_payload(adapter, {"qb_type": "desktop"})
    assert "finance_document_coverage" not in desktop
    snapshot = {"generated_at": datetime.now(timezone.utc).isoformat(), "payload": payload}
    db = _db([{"id": OWNER, "company_id": COMPANY, "role": "owner", "is_active": True,
        "email_verified_at": "2026-12-01T00:00:00+00:00"}])
    with patch("app.api.finance_workspace.get_settings", return_value=settings), \
         patch("app.api.finance_workspace.read_snapshot", return_value=snapshot):
        page = await get_finance_workspace(Response(), user=ACTOR, db=db)
    assert page["sections"]["ar"]["open_count"] == 1
    assert "sandbox" not in json.dumps(page).lower()


def test_team_home_explains_an_out_of_date_finance_snapshot():
    old = {"generated_at": "2020-01-01T00:00:00+00:00",
           "payload": {"source_read_status": "completed", "source_quality": "partial"}}
    with patch("app.config.get_settings", return_value=_settings()), \
         patch("app.scheduler.dashboard_snapshot.read_snapshot", return_value=old):
        assert workspace._ar_ap(MagicMock(), ACTOR)["status"] == "not_assessed"
