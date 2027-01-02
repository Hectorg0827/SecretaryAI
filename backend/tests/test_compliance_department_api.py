"""Compliance department API: tenant isolation, verify workflow, drafts, no auto-filing."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import compliance_department as dept
from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.intelligence.compliance.department import seeds

A = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"
OWNER_A = "33333333-3333-3333-3333-333333333333"
OWNER_B = "44444444-4444-4444-4444-444444444444"


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload = db, table, [], "select", None
        self.market_only = False
        self.bounds = None

    def select(self, _cols="*"):
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def is_(self, field, value):
        assert value == "null"
        if self.market_only:
            assert field == "payload->market_access"
        else:
            self.filters.append((field, None))
        return self

    @property
    def not_(self):
        self.market_only = True
        return self

    def order(self, field):
        return self

    def range(self, start, end):
        self.bounds = (start, end)
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, changes):
        self.op, self.payload = "update", changes
        return self

    def _match(self, row):
        return all(str(row.get(f)) == str(v) if v is not None else row.get(f) is None
                   for f, v in self.filters)

    def execute(self):
        if self.table in self.db.fail:
            raise RuntimeError("provider down")
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            row = dict(self.payload)
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
            row.setdefault("updated_at", row["created_at"])
            rows.append(row)
            self.db.writes.append((self.table, "insert", row))
            return SimpleNamespace(data=[dict(row)])
        matched = [r for r in rows if self._match(r) and (not self.market_only or (r.get("payload") or {}).get("market_access"))]
        if self.bounds:
            matched = matched[self.bounds[0]:self.bounds[1]+1]
        if self.op == "update":
            for r in matched:
                r.update(self.payload)
            self.db.writes.append((self.table, "update", self.payload))
        return SimpleNamespace(data=[dict(r) for r in matched])


class Db:
    def __init__(self):
        self.fail: set[str] = set()
        self.writes: list = []
        self.tables: dict[str, list[dict]] = {
            "compliance_jurisdictions": [dict(j) for j in seeds.build_jurisdictions()],
            "compliance_rulebook_rules": [],
        }
        for s in seeds.build_seed_rules():
            row = dict(s, id=str(uuid.uuid4()), company_id=None, version=1, value_json={})
            self.tables["compliance_rulebook_rules"].append(row)

    def table(self, name):
        return Query(self, name)

    def rpc(self, name):
        assert name == 'compliance_market_access_ready'
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=True))

    def seed_id(self, key, jurisdiction, category):
        return next(r["id"] for r in self.tables["compliance_rulebook_rules"]
                    if r["company_id"] is None and r["rule_key"] == key
                    and r["jurisdiction_code"] == jurisdiction and r["product_category"] == category)


@pytest.fixture
def env():
    app = FastAPI()
    app.include_router(dept.router, prefix="/d")
    db = Db()
    state = {"user": {"sub": OWNER_A, "company_id": A, "role": "owner"}}
    app.dependency_overrides[get_current_user] = lambda: state["user"]
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), db, state


LINE = {"sku": "W1", "product_category": "wine", "container_ml": "750ml", "cases": "10",
        "units_per_case": "12", "abv_pct": "13.5"}


def _draft(client):
    return client.post("/d/excise/drafts", json={
        "scope": "state", "state_code": "NY", "period_start": "2026-11-01",
        "period_end": "2026-11-30", "lines": [LINE]})


def test_mounted_behind_compliance_gate(monkeypatch):
    from app.main import app
    from app.middleware import module_guard
    real = module_guard.get_settings()
    monkeypatch.setattr(module_guard, "get_settings",
                        lambda: SimpleNamespace(**{**real.__dict__, "compliance_enabled": False}))
    assert "/api/compliance/department/rulebook/rules" in app.openapi()["paths"]
    app.dependency_overrides[get_current_user] = lambda: {
        "sub": OWNER_A, "company_id": A, "role": "owner"}
    app.dependency_overrides[get_db] = lambda: Db()
    try:
        resp = TestClient(app).get("/api/compliance/department/calendar")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)
    # With COMPLIANCE_ENABLED off (the default) the module gate refuses the request.
    assert resp.status_code == 403 and "disabled" in resp.json()["detail"]


def test_seeds_listed_as_unverified_never_usable(env):
    client, _, _ = env
    body = client.get("/d/rulebook/rules?jurisdiction=US-NY").json()
    assert body["count"] > 0
    assert not any(r["usable_as_fact"] for r in body["rules"])
    res = client.get("/d/rulebook/resolve?rule_key=excise_rate&jurisdiction=US-NY&category=wine").json()
    assert res["usable_as_fact"] is False
    assert "UNVERIFIED" in res["lola_statement"] and "confirm" in res["lola_statement"]


def test_unverified_rate_blocks_draft_then_verification_unblocks(env):
    client, db, _ = env
    resp = _draft(client)
    assert resp.status_code == 201
    draft = resp.json()
    assert draft["blockers"] and draft["grand_total_tax_due"] is None
    assert "company_id" not in draft
    # Blocked drafts cannot go to review.
    r = client.post(f"/d/excise/drafts/{draft['id']}/status", json={"status": "ready_for_review"})
    assert r.status_code == 409

    seed_id = db.seed_id("excise_rate", "US-NY", "wine")
    bad = client.post(f"/d/rulebook/rules/{seed_id}/verify",
                      json={"source_url": "http://not-https.gov", "note": "checked the table"})
    assert bad.status_code == 422
    ok = client.post(f"/d/rulebook/rules/{seed_id}/verify",
                     json={"source_url": "https://example.gov/ny-rates", "value_decimal": "0.30",
                           "note": "Checked the official rate table today"})
    assert ok.status_code == 200, ok.text
    verified = ok.json()
    assert verified["usable_as_fact"] and verified["supersedes_id"] == seed_id
    assert verified["checked_by"] == OWNER_A
    # The shared seed itself was not modified.
    seed_row = next(r for r in db.tables["compliance_rulebook_rules"] if r["id"] == seed_id)
    assert seed_row["status"] == "unverified" and seed_row["company_id"] is None

    draft2 = _draft(client).json()
    assert draft2["blockers"] == [] and draft2["grand_total_tax_due"] == "7.13"
    csv_text = client.get(f"/d/excise/drafts/{draft2['id']}/csv").text
    assert "GRAND_TOTAL_TAX_DUE,7.13" in csv_text and "Not filed" in csv_text

    hist = client.get(f"/d/rulebook/rules/{verified['id']}/history").json()
    assert [v["id"] for v in hist["versions"]] == [verified["id"], seed_id]
    assert hist["events"][0]["event_type"] == "verified"

    # Re-verification retires the earlier verified version (one live version).
    again = client.post(f"/d/rulebook/rules/{verified['id']}/verify",
                        json={"source_url": "https://example.gov/ny-rates",
                              "note": "Annual re-check completed"}).json()
    old = next(r for r in db.tables["compliance_rulebook_rules"] if r["id"] == verified["id"])
    assert old["status"] == "retired" and again["version"] > verified["version"]


def test_other_tenant_cannot_see_or_use_verified_rule(env):
    client, db, state = env
    seed_id = db.seed_id("excise_rate", "US-NY", "wine")
    client.post(f"/d/rulebook/rules/{seed_id}/verify",
                json={"source_url": "https://example.gov/r", "value_decimal": "0.30",
                      "note": "Checked the official rate table today"})
    draft_a = _draft(client).json()
    state["user"] = {"sub": OWNER_B, "company_id": B, "role": "owner"}
    assert _draft(client).json()["blockers"]
    assert client.get(f"/d/excise/drafts/{draft_a['id']}").status_code == 404
    assert all(d["created_by"] == OWNER_B for d in client.get("/d/excise/drafts").json()["drafts"])
    rules = client.get("/d/rulebook/rules?jurisdiction=US-NY").json()["rules"]
    assert all(r["scope"] == "shared_seed" for r in rules)


def test_viewer_cannot_verify_and_client_company_id_ignored(env):
    client, db, state = env
    state["user"] = {"sub": OWNER_A, "company_id": A, "role": "viewer"}
    seed_id = db.seed_id("excise_rate", "US-NY", "wine")
    r = client.post(f"/d/rulebook/rules/{seed_id}/verify",
                    json={"source_url": "https://example.gov/r", "value_decimal": "1",
                          "note": "Checked the official rate table today"})
    assert r.status_code == 403
    state["user"] = {"sub": OWNER_A, "company_id": A, "role": "owner"}
    r = client.post("/d/rulebook/rules", json={
        "rule_key": "trade_practice.gift", "rule_kind": "trade_practice",
        "jurisdiction_code": "US-NJ", "title": "NJ gift limit", "company_id": B,
        "value_json": {"max_value_usd": "10"}})
    assert r.status_code == 201 and r.json()["status"] == "proposed"
    saved = db.tables["compliance_rulebook_rules"][-1]
    assert saved["company_id"] == A
    # A proposal is not usable until verified.
    out = client.post("/d/trade-practice/check", json={
        "kind": "gift", "value_usd": "25", "jurisdictions": ["US-NJ"]}).json()
    assert out["overall"] == "needs_person_review"


def test_packet_cannot_skip_signoff_and_never_files(env):
    client, _, _ = env
    p = client.post("/d/filings/packets", json={
        "packet_type": "ttb_excise_return_prep", "jurisdiction_code": "US",
        "period_start": "2026-11-01", "period_end": "2026-11-30",
        "operations": {"removals_note": "from sales export"}}).json()
    assert p["status"] == "draft" and "does not file" in p["payload"]["notice"]
    assert "confirm" in p["payload"]["deadline"] or "look this up" in p["payload"]["deadline"]
    r = client.post(f"/d/filings/packets/{p['id']}/status", json={"status": "submitted_externally"})
    assert r.status_code == 409
    assert client.post(f"/d/filings/packets/{p['id']}/status",
                       json={"status": "ready_for_review"}).status_code == 200
    signed = client.post(f"/d/filings/packets/{p['id']}/status", json={"status": "signed_off"}).json()
    assert signed["signed_by"] == OWNER_A
    r = client.post(f"/d/filings/packets/{p['id']}/status", json={"status": "submitted_externally"})
    assert r.status_code == 422
    r = client.post(f"/d/filings/packets/{p['id']}/status",
                    json={"status": "submitted_externally", "external_reference": "CONF-123"})
    assert r.status_code == 200
    events = client.get(f"/d/filings/packets/{p['id']}/history").json()["events"]
    assert [e["to_status"] for e in events] == ["draft", "ready_for_review", "signed_off",
                                                "submitted_externally"]


def test_journey_calendar_and_recall(env):
    client, _, _ = env
    item = client.post("/d/journey/items", json={
        "item_type": "hemp_coa", "title": "COA lot 7", "sku": "H1", "expires_on": "2027-01-10",
        "product_category": "hemp_thc"}).json()
    assert item["renewal_reminder_days"] == 30 and item["checklist"]
    assert client.post(f"/d/journey/items/{item['id']}/status",
                       json={"status": "approved"}).status_code == 409
    assert client.post("/d/journey/items", json={"item_type": "bogus", "title": "x y"}).status_code == 422
    client.post("/d/calendar/entries", json={"title": "Lawyer review", "due_on": "2027-01-02"})
    cal = client.get("/d/calendar?days=60").json()
    titles = [e["title"] for e in cal["entries"]]
    assert "Expires: COA lot 7" in titles and "Lawyer review" in titles
    assert cal["needs_confirmation"]  # deadlines are not verified yet
    rec = client.post("/d/recalls", json={"sku": "H1", "lot_code": "7",
                                          "reason": "Lab result over limit"}).json()
    assert rec["affected"]["traceability_connected"] is False
    assert rec["affected"]["shipments"] == []
    assert client.post(f"/d/recalls/{rec['id']}/status",
                       json={"status": "retrieving"}).status_code == 409
    assert client.get("/d/recalls?sku=H1&lot_code=7").json()["recalls"][0]["id"] == rec["id"]


def test_source_failure_is_503_not_empty(env):
    client, db, _ = env
    db.fail.add("compliance_rulebook_rules")
    assert client.get("/d/rulebook/rules").status_code == 503
    assert _draft(client).status_code == 503


def test_calculator_endpoint_exact(env):
    client, _, _ = env
    out = client.post("/d/excise/calculate", json=[{"container_ml": "750ml", "units": "12",
                                                     "abv_pct": "40"}]).json()
    assert out["lines"][0]["wine_gallons"] == "2.3775"
    assert out["lines"][0]["proof_gallons"] == "1.9020"


def _verify_deadline(client, db, key, day):
    seed_id = db.seed_id(key, "US", "all")
    r = client.post(f"/d/rulebook/rules/{seed_id}/verify",
                    json={"source_url": "https://example.gov/due", "value_json":
                          {"day_of_following_month": day},
                          "note": "Synthetic test deadline, not a real legal fact"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_packet_deadline_rule_follows_packet_type(env):
    # Review finding: operations report packets used the excise-return deadline.
    client, db, _ = env
    excise_rule = _verify_deadline(client, db, "excise_return.due_rule", 14)
    ops_rule = _verify_deadline(client, db, "operations_report.due_rule", 15)
    base = {"jurisdiction_code": "US", "period_start": "2026-11-01", "period_end": "2026-11-30"}
    ops = client.post("/d/filings/packets", json=dict(base, packet_type="ttb_operations_report_prep")).json()
    assert ops["due_rule_id"] == ops_rule and ops["due_on"] == "2026-12-15"
    exc = client.post("/d/filings/packets", json=dict(base, packet_type="ttb_excise_return_prep")).json()
    assert exc["due_rule_id"] == excise_rule and exc["due_on"] == "2026-12-14"
    permit = client.post("/d/filings/packets", json=dict(base, packet_type="permit_amendment_prep")).json()
    assert permit["due_rule_id"] is None and permit["due_on"] is None


def test_market_access_control_lifecycle(env):
    client, db, state = env
    url = "/d/market-access/applications"
    body = {"request_id": str(uuid.uuid4()), "home_state": "NY", "destination_state": "MA",
            "program": "certificate_of_compliance", "category": "wine", "activity": "Supply licensed wholesalers"}
    created = client.post(url, json=body)
    assert created.status_code == 201, created.text
    case = created.json()
    assert case["clearance"] == "not_determined" and case["status"] == "draft"
    listed = client.get(url).json()
    assert listed["summary"]["count"] == 1 and listed["applications"][0]["id"] == case["id"]
    assert client.post(url, json=body).json()["id"] == case["id"]
    assert client.post(url, json=dict(body, category="beer")).status_code == 409
    status = f"{url}/{case['id']}/status"
    assert client.post(status, json={"status":"accepted"}).status_code == 409
    assert client.post(f"/d/filings/packets/{case['id']}/status", json={"status":"ready_for_review"}).status_code == 409
    assert client.post(status, json={"status":"ready_for_review"}).status_code == 422
    options = client.get("/d/market-access/options").json()
    ready = client.post(status, json={"status":"ready_for_review","source_url":"https://example.gov",
                                     "checklist":list(options["checklist"]),"note":"Reviewed actual scope with agency"})
    assert ready.status_code == 200, ready.text
    state["user"] = {"sub": OWNER_B, "company_id": B, "role":"owner"}
    assert client.post(status, json={"status":"signed_off","note":"Confirmed application scope"}).status_code == 404
    assert client.get(url).json()["applications"] == []
    state["user"] = {"sub":OWNER_A,"company_id":A,"role":"compliance"}
    assert client.post(status, json={"status":"signed_off","note":"Confirmed application scope"}).status_code == 403
    state["user"]["role"] = "owner"
    signed = client.post(status, json={"status":"signed_off","note":"Confirmed application scope"})
    assert signed.status_code == 200, signed.text
    assert client.post(status, json={"status":"submitted_externally"}).status_code == 422
    assert client.post(status, json={"status":"submitted_externally","external_reference":"TEST-001"}).status_code == 200
    assert client.post(status, json={"status":"accepted","authorization_number":"TEST"}).status_code == 422
    accepted = client.post(status, json={"status":"accepted","authorization_number":"TEST",
             "certificate_url":"https://example.gov/receipt","issued_on":"2020-01-01","expires_on":"2030-01-01"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["clearance"] == "not_determined"
    # Real database trigger is validated separately during migration staging.


def test_market_access_audit_readiness_fails_closed(env, monkeypatch):
    client, db, _ = env
    monkeypatch.setattr(db, "rpc", lambda name: SimpleNamespace(execute=lambda: SimpleNamespace(data=False)))
    response = client.post("/d/market-access/applications", json={
        "request_id": str(uuid.uuid4()), "home_state":"NY", "destination_state":"MA",
        "program":"nonresident_vendor", "category":"wine","activity":"Supply licensed wholesalers"})
    assert response.status_code == 503
    assert not db.tables.get(dept.T_PACKETS)
