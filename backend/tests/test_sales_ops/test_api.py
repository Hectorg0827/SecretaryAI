"""Sales-ops API: RBAC, rep scoping, tenant isolation, approvals and drafts."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_adapter, get_db
from app.auth.jwt import create_access_token
from app.main import app
from app.utils.company_date import company_today

from .fakes import FakeAdapter, FakeDB

TODAY = company_today(None, None)  # the day the app uses, not the server's UTC day
A, B = "tenant-a", "tenant-b"


def auth(role, company=A, sub=None):
    token = create_access_token({"sub": sub or f"user-{role}", "company_id": company, "role": role})
    return {"Authorization": f"Bearer {token}"}


def inv(iid, days_ago, cust, lines, rep=None):
    return {"qb_id": iid, "date": TODAY - timedelta(days=days_ago), "customer_id": cust,
            "customer_name": cust, "status": "paid", "sales_rep": rep, "line_items": lines,
            "total": str(sum(Decimal(x["amount"]) for x in lines))}


INVOICES = [
    inv("1", 10, "c1", [{"item_id": "i1", "amount": "100.00", "quantity": "10"}]),
    inv("2", 12, "c2", [{"item_id": "i2", "amount": "50.00", "quantity": "5"}]),
    inv("3", 400, "c2", [{"item_id": "i2", "amount": "10.00", "quantity": "1"}]),
]
BASE = {
    "accounts": [
        {"company_id": A, "qb_customer_id": "c1", "assigned_rep_id": "user-sales_rep", "territory": "N", "state": "NY"},
        {"company_id": A, "qb_customer_id": "c2", "assigned_rep_id": "rep-2", "territory": "S", "state": "FL"},
        {"company_id": B, "qb_customer_id": "c1", "assigned_rep_id": "user-sales_rep", "territory": "X", "state": "TX"},
    ],
    "users": [{"company_id": A, "id": "user-sales_rep", "full_name": "Sam"},
              {"company_id": A, "id": "rep-2", "full_name": "Rae"},
              {"company_id": A, "id": "user-manager", "full_name": "Max"},
              {"company_id": A, "id": "user-owner", "full_name": "Olive"}],
}


@pytest.fixture
def env():
    db = FakeDB(BASE)
    adapter = FakeAdapter(invoices=INVOICES, items={"i1": {"name": "Wine", "brand": "Vino"},
                                                     "i2": {"name": "Beer", "brand": "Hops"}},
                          inventory=[{"qb_id": "i1", "sku": "W1", "purchase_cost": 6, "total_qty": 20}])
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_adapter] = lambda: adapter
    yield TestClient(app), db, adapter
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_adapter, None)


def period():
    return {"start": (TODAY - timedelta(days=30)).isoformat(), "end": TODAY.isoformat()}


# ── reports ────────────────────────────────────────────────────────────────────

def test_manager_sees_all_reps_rep_sees_only_own(env):
    client, *_ = env
    r = client.get("/api/sales-ops/reports/scorecards", params=period(), headers=auth("manager"))
    assert r.status_code == 200, r.text
    keys = {c["rep_key"] for c in r.json()["scorecards"]}
    assert keys == {"user:user-sales_rep", "user:rep-2"}
    assert r.json()["status"] == "analysis_only"
    r = client.get("/api/sales-ops/reports/scorecards", params=period(), headers=auth("sales_rep"))
    cards = r.json()["scorecards"]
    assert [c["rep_key"] for c in cards] == ["user:user-sales_rep"]
    assert cards[0]["rep_label"] == "Sam" and cards[0]["revenue"] == "100.00"
    assert "margin" not in r.text and "cost" not in r.text     # a rep never receives margin or cost
    r = client.get("/api/sales-ops/reports/sales", params={**period(), "group_by": "item"}, headers=auth("sales_rep"))
    assert r.json()["rows"] and "margin" not in r.text and "cost" not in r.text
    own = client.get("/api/sales-ops/reports/scorecards", params=period(), headers=auth("manager")).json()["scorecards"]
    assert next(c for c in own if c["rep_label"] == "Sam")["gross_margin"] == "40.00"
    assert r.json()["quality"]["scope"] == "own_accounts"


def test_sales_report_group_by_state_and_rbac(env):
    client, *_ = env
    r = client.get("/api/sales-ops/reports/sales", params={**period(), "group_by": "state"}, headers=auth("owner"))
    assert {row["key"]: row["revenue"] for row in r.json()["rows"]} == {"NY": "100.00", "FL": "50.00"}
    assert client.get("/api/sales-ops/reports/sales", params=period(), headers=auth("viewer")).status_code == 403
    assert client.get("/api/sales-ops/reports/sales", params=period(), headers=auth("back_office")).status_code == 403
    bad = {"start": TODAY.isoformat(), "end": (date.today() + timedelta(days=1)).isoformat()}
    assert client.get("/api/sales-ops/reports/sales", params=bad, headers=auth("owner")).status_code == 422


def test_source_outage_is_503_not_empty(env):
    client, db, adapter = env
    adapter.fail.add("sales")
    assert client.get("/api/sales-ops/reports/sales", params=period(), headers=auth("owner")).status_code == 503
    adapter.fail.clear()
    db.fail.add("accounts")
    assert client.get("/api/sales-ops/reports/sales", params=period(), headers=auth("owner")).status_code == 503


def test_tenant_b_uses_its_own_assignments(env):
    client, *_ = env
    r = client.get("/api/sales-ops/reports/sales", params={**period(), "group_by": "state"},
                   headers=auth("manager", company=B))
    assert {row["label"] for row in r.json()["rows"]} == {"TX", "unknown"}


# ── contests ───────────────────────────────────────────────────────────────────

def _contest(client, **kw):
    body = {"name": "Push", "metric": "revenue",
            "period_start": (TODAY - timedelta(days=30)).isoformat(),
            "period_end": (TODAY - timedelta(days=1)).isoformat(),
            "participant_user_ids": ["user-sales_rep", "rep-2"],
            "payout_rule": {"type": "rank_prizes", "prizes": ["100.00", "50.00"]}}
    body.update(kw)
    return client.post("/api/sales-ops/contests", json=body, headers=auth("manager"))


def test_contest_create_validation_and_rbac(env):
    client, db, _ = env
    assert _contest(client, participant_user_ids=["stranger"]).status_code == 422
    assert _contest(client, metric="vibes").status_code == 422
    r = client.post("/api/sales-ops/contests", json={}, headers=auth("sales_rep"))
    assert r.status_code == 403
    r = _contest(client)
    assert r.status_code == 200 and r.json()["company_id"] == A


def test_leaderboard_anonymised_for_reps(env):
    client, *_ = env
    cid = _contest(client).json()["id"]
    r = client.get(f"/api/sales-ops/contests/{cid}/leaderboard", headers=auth("manager"))
    assert [row["value"] for row in r.json()["rows"]] == ["100.00", "50.00"]
    r = client.get(f"/api/sales-ops/contests/{cid}/leaderboard", headers=auth("sales_rep"))
    rows = r.json()["rows"]
    assert rows[0]["rep_key"] == "user:user-sales_rep" and rows[1]["rep_key"] == ""
    assert rows[1]["rep_label"] == "Rep ranked 2"
    assert client.get(f"/api/sales-ops/contests/{cid}/leaderboard", headers=auth("manager", company=B)).status_code == 404


def test_a_margin_contest_shows_a_rep_the_ranking_but_no_margin(env):
    client, *_ = env
    cid = _contest(client, metric="gross_margin").json()["id"]
    url = f"/api/sales-ops/contests/{cid}/leaderboard"
    assert all(row["value"] is not None for row in client.get(url, headers=auth("manager")).json()["rows"])
    body = client.get(url, headers=auth("sales_rep")).json()
    assert [row["rank"] for row in body["rows"]] == [1, 2] and [row["value"] for row in body["rows"]] == [None, None]


def test_returns_lower_the_contest_and_the_payout(env):
    client, _, adapter = env
    cid = _contest(client, payout_rule={"type": "rate", "rate": "0.10"}).json()["id"]
    adapter.credits = [{"source_credit_memo_id": "9", "customer_id": "c1", "txn_date": (TODAY - timedelta(days=3)).isoformat(),
                        "line_items": [{"item_id": "i1", "quantity": "8", "amount": "80.00"}]},
                       {"source_credit_memo_id": "10", "customer_id": "stranger", "txn_date": TODAY.isoformat(),
                        "line_items": [{"item_id": "i1", "quantity": "1", "amount": "500.00"}]}]
    r = client.get(f"/api/sales-ops/contests/{cid}/leaderboard", headers=auth("manager"))
    assert [row["value"] for row in r.json()["rows"]] == ["50.00", "20.00"]
    r = client.post(f"/api/sales-ops/contests/{cid}/payouts/propose", headers=auth("manager"))
    assert r.json()["total"] == "7.00"
    adapter.fail.add("credits")
    assert client.get(f"/api/sales-ops/contests/{cid}/leaderboard", headers=auth("manager")).status_code == 503


def test_payout_requires_different_approver(env):
    client, db, _ = env
    cid = _contest(client).json()["id"]
    r = client.post(f"/api/sales-ops/contests/{cid}/payouts/propose", headers=auth("manager"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_approval" and r.json()["total"] == "150.00"
    assert client.post(f"/api/sales-ops/contests/{cid}/payouts/propose", headers=auth("manager")).status_code == 409
    pid = r.json()["payouts"][0]["id"]
    url = f"/api/sales-ops/contests/{cid}/payouts/{pid}/decision"
    assert client.post(url, json={"decision": "approve"}, headers=auth("manager")).status_code == 403
    assert client.post(url, json={"decision": "approve"}, headers=auth("sales_rep")).status_code == 403
    ok = client.post(url, json={"decision": "approve"}, headers=auth("owner"))
    assert ok.status_code == 200 and ok.json()["status"] == "approved" and ok.json()["approved_by"] == "user-owner"
    assert client.post(url, json={"decision": "reject"}, headers=auth("owner")).status_code == 409


def test_payout_blocked_until_contest_ends(env):
    client, *_ = env
    cid = _contest(client, period_end=TODAY.isoformat()).json()["id"]
    assert client.post(f"/api/sales-ops/contests/{cid}/payouts/propose", headers=auth("manager")).status_code == 409


# ── order queue ────────────────────────────────────────────────────────────────

ORDER = {"source": "phone", "source_ref": "call-1", "account_ref": "c1", "ship_state": "NY",
         "lines": [{"sku": "W1", "qty": "2", "unit_price": "12.50"}]}


def test_order_intake_rep_scoping_and_idempotency(env):
    client, db, _ = env
    r = client.post("/api/sales-ops/orders", json=ORDER, headers=auth("back_office"))
    assert r.status_code == 200 and r.json()["status"] == "new"
    dup = client.post("/api/sales-ops/orders", json=ORDER, headers=auth("back_office"))
    assert dup.json().get("duplicate") is True
    other = {**ORDER, "source": "rep", "source_ref": "r-1", "account_ref": "c2"}
    assert client.post("/api/sales-ops/orders", json=other, headers=auth("sales_rep")).status_code == 403
    mine = {**ORDER, "source": "rep", "source_ref": "r-2"}
    sent = client.post("/api/sales-ops/orders", json=mine, headers=auth("sales_rep"))
    # A rep's order is a request: it waits until order entry accepts it.
    assert sent.status_code == 200 and sent.json()["status"] == "needs_review"
    assert client.post(f"/api/sales-ops/orders/{sent.json()['id']}/confirm", headers=auth("sales_rep"), json={
        "account_ref": "c1", "ship_state": "NY", "lines": ORDER["lines"]}).status_code == 403
    listed = client.get("/api/sales-ops/orders", headers=auth("sales_rep")).json()["orders"]
    assert [o["source_ref"] for o in listed] == ["r-2"]
    assert len(client.get("/api/sales-ops/orders", headers=auth("manager")).json()["orders"]) == 2
    assert client.get("/api/sales-ops/orders", headers=auth("manager", company=B)).json()["orders"] == []
    assert client.get("/api/sales-ops/orders", headers=auth("viewer")).status_code == 403


def test_shopify_import(env):
    client, db, adapter = env
    adapter.shopify = [{"id": 9, "line_items": [{"sku": "W1", "quantity": 1, "price": "12.50"}],
                        "shipping_address": {"province_code": "NY"}}]
    r = client.post("/api/sales-ops/orders/import/shopify", headers=auth("manager"))
    assert r.status_code == 200 and r.json()["imported"][0]["source"] == "shopify"
    adapter.fail.add("shopify")
    assert client.post("/api/sales-ops/orders/import/shopify", headers=auth("manager")).status_code == 503


def test_check_without_records_holds_order_as_unknown_and_blocks_approval(env):
    client, db, _ = env
    oid = client.post("/api/sales-ops/orders", json=ORDER, headers=auth("back_office")).json()["id"]
    r = client.post(f"/api/sales-ops/orders/{oid}/check", headers=auth("back_office"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "on_hold" and body["check_result"]["verdict"] == "unknown"
    assert body["check_result"]["lines"][0]["checks"]["stock"]["status"] == "ok"
    assert body["check_result"]["customer_license"]["label"] == "unknown — verify"
    assert client.post(f"/api/sales-ops/orders/{oid}/status", json={"status": "approved"},
                       headers=auth("manager")).status_code == 409


def test_full_check_ok_then_approve_and_route(env):
    client, db, _ = env
    db.tables["pricing_price_book"] = [{"company_id": A, "sku": "W1", "status": "approved", "customer_ref": "",
                                        "list_price_per_case": "12.50", "effective_from": "2020-01-01",
                                        "currency": "USD", "market_code": "NY", "channel": "retail",
                                        "package_label": "12x750ml"}]
    client.post("/api/sales-ops/orders/customer-licenses", headers=auth("back_office"), json={
        "account_ref": "c1", "state_code": "ny", "license_number": "RL-1"})
    db.tables.update({
        "companies": [{"id": A, "name": "A"}],
        "compliance_products": [{"company_id": A, "id": "p1", "sku": "W1", "name": "Wine", "product_type": "wine"}],
        "compliance_federal_permits": [{"company_id": A, "id": "f1", "permit_type": "importer", "permit_number": "X"}],
        "compliance_colas": [{"company_id": A, "id": "k1", "product_id": "p1", "cola_number": "C", "product_type": "wine"}],
        "compliance_licenses": [{"company_id": A, "id": "l1", "state_code": "NY", "product_types": ["wine"], "status": "active"}],
        "compliance_distributors": [{"company_id": A, "id": "d1", "state_code": "NY", "distributor_name": "D", "product_types": ["wine"]}],
        "compliance_brand_registrations": [{"company_id": A, "id": "b1", "product_id": "p1", "state_code": "NY",
                                            "state_label_approval_number": "L"}],
    })
    oid = client.post("/api/sales-ops/orders", json=ORDER, headers=auth("back_office")).json()["id"]
    # Complete records are not enough while nobody confirmed the state's rule.
    r = client.post(f"/api/sales-ops/orders/{oid}/check", headers=auth("back_office")).json()
    assert r["check_result"]["verdict"] == "unknown" and r["status"] == "on_hold"
    db.tables["compliance_rulebook_rules"] = [{
        "company_id": A, "id": "r1", "rule_key": "brand_registration.required", "rule_kind": "brand_registration",
        "jurisdiction_code": "US-NY", "product_category": "all", "direction": "any", "title": "NY registration", "value_json": {"required": True},
        "status": "verified", "source_url": "https://sla.ny.gov", "checked_by": "u1", "version": 2,
        "last_checked_at": datetime.now(timezone.utc).isoformat()}]
    assert client.post(f"/api/sales-ops/orders/{oid}/status", json={"status": "new"}, headers=auth("back_office")).status_code == 200
    r = client.post(f"/api/sales-ops/orders/{oid}/check", headers=auth("back_office")).json()
    assert r["check_result"]["verdict"] == "ok", r["check_result"]
    assert r["status"] == "checked"
    # back_office cannot approve shipping; a manager can.
    assert client.post(f"/api/sales-ops/orders/{oid}/status", json={"status": "approved"},
                       headers=auth("back_office")).status_code == 403
    # A previously OK check cannot approve after regulatory evidence changes.
    prior_rules = db.tables["compliance_rulebook_rules"]
    db.tables["compliance_rulebook_rules"] = []
    revoked = client.post(f"/api/sales-ops/orders/{oid}/status", headers=auth("manager"), json={"status":"approved"})
    assert revoked.status_code == 409
    db.tables["compliance_rulebook_rules"] = prior_rules
    assert client.post(f"/api/sales-ops/orders/{oid}/status", json={"status":"new"}, headers=auth("back_office")).status_code == 200
    assert client.post(f"/api/sales-ops/orders/{oid}/check", headers=auth("back_office")).json()["status"] == "checked"
    ok = client.post(f"/api/sales-ops/orders/{oid}/status", headers=auth("manager"), json={
        "status": "approved", "delivery_date": TODAY.isoformat(), "delivery_zone": "Z1",
        "lat": "40.7", "lng": "-74.0"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    plan = client.get("/api/sales-ops/delivery/plan", params={"date": TODAY.isoformat()}, headers=auth("manager"))
    assert plan.status_code == 200 and plan.json()["plans"][0]["stops"][0]["order_id"] == oid
    assert plan.json()["geocoder_enabled"] is False
    saved = client.post(f"/api/sales-ops/delivery/plan/{TODAY.isoformat()}/save", json={"zone": "Z1"},
                        headers=auth("manager"))
    assert saved.status_code == 200 and saved.json()["orders_scheduled"] == 1
    wismo = client.get("/api/sales-ops/service/where-is-my-order", params={"q": "c1"}, headers=auth("back_office"))
    assert "scheduled" in wismo.json()["answer"]


def test_order_check_works_with_compliance_switch_off(env, monkeypatch):
    monkeypatch.setenv("COMPLIANCE_ENABLED", "false")
    client, db, _ = env
    oid = client.post("/api/sales-ops/orders", json=ORDER, headers=auth("back_office")).json()["id"]
    r = client.post(f"/api/sales-ops/orders/{oid}/check", headers=auth("back_office"))
    assert r.status_code == 200
    assert r.json()["check_result"]["lines"][0]["checks"]["brand_registration"]["status"] == "unknown"


def test_invalid_status_transition(env):
    client, db, _ = env
    oid = client.post("/api/sales-ops/orders", json=ORDER, headers=auth("back_office")).json()["id"]
    r = client.post(f"/api/sales-ops/orders/{oid}/status", json={"status": "shipped"}, headers=auth("manager"))
    assert r.status_code == 409


# ── service & account intelligence ─────────────────────────────────────────────

def test_returns_logging_and_analytics(env):
    client, db, _ = env
    for i in range(3):
        r = client.post("/api/sales-ops/service/returns", headers=auth("back_office"), json={
            "return_ref": f"r{i}", "account_ref": f"c{i}", "sku": "W1", "cases": "1",
            "reason": "defective, leaking", "return_date": TODAY.isoformat(), "lot_code": "L1"})
        assert r.status_code == 200 and r.json()["credit_issued"] is False
        assert r.json()["reason_code"] == "defective"
    res = client.get("/api/sales-ops/service/returns/analytics", headers=auth("manager")).json()
    assert any(f["type"] == "possible_quality_problem" for f in res["flags"])
    assert client.get("/api/sales-ops/service/returns/analytics", headers=auth("sales_rep")).status_code == 403


def test_issue_reply_is_draft_and_wait(env):
    client, db, _ = env
    body = {"account_ref": "c1", "to_email": "buyer@bar.com", "issue_type": "quality", "details": "cloudy"}
    r = client.post("/api/sales-ops/service/issues", json=body, headers=auth("sales_rep"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_approval" and r.json()["sent"] is False
    drafts = db.tables["drafts"]
    assert drafts[0]["action_type"] == "email_reply" and drafts[0]["status"] == "pending"
    other = {**body, "account_ref": "c2"}
    assert client.post("/api/sales-ops/service/issues", json=other, headers=auth("sales_rep")).status_code == 403


def test_account_intel_rep_scope_and_follow_up_draft(env):
    client, db, _ = env
    assert client.get("/api/sales-ops/accounts/c2/explain", headers=auth("sales_rep")).status_code == 404
    r = client.get("/api/sales-ops/accounts/c1/explain", headers=auth("sales_rep"))
    assert r.status_code == 200 and r.json()["explanation"]["account_id"] == "c1"
    r = client.get("/api/sales-ops/accounts/dormant", headers=auth("manager"))
    assert r.status_code == 200
    r = client.post("/api/sales-ops/accounts/c1/follow-up-draft", json={"to_email": "a@b.co"},
                    headers=auth("sales_rep"))
    assert r.status_code == 200 and r.json()["status"] == "pending_approval"
    assert client.get("/api/sales-ops/accounts/dormant", headers=auth("viewer")).status_code == 403


def test_sales_desk_reports_are_after_credits_but_a_credit_is_not_an_order(env):
    client, _, adapter = env
    adapter.receipts = [{"id": "7", "txn_date": TODAY.isoformat(), "customer_id": "c1", "total": "20",
                         "line_items": [{"item_id": "i1", "amount": "20", "quantity": "2"}]}]
    adapter.sales_credits = [
        {"id": "8", "txn_date": TODAY.isoformat(), "customer_id": "c1", "total": "35",
         "line_items": [{"item_id": "i1", "amount": "30", "quantity": "3"}]},   # and 5.00 of freight given back
        {"id": "9", "txn_date": TODAY.isoformat(), "customer_id": "c9", "total": "4", "line_items": []}]
    sales = client.get("/api/sales-ops/reports/sales", params={**period(), "group_by": "account"},
                       headers=auth("manager")).json()
    rows = {r["key"]: r for r in sales["rows"]}
    assert sales["total_revenue"] == "131.00"  # 100 + 50 + 20 - 35 - 4
    assert (rows["c1"]["revenue"], rows["c1"]["qty"], rows["c1"]["invoices"]) == ("85.00", "9", 2)
    assert (rows["c9"]["revenue"], rows["c9"]["accounts"], rows["c9"]["invoices"]) == ("-4.00", 0, 0)
    cards = client.get("/api/sales-ops/reports/scorecards", params=period(), headers=auth("sales_rep")).json()
    assert [c["revenue"] for c in cards["scorecards"]] == ["85.00"]
    cards = client.get("/api/sales-ops/reports/scorecards", params=period(), headers=auth("manager")).json()
    assert next(c for c in cards["scorecards"] if c["rep_label"] == "Sam")["gross_margin"] == "31.00"  # 85.00 less 9 kept at 6.00


def test_sales_desk_says_so_when_a_total_cannot_be_read(env):
    client, _, adapter = env
    adapter.sales_credits = [{"id": "8", "txn_date": TODAY.isoformat(), "customer_id": "c1", "total": None}]
    r = client.get("/api/sales-ops/reports/sales", params=period(), headers=auth("manager"))
    assert r.status_code == 503 and "total_revenue" not in r.text


def test_a_credit_goes_to_the_rep_of_this_period_not_of_last_year(env):
    """The scorecard must agree with the Sales report, which only reads the period."""
    client, _, adapter = env

    def sale(number, days_ago, rep, amount):
        return {"qb_id": number, "date": TODAY - timedelta(days=days_ago), "customer_id": "moved",
                "customer_name": "Moved", "status": "open", "sales_rep": rep, "total": amount, "tax": "0",
                "line_items": [{"item_id": "i1", "quantity": "1", "amount": amount}]}

    adapter.invoices = [sale("old", 200, "Ana", "50.00"), sale("new", 5, "Luis", "100.00")]
    adapter.sales_credits = [{"id": "c", "txn_date": (TODAY - timedelta(days=2)).isoformat(), "customer_id": "moved",
                              "total": "40.00", "line_items": [{"item_id": "i1", "quantity": "1", "amount": "40.00"}]}]
    result = client.get("/api/sales-ops/reports/sales", headers=auth("owner"), params={
        "start": (TODAY - timedelta(days=30)).isoformat(), "end": TODAY.isoformat(), "group_by": "rep"})
    assert result.status_code == 200, result.text
    assert [(r["label"], r["revenue"]) for r in result.json()["rows"]] == [("Luis", "60.00")]


# ── every sale behind a total ──────────────────────────────────────────────────

def _detail(client, role, **more):
    return client.get("/api/sales-ops/reports/detail", params={**period(), **more}, headers=auth(role))


def test_the_detail_adds_up_to_the_scorecards_for_everyone_who_may_see_it(env):
    client, _, adapter = env
    adapter.receipts = [{"id": "7", "txn_date": TODAY.isoformat(), "customer_id": "c1", "total": "20", "number": "SR-7",
                         "line_items": [{"item_id": "i1", "amount": "20", "quantity": "2"}]}]
    adapter.sales_credits = [{"id": "8", "txn_date": TODAY.isoformat(), "customer_id": "c1", "total": "35",
                              "line_items": [{"item_id": "i1", "amount": "30", "quantity": "3"}]}]
    for role in ("owner", "manager", "sales_rep"):
        cards = client.get("/api/sales-ops/reports/scorecards", params=period(), headers=auth(role)).json()["scorecards"]
        response = _detail(client, role)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        body, totals = response.json(), {}
        for document, _item, cents, _qty in body["lines"]:
            rep = body["reps"][body["documents"][document]["rep"]]["key"]
            totals[rep] = totals.get(rep, 0) + cents
        assert totals == {c["rep_key"]: int(Decimal(c["revenue"]) * 100) for c in cards}
        assert "margin" not in response.text and "cost" not in response.text
    papers = {d["key"]: d for d in _detail(client, "owner").json()["documents"]}
    assert set(papers) == {"1", "2", "receipt:7", "credit:8"}  # not the one from last year
    assert (papers["receipt:7"]["number"], papers["receipt:7"]["kind"], papers["credit:8"]["kind"]) == ("SR-7", "receipt", "credit")


def test_a_rep_gets_no_trace_of_other_customers(env):
    client, *_ = env
    response = _detail(client, "sales_rep")
    assert [a["key"] for a in response.json()["accounts"]] == ["c1"] and response.json()["scope"] == "own_accounts"
    assert '"c2"' not in response.text and "Rae" not in response.text and "Beer" not in response.text
    for role in ("viewer", "back_office", "warehouse", "finance_controller"):
        assert _detail(client, role).status_code == 403


def test_detail_outage_wrong_dates_and_foreign_amounts(env):
    client, _, adapter = env
    adapter.invoices = [{**inv("5", 1, "c1", [{"item_id": "i1", "amount": "10.00", "quantity": "1"}]), "exchange_rate": "2", "balance": "4"}]
    body = _detail(client, "owner").json()
    assert body["lines"][0][2] == 2000 and body["documents"][0]["balance"] is None  # sales in home currency; never mixed
    assert _detail(client, "owner", end=(TODAY + timedelta(days=9)).isoformat()).status_code == 422
    adapter.fail.add("sales")
    assert _detail(client, "owner").status_code == 503


def test_detail_keeps_sales_with_no_customer_and_stops_before_it_is_too_big(env, monkeypatch):
    from app.api.sales_ops import reports
    client, _, adapter = env
    adapter.receipts = [{"id": "9", "txn_date": TODAY.isoformat(), "customer_id": "", "total": "20",
                         "line_items": [{"item_id": "i1", "amount": "20", "quantity": "2"}]}]
    body = _detail(client, "owner").json()
    at = next(i for i, d in enumerate(body["documents"]) if d["key"] == "receipt:9")
    assert body["accounts"][body["documents"][at]["account"]]["key"] == "(blank)"
    assert sum(cents for doc, _i, cents, _q in body["lines"] if doc == at) == 2000
    assert body["invoices_invalid"] == 0 and _detail(client, "sales_rep").json()["invoices_invalid"] is None
    monkeypatch.setattr(reports, "MAX_DETAIL_LINES", 1)
    assert _detail(client, "owner").status_code == 422


def test_active_recall_holds_order_at_check_and_dispatch(env):
    client, db, _ = env
    oid = client.post("/api/sales-ops/orders", json=ORDER, headers=auth("back_office")).json()["id"]
    db.tables["compliance_recalls"] = [{"id":"recall-a","company_id":A,"sku":"w1","lot_code":"L","status":"open"}]
    held = client.post(f"/api/sales-ops/orders/{oid}/check", headers=auth("manager"))
    assert held.status_code == 200, held.text
    assert held.json()["status"] == "on_hold"
    assert held.json()["check_result"]["lines"][0]["checks"]["recall"]["status"] == "problem"
    # A previously scheduled order is checked again before its dispatch transition.
    db.tables["order_queue"][0]["status"] = "scheduled"
    r = client.post(f"/api/sales-ops/orders/{oid}/status", json={"status":"shipped"}, headers=auth("manager"))
    assert r.status_code == 409
    assert db.tables["order_queue"][0]["status"] == "on_hold"
