"""Assigning customers to reps, turning people back on, confirming emails, changing plans."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api import account_security as security
from app.api import accounts, billing, team
from app.middleware import subscription_guard
from app.services import entitlements

COMPANY, OWNER_ID, REP = str(uuid4()), str(uuid4()), str(uuid4())
OWNER = {"sub": OWNER_ID, "company_id": COMPANY, "role": "owner"}


class Table:
    """Just enough of the database client to check filters and writes."""

    def __init__(self, db, name):
        self.db, self.name, self.filters, self.write = db, name, {}, None

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def update(self, row):
        self.write = ("update", row)
        return self

    def upsert(self, row, **_):
        self.write = ("upsert", row)
        return self

    def __getattr__(self, _name):
        return lambda *_a, **_k: self

    def execute(self):
        rows = [r for r in self.db.rows.get(self.name, []) if all(r.get(k) == v for k, v in self.filters.items())]
        if self.write:
            kind, row = self.write
            self.db.writes.append((self.name, row))
            if kind == "upsert":
                self.db.rows.setdefault(self.name, []).append(row)
                return SimpleNamespace(data=[row])
            for found in rows:
                found.update(row)
        return SimpleNamespace(data=rows)


class DB:
    def __init__(self, **rows):
        self.rows, self.writes = rows, []

    def table(self, name):
        return Table(self, name)


def user(uid, role, active=True, **extra):
    return {"id": uid, "company_id": COMPANY, "role": role, "is_active": active, "full_name": role, "email": f"{role}@x.co", **extra}


@pytest.mark.asyncio
async def test_only_a_rep_of_this_company_can_be_given_a_customer():
    adapter = SimpleNamespace(get_all_customers=AsyncMock(return_value=[SimpleNamespace(qb_id="c1", name="Bodega")]))
    db = DB(users=[user(REP, "sales_rep"), user(OWNER_ID, "owner"), {**user(str(uuid4()), "sales_rep"), "company_id": "other"}])
    assign = lambda rep, who=OWNER, account="c1": accounts.assign_rep(  # noqa: E731
        account, accounts.AssignRepRequest(rep_id=rep), user=who, adapter=adapter, db=db)
    with patch("app.utils.audit.write_audit_event"):
        assert (await assign(REP))["assigned_rep"] == "sales_rep"
        assert db.writes == [("accounts", {"company_id": COMPANY, "qb_customer_id": "c1", "name": "Bodega", "assigned_rep_id": REP})]
        assert (await assign(None))["assigned_rep"] is None
        for bad in (OWNER_ID, db.rows["users"][2]["id"]):
            with pytest.raises(HTTPException) as error:
                await assign(bad)
            assert error.value.status_code == 422
        with pytest.raises(HTTPException) as error:
            await assign(REP, {**OWNER, "role": "sales_rep"})
        assert error.value.status_code == 403
        with pytest.raises(HTTPException) as error:
            await assign(REP, account="nobody")
        assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_many_customers_go_to_one_rep_together_or_not_at_all():
    adapter = SimpleNamespace(get_all_customers=AsyncMock(return_value=[SimpleNamespace(qb_id=f"c{n}", name=f"Store {n}") for n in (1, 2, 3)]))
    db = DB(users=[user(REP, "sales_rep"), user(OWNER_ID, "owner")])
    assign = lambda ids, rep=REP, who=OWNER: accounts.assign_many(  # noqa: E731
        accounts.AssignManyRequest(account_ids=ids, rep_id=rep), user=who, adapter=adapter, db=db)
    with patch("app.utils.audit.write_audit_event") as audit:
        for ids, rep, who, status in ((["c1", "gone"], REP, OWNER, 404), (["c1"], OWNER_ID, OWNER, 422),
                                      (["c1"], REP, {**OWNER, "role": "sales_rep"}, 403), (["c1"], REP, {**OWNER, "role": "back_office"}, 403)):
            with pytest.raises(HTTPException) as error:
                await assign(ids, rep, who)
            assert error.value.status_code == status
        assert db.writes == [] and not audit.called
        assert await assign(["c1", "c2", "c1"]) == {"count": 2, "assigned_rep_id": REP, "assigned_rep": "sales_rep"}
        (table, rows), = db.writes                      # one write, so never half of them
        assert table == "accounts" and [(r["qb_customer_id"], r["name"], r["assigned_rep_id"], r["company_id"]) for r in rows] == [
            ("c1", "Store 1", REP, COMPANY), ("c2", "Store 2", REP, COMPANY)]
        assert audit.call_args.kwargs["metadata"]["count"] == 2
        assert (await assign(["c3"], None))["assigned_rep"] is None


@pytest.mark.asyncio
async def test_a_person_turned_off_can_be_turned_back_on(monkeypatch):
    db = DB(users=[user(OWNER_ID, "owner"), user(REP, "sales_rep", active=False)])
    monkeypatch.setattr(team, "_db", lambda: db)
    monkeypatch.setattr(team, "_team_settings", lambda: None)
    monkeypatch.setattr(team, "_audit", lambda *a, **k: None)
    monkeypatch.setattr(team, "_require_team_mutation_audit", lambda *a, **k: None)
    assert (await team.reactivate_team_member(REP, actor=OWNER))["status"] == "active"
    assert db.rows["users"][1]["is_active"] is True
    with pytest.raises(HTTPException) as error:
        await team.reactivate_team_member(REP, actor=OWNER)
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_email_link_works_once_and_only_for_the_same_address(monkeypatch):
    store, sent = {}, []
    redis = SimpleNamespace(setex=lambda k, _s, v: store.update({k: v}) or True, getdel=lambda k: store.pop(k, None))
    db = DB(users=[user(OWNER_ID, "owner", email_verified_at=None)])
    for name, value in {"_redis": lambda: redis, "_db": lambda: db, "_settings": lambda: None,
                        "deployed_environment": lambda _s: "production", "identity_email_allowed": lambda *_: True,
                        "trusted_web_origin": lambda _s: "https://lionbi.app",
                        "_send_identity_mail": lambda to, _subject, text, _s: sent.append((to, text))}.items():
        monkeypatch.setattr(security, name, value)
    assert await security.send_verification_email(OWNER_ID, COMPANY, "owner@x.co")
    token = sent[0][1].split("#token=")[1].split()[0]
    assert token not in json.dumps(store)          # only its fingerprint is stored
    assert (await security.verify_email(security.VerifyEmailRequest(token=token)))["status"] == "ok"
    assert db.rows["users"][0]["email_verified_at"]
    with pytest.raises(HTTPException):
        await security.verify_email(security.VerifyEmailRequest(token=token))

    await security.send_verification_email(OWNER_ID, COMPANY, "someone-else@x.co")
    with pytest.raises(HTTPException):
        await security.verify_email(security.VerifyEmailRequest(token=sent[1][1].split("#token=")[1].split()[0]))


def test_unconfirmed_owner_cannot_invite_people():
    assert team._email_is_verified(DB(users=[user(OWNER_ID, "owner", email_verified_at="2026-12-24")]), OWNER)
    assert not team._email_is_verified(DB(users=[user(OWNER_ID, "owner", email_verified_at=None)]), OWNER)


def test_plans_only_promise_what_this_server_does():
    off = SimpleNamespace(logistics_enabled=False, compliance_enabled=False, computer_use_enabled=False)
    with patch("app.config.get_settings", return_value=off):
        labels = entitlements.plan_payload(entitlements.PLANS["enterprise"])["entitlement_labels"]
    assert "Finance workspace" in labels
    assert not {"Multi-location", "API access", "Full logistics pipeline", "Compliance and price posting"} & set(labels)


@pytest.mark.parametrize("on", [False, True])
def test_each_feature_name_belongs_to_its_feature(on):
    switches = SimpleNamespace(logistics_enabled=on, compliance_enabled=on, computer_use_enabled=on)
    with patch("app.config.get_settings", return_value=switches):
        for plan in entitlements.PLANS.values():
            payload = entitlements.plan_payload(plan)
            assert payload["entitlement_labels"] == [
                entitlements.FEATURE_LABELS[f] for f in payload["offered_entitlements"]]
            assert set(payload["offered_entitlements"]) <= set(payload["entitlements"])


def test_companies_that_stopped_paying_get_no_background_work():
    def check(user, db):
        if user["company_id"] == "ended":
            raise HTTPException(status_code=402)
        if user["company_id"] == "unknown":
            raise RuntimeError("billing table offline")

    companies = [{"id": "paying"}, {"id": "ended"}, {"id": "unknown"}]
    with patch.object(subscription_guard, "require_active_subscription", return_value=check):
        with patch.object(subscription_guard, "get_settings", return_value=SimpleNamespace(billing_enabled=True)):
            kept = subscription_guard.companies_with_access(None, companies)
        with patch.object(subscription_guard, "get_settings", return_value=SimpleNamespace(billing_enabled=False)):
            assert subscription_guard.companies_with_access(None, companies) == companies
    assert [c["id"] for c in kept] == ["paying", "unknown"]
