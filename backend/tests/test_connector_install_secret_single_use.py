"""
A connector install secret registers one connector, then stops working.

Ported from PR #108 (commit 1b5808e). The connector's own help text calls the
install secret "one-time" (connector/main.py: SECRETARY_INSTALL_SECRET), but
the server kept accepting it forever, so anyone in the company who later saw
it could register another connector and get a 100-day connector token. The
secret is now claimed atomically by the registration that uses it.

Expiry after 24 hours (the other half of the PR #108 fix) needs a new
database column and is listed for an owner decision in docs/ops/PR108_REVIEW.md.
"""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.connectors import register_connector
from app.domain.connector_protocol import ConnectorType, RegisterRequest

COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
RAW_SECRET = "high-entropy-synthetic-install-secret"
DIGEST = "sha256:" + hashlib.sha256(RAW_SECRET.encode()).hexdigest()


class _Query:
    """A tiny stateful stand-in for the PostgREST calls register_connector makes."""

    def __init__(self, db, table):
        self.db, self.table = db, table
        self.filters: dict = {}
        self.mode, self.values = "select", None

    def select(self, *_):
        return self

    def update(self, values):
        self.mode, self.values = "update", values
        return self

    def upsert(self, values, **_):
        self.mode, self.values = "upsert", values
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def execute(self):
        rows = self.db.rows[self.table]
        if self.mode == "upsert":
            row = {"id": f"reg-{len(rows) + 1}", **self.values}
            rows.append(row)
            return SimpleNamespace(data=[row])
        matched = [r for r in rows if all(r.get(k) == v for k, v in self.filters.items())]
        if self.mode == "update":
            for row in matched:
                row.update(self.values)
        return SimpleNamespace(data=[dict(r) for r in matched])


class _FakeDB:
    def __init__(self):
        self.rows = {
            "companies": [{"id": COMPANY, "connector_install_secret": DIGEST}],
            "connector_registrations": [],
        }

    def table(self, name):
        return _Query(self, name)


def _request(connector_id: str) -> RegisterRequest:
    return RegisterRequest(
        company_id=COMPANY, connector_type=ConnectorType.QB_DESKTOP,
        connector_id=connector_id, version="1.0.6", install_secret=RAW_SECRET,
    )


@pytest.mark.asyncio
async def test_the_secret_registers_one_connector_and_then_stops_working():
    db = _FakeDB()
    user = {"sub": "owner-1", "company_id": COMPANY, "role": "owner"}

    first = await register_connector(_request("office-pc"), user=user, db=db)
    assert first.registration_id == "reg-1"
    assert db.rows["companies"][0]["connector_install_secret"] is None

    with pytest.raises(HTTPException) as refused:
        await register_connector(_request("someone-elses-pc"), user=user, db=db)
    assert refused.value.status_code == 403
    assert len(db.rows["connector_registrations"]) == 1


@pytest.mark.asyncio
async def test_a_secret_already_used_by_a_parallel_registration_is_refused():
    """The claim is a conditional update: if it matches nothing, nothing registers."""
    db = _FakeDB()
    user = {"sub": "owner-1", "company_id": COMPANY, "role": "owner"}
    original_table = db.table

    def table(name):
        query = original_table(name)
        if name == "companies":
            original_update = query.update

            def update(values):
                # Another request claimed the secret between our read and our claim.
                db.rows["companies"][0]["connector_install_secret"] = None
                return original_update(values)
            query.update = update
        return query

    db.table = table
    with pytest.raises(HTTPException) as refused:
        await register_connector(_request("office-pc"), user=user, db=db)
    assert refused.value.status_code == 403
    assert db.rows["connector_registrations"] == []
