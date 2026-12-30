"""Compliance desk: official rules, QuickBooks tax reports, new product files, law watch."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import compliance_department as dept
from app.api import compliance_desk as desk
from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.connectors.delivery_address import delivered_to
from app.intelligence.compliance.department import confirmed, excise, new_brand, official, seeds, tax_sales, workflows
from app.intelligence.compliance.department.rulebook import Rule
from app.intelligence.pricing.rate_library import SUGGESTED

A, OWNER = "11111111-1111-1111-1111-111111111111", "33333333-3333-3333-3333-333333333333"


class Query:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.op, self.payload, self.window = db, name, [], "select", None, None

    def select(self, *_a, **_k): return self
    def order(self, *_a, **_k): return self
    def limit(self, *_a): return self
    def eq(self, f, v): self.filters.append(lambda r: str(r.get(f)) == str(v)); return self
    def in_(self, f, v): self.filters.append(lambda r: r.get(f) in v); return self
    def is_(self, f, _v): self.filters.append(lambda r: r.get(f) is None); return self
    def range(self, a, b): self.window = (a, b); return self
    def insert(self, row): self.op, self.payload = "insert", row; return self
    def update(self, row): self.op, self.payload = "update", row; return self
    def upsert(self, row, **_k): self.op, self.payload = "insert", row; return self

    def execute(self):
        rows = self.db.tables.setdefault(self.name, [])
        if self.op == "insert":
            row = {"id": str(uuid.uuid4()), "created_at": datetime.now(timezone.utc).isoformat(), **self.payload}
            rows.append(row)
            return SimpleNamespace(data=[dict(row)])
        hit = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in hit:
                r.update(self.payload)
        if self.window:
            hit = hit[self.window[0]:self.window[1] + 1]
        return SimpleNamespace(data=[dict(r) for r in hit])


class Db:
    def __init__(self):
        self.tables = {
            "compliance_jurisdictions": [dict(j) for j in seeds.build_jurisdictions()],
            "compliance_rulebook_rules": [dict(s, id=str(uuid.uuid4()), company_id=None, version=1, value_json={}) for s in seeds.build_seed_rules()],
            "users": [{"id": OWNER, "company_id": A, "role": "owner", "is_active": True}],
        }

    def table(self, name): return Query(self, name)


PRODUCTS = [
    {"id": "1", "name": "Rum 12/750ml 40%", "sku": "RUM", "brand": "Macorix", "active": True, "price": Decimal("120")},
    {"id": "2", "name": "Lager 24x12oz", "sku": "BEER", "brand": "Costa", "active": True, "price": Decimal("20")},
    {"id": "3", "name": "Red wine 12/750ml 13%", "sku": "WINE", "brand": "Fuerza", "active": True, "price": Decimal("60")},
]
CARDS = [
    {"company_id": A, "sku": "RUM", "name": "Rum", "tax_class": "spirits", "abv_pct": "40", "bottle_ml": "750", "bottles_per_case": 12, "qb_item_id": "1", "qb_unit": "case"},
    {"company_id": A, "sku": "BEER", "name": "Lager", "tax_class": "beer", "abv_pct": "5", "bottle_ml": "355", "bottles_per_case": 24, "qb_item_id": "2", "qb_unit": "case"},
    {"company_id": A, "sku": "WINE", "name": "Wine", "tax_class": "still_wine", "abv_pct": "13", "bottle_ml": "750", "bottles_per_case": 12, "qb_item_id": "3", "qb_unit": "case"},
]


def sale(item, qty, state="NY", zip_="12207", sign=1, number="1"):
    return {"kind": "Invoice", "sign": sign, "number": number, "date": "2026-11-10", "state": state, "zip": zip_,
            "lines": [{"item_id": item, "name": "x", "quantity": None if qty is None else Decimal(qty)}]}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(desk, "_today", lambda: date(2026, 12, 29))
    app, db = FastAPI(), Db()
    app.include_router(dept.router, prefix="/d")
    app.include_router(desk.router, prefix="/d")
    adapter = SimpleNamespace(get_product_items=AsyncMock(return_value=[dict(p) for p in PRODUCTS]),
                              get_tax_sales_read_only=AsyncMock(return_value=[]))
    state = {"user": {"sub": OWNER, "company_id": A, "role": "owner"}}
    app.dependency_overrides.update({get_current_user: lambda: state["user"], get_db: lambda: db, get_adapter: lambda: adapter})
    return TestClient(app), db, adapter, state


def confirm(client, *keys):
    r = client.post("/d/official/confirm", json={"keys": list(keys), "checked_official_link": True})
    assert r.status_code == 200, r.text


# ─── The official list ───────────────────────────────────────────────────────

def test_every_official_rule_is_valid_for_the_rulebook_table():
    kinds = {"excise_rate", "filing_deadline", "reporting_frequency", "license_requirement", "brand_registration", "registration_fee",
             "label_requirement", "price_posting", "franchise", "import_requirement", "export_requirement", "trade_practice",
             "product_eligibility", "recall", "other"}
    places = {j["code"] for j in seeds.build_jurisdictions()}
    for rule in official.OFFICIAL:
        assert rule.kind in kinds and rule.jurisdiction in places and rule.source_url.startswith("https://"), rule.key
        assert (rule.value is None) != (rule.text is None), rule.key
        assert len(rule.title) <= 200 and len(rule.text or "") <= 2000


def test_home_states_are_covered_except_the_one_without_an_official_page():
    have = {(r.rule_key, r.jurisdiction, r.category) for r in official.OFFICIAL} | {(r.rule_key, r.jurisdiction, r.category) for r in SUGGESTED}
    gaps = {(s["rule_key"], s["jurisdiction_code"], s["product_category"]) for s in seeds.build_seed_rules()
            if s["jurisdiction_code"] in ("US", "US-NY", "US-NJ", "US-FL")} - have
    # New York's registration rule is split by wine, spirits and beer.
    assert gaps == {("product_eligibility.hemp_thc", "US-FL", "hemp_thc"), ("brand_registration.required", "US-NY", "all")}


def test_list_shows_corrections_and_nothing_starts_confirmed(env):
    client, *_ = env
    body = client.get("/d/official").json()
    assert body["confirmed"] == 0
    rows = {r["key"]: r for r in body["rules"]}
    fee = rows["brand_registration.fee|US-NJ|spirits"]
    assert fee["before"] == "$200" and fee["value"] == "$23" and fee["corrects"] is True
    assert rows["excise_report.frequency|US-NJ|all"]["corrects"] is True


def test_confirming_needs_the_tick_and_an_owner(env):
    client, db, _, state = env
    key = "excise_return.due_rule|US-NY|all"
    assert client.post("/d/official/confirm", json={"keys": [key], "checked_official_link": False}).status_code == 422
    assert client.post("/d/official/confirm", json={"keys": ["nope"], "checked_official_link": True}).status_code == 422
    state["user"] = {"sub": OWNER, "company_id": A, "role": "compliance"}
    assert client.post("/d/official/confirm", json={"keys": [key], "checked_official_link": True}).status_code == 403
    assert not [r for r in db.tables["compliance_rulebook_rules"] if r["company_id"]]


def test_confirming_twice_keeps_one_live_rule_with_its_source(env):
    client, db, *_ = env
    key = "brand_registration.fee|US-NJ|wine"
    confirm(client, key)
    confirm(client, key)
    own = [r for r in db.tables["compliance_rulebook_rules"] if r["company_id"] == A]
    assert [r["status"] for r in own] == ["retired", "verified"] and own[1]["supersedes_id"] == own[0]["id"]
    assert own[1]["value_decimal"] == "23" and own[1]["checked_by"] == OWNER and own[1]["source_url"] == official.NJ_BRANDS


# ─── Periods and deadlines ───────────────────────────────────────────────────

def test_new_jersey_reports_cover_two_months():
    assert workflows.last_period(date(2026, 12, 29), 2) == (date(2026, 9, 1), date(2026, 10, 31))
    assert workflows.last_period(date(2027, 1, 3), 2) == (date(2026, 11, 1), date(2026, 12, 31))
    assert workflows.last_period(date(2027, 1, 3)) == (date(2026, 12, 1), date(2026, 12, 31))


def test_confirmed_deadlines_reach_the_calendar(env):
    client, *_ = env
    assert all(not p["deadline_confirmed"] for p in client.get("/d/excise/periods").json()["periods"])
    confirm(client, "excise_return.due_rule|US-NJ|all", "excise_return.due_rule|US|all")
    nj = next(p for p in client.get("/d/excise/periods").json()["periods"] if p["state"] == "NJ")
    assert (nj["period_start"], nj["period_end"], nj["due_on"]) == ("2026-09-01", "2026-10-31", "2026-11-15")
    needs = [n["title"] for n in client.get("/d/calendar?days=60").json()["needs_confirmation"]]
    assert not any("New Jersey" in t or t.startswith("Federal excise") for t in needs)  # confirmed ones no longer nag


def test_filing_alert_stops_once_filed():
    rule = Rule(id="r", rule_key="excise_return.due_rule", rule_kind="filing_deadline", jurisdiction_code="US-NJ",
                value_json={"day_of_following_month": 15, "period_months": 2})
    today = date(2027, 1, 5)
    alert = confirmed.filing_alerts([rule], today, set())[0]
    assert alert["days_until"] == 10 and alert["priority"] == "critical" and "2027-01-15" in alert["message"]
    assert confirmed.filing_alerts([rule], today, {("US-NJ", "2026-12-31")}) == []


def test_tracker_dates_become_alerts():
    today = date(2026, 12, 29)
    items = [{"id": "1", "title": "NJ license", "item_type": "other_license", "status": "approved", "expires_on": "2027-01-10"},
             {"id": "2", "title": "Old", "item_type": "other_license", "status": "not_applicable", "expires_on": "2026-01-01"},
             {"id": "3", "title": "COLA", "item_type": "cola_application", "status": "in_progress", "due_on": "2027-01-20"}]
    assert [(a["alert_type"], a["days_until"]) for a in confirmed.tracker_alerts(items, today)] == [("tracker_expiry", 12), ("tracker_due", 22)]


# ─── Tax math ────────────────────────────────────────────────────────────────

def _rates(client):
    confirm(client, *[r.key for r in SUGGESTED if r.rule_key.startswith("excise_rate") and r.jurisdiction == "US-NY"])


def test_report_from_quickbooks_adds_city_tax_and_subtracts_returns(env):
    client, db, adapter, _ = env
    db.tables["pricing_product_cards"] = [dict(c) for c in CARDS]
    _rates(client)
    adapter.get_tax_sales_read_only.return_value = [
        sale("1", "11", zip_="11201"), sale("1", "1", zip_="11201", sign=-1), sale("1", "10"), sale("3", "100"),
        sale("1", "50", state="NJ")]
    body = client.post("/d/excise/from-quickbooks", json={"state": "NY"}).json()
    report = body["report"]
    assert report["blockers"] == [] and report["period_start"] == "2026-11-01"
    # 10 cases = 90 liters. Brooklyn: 90 x (1.70 + 0.264). Albany: 90 x 1.70. Wine: 900 liters = 237.7549 gal x 0.30.
    by_area = {(ln["sku"], ln["area"]): ln["tax_due"] for ln in report["lines"]}
    assert by_area == {("RUM", "NYC"): "176.76", ("RUM", ""): "153.00", ("WINE", ""): "71.33"}
    assert report["grand_total_tax_due"] == "401.09"
    assert body["summary"]["sales_to_other_states"] == 1
    adapter.get_tax_sales_read_only.assert_awaited_once_with(date(2026, 11, 1), date(2026, 11, 30))


def test_report_lists_problems_instead_of_guessing(env):
    client, db, adapter, _ = env
    db.tables["pricing_product_cards"] = [dict(CARDS[0], abv_pct=None), dict(CARDS[1])]
    _rates(client)
    adapter.get_tax_sales_read_only.return_value = [sale("1", "5"), sale("2", "5", zip_=None, number="77"), sale("2", "1", state=None, number="78"),
                                                    sale("2", None, number="79")]
    report = client.post("/d/excise/from-quickbooks", json={"state": "NY"}).json()["report"]
    assert report["grand_total_tax_due"] is None
    reasons = {b["reason"]: b["message"] for b in report["blockers"]}
    assert "add alcohol %" in reasons["product_details_missing"]
    assert "77" in reasons["zip_code_missing"] and "78" in reasons["delivery_state_missing"] and "79" in reasons["quantity_missing"]
    r = client.post(f"/d/excise/drafts/{report['id']}/status", json={"status": "ready_for_review"})
    assert r.status_code == 409


def test_unconfirmed_city_tax_blocks_the_line(env):
    client, db, adapter, _ = env
    db.tables["pricing_product_cards"] = [dict(CARDS[1])]
    confirm(client, next(r.key for r in SUGGESTED if r.rule_key == "excise_rate" and r.jurisdiction == "US-NY" and r.category == "beer"))
    adapter.get_tax_sales_read_only.return_value = [sale("2", "5", zip_="10001")]
    report = client.post("/d/excise/from-quickbooks", json={"state": "NY"}).json()["report"]
    assert "New York City" in report["blockers"][0]["message"] and report["grand_total_tax_due"] is None


def test_rebuilding_replaces_the_unfinished_report(env):
    client, db, adapter, _ = env
    db.tables["pricing_product_cards"] = [dict(c) for c in CARDS]
    adapter.get_tax_sales_read_only.return_value = [sale("3", "1", state="FL")]
    for _ in range(2):
        client.post("/d/excise/from-quickbooks", json={"state": "FL"})
    assert [d["status"] for d in db.tables["compliance_excise_drafts"]] == ["void", "draft"]


def test_no_sales_is_said_plainly_and_nothing_is_saved(env):
    client, db, *_ = env
    body = client.post("/d/excise/from-quickbooks", json={"state": "FL"}).json()
    assert body["report"] is None and "zero return" in body["message"] and not db.tables.get("compliance_excise_drafts")


def test_sparkling_wine_never_taxed_at_the_still_wine_rate():
    assert excise.rate_key("sparkling_wine", "US-FL") == "excise_rate.sparkling_wine"
    assert excise.rate_key("sparkling_wine", "US-NY") == "excise_rate"  # New York has one wine rate
    assert excise.rate_key("still_wine", "US-FL") == "excise_rate"


def test_unfinished_period_is_refused(env):
    client, *_ = env
    r = client.post("/d/excise/from-quickbooks", json={"state": "NY", "period_start": "2026-12-01", "period_end": "2026-12-31"})
    assert r.status_code == 422


@pytest.mark.parametrize("raw,expected", [
    ({"ShipAddr": {"CountrySubDivisionCode": "NJ", "PostalCode": "07030"}, "BillAddr": {"CountrySubDivisionCode": "NY"}}, ("NJ", "07030")),
    ({"ShipAddr": {"Line1": "Shop", "Line2": "1 Main St", "Line3": "Brooklyn, NY  11201 US"}}, ("NY", "11201")),
    ({"ShipAddr": {"Line1": "Somewhere"}, "BillAddr": {"CountrySubDivisionCode": "NY"}}, (None, None)),
    ({"BillAddr": {"CountrySubDivisionCode": "FL", "PostalCode": "33101"}}, ("FL", "33101")),
    ({}, (None, None)),
])
def test_delivery_state_is_read_or_left_unknown(raw, expected):
    assert delivered_to(raw) == expected


def test_new_york_city_zip_codes():
    assert [tax_sales.in_new_york_city(z) for z in ("10001", "11201-1234", "10451", "11501", "12207", "", None)] == [True, True, True, False, False, None, None]


# ─── Product facts ───────────────────────────────────────────────────────────

def test_product_guesses_are_shown_but_not_saved_until_checked(env):
    client, db, *_ = env
    rows = {p["item_id"]: p for p in client.get("/d/excise/products").json()["products"]}
    assert rows["1"]["guess"] == {"tax_class": "spirits", "abv_pct": "40", "bottle_ml": "750", "bottles_per_case": "12"}
    assert rows["1"]["abv_pct"] is None and rows["1"]["missing"] and not db.tables.get("pricing_product_cards")
    bad = client.post("/d/excise/products", json={"products": [{"item_id": "1", "tax_class": "spirits"}]})
    assert bad.status_code == 422
    ok = client.post("/d/excise/products", json={"products": [
        {"item_id": "1", "tax_class": "spirits", "abv_pct": "40", "bottle_ml": "750", "bottles_per_case": 12}]})
    assert ok.status_code == 200, ok.text
    assert db.tables["pricing_product_cards"][0]["qb_item_id"] == "1"
    assert client.get("/d/excise/products").json()["ready"] == 1


# ─── New products ────────────────────────────────────────────────────────────

def _types(**kw):
    base = dict(brand="B", tax_class="spirits", abv=Decimal("40"), imported=True, states=["NY", "NJ"], organic=False, hemp=False, flavored=False)
    return [s["item_type"] for s in new_brand.plan(**{**base, **kw})["steps"]]


def test_plans_follow_the_kind_of_product():
    assert _types() == ["ttb_importer_permit", "fda_facility_registration", "cola_application", "state_brand_registration",
                        "state_brand_registration", "fda_prior_notice"]
    wine = new_brand.plan(brand="B", tax_class="still_wine", abv=Decimal("13"), imported=True, states=["NY", "NJ"], organic=True, hemp=False, flavored=False)
    kinds = [s["item_type"] for s in wine["steps"]]
    assert "label_checklist" in kinds and kinds.count("state_brand_registration") == 1  # New York needs no wine registration
    assert kinds.index("organic_label_review") < kinds.index("cola_application")
    assert "organic_import_certificate" in kinds
    low = _types(tax_class="still_wine", abv=Decimal("5.5"))
    assert "fda_food_label" in low and "cola_application" not in low
    coffee = _types(tax_class="non_alcoholic", abv=None)
    assert "fsvp_program" in coffee and "ttb_importer_permit" not in coffee and "state_brand_registration" not in coffee
    assert new_brand.plan(brand="B", tax_class="non_alcoholic", abv=None, imported=False, states=[], organic=False, hemp=True, flavored=False)["warnings"]


def test_every_planned_step_exists_in_the_tracker():
    for kw in ({}, {"organic": True, "flavored": True}, {"tax_class": "non_alcoholic", "abv": None, "hemp": True}, {"tax_class": "still_wine", "abv": Decimal("5")}):
        for kind in _types(**kw):
            assert kind in workflows.JOURNEY_ITEM_TYPES


def test_starting_a_file_opens_steps_and_queues_the_email_for_approval(env, monkeypatch):
    client, db, *_ = env
    queued = AsyncMock(return_value="draft-1")
    monkeypatch.setattr("app.actions.approval_queue.ApprovalQueue.enqueue", queued)
    assert client.get("/d/journey/unfiled").json()["count"] == 3
    r = client.post("/d/journey/new-brand", json={"brand": "Macorix", "tax_class": "spirits", "abv_pct": "40", "states": ["NY"], "qb_item_ids": ["1"],
                                                  "supplier_email": "x@example.com", "language": "es"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["email_waiting_for_approval"] and "Macorix" in body["email"]["subject"] and body["items"][0]["checklist"] is not None
    assert queued.await_args.kwargs["action_type"] == "email_reply"
    assert client.get("/d/journey/unfiled").json()["count"] == 2
    assert client.post("/d/journey/new-brand", json={"brand": "macorix", "tax_class": "spirits"}).status_code == 409
    assert client.post("/d/journey/no-file-needed", json={"brand": "Costa", "qb_item_ids": ["2"]}).status_code == 201
    assert client.get("/d/journey/unfiled").json()["count"] == 1


# ─── Lola and the daily job ──────────────────────────────────────────────────

def test_lola_separates_confirmed_rules_from_unconfirmed(env):
    from app.api.chat import _rulebook_answers
    client, db, *_ = env
    before = _rulebook_answers("how much is the NJ brand registration?", A, db)
    assert before and all(line.startswith("[NOT CONFIRMED") for line in before)
    confirm(client, "brand_registration.fee|US-NJ|wine")
    after = _rulebook_answers("how much is the NJ brand registration?", A, db)
    assert any(line.startswith("[CONFIRMED") and "$23" in line for line in after)
    assert _rulebook_answers("hello there", A, db) == []


def test_daily_job_prepares_one_report_after_the_deadline_is_confirmed(env, monkeypatch):
    from tasks import bill_backs, compliance_desk as job
    client, db, adapter, _ = env
    monkeypatch.setattr(desk, "_today", lambda: date(2027, 1, 4))
    monkeypatch.setattr(bill_backs, "_tell", lambda *a, **k: True)
    company = {"id": A, "qb_connection_status": "connected"}
    db.tables["pricing_product_cards"] = [dict(c) for c in CARDS]
    adapter.get_tax_sales_read_only = AsyncMock(return_value=[sale("3", "10", state="FL")])
    job.check_company(db, company, lambda _c: adapter)
    assert not db.tables.get("compliance_excise_drafts")
    confirm(client, "excise_return.due_rule|US-FL|all")
    for _ in range(2):
        job.check_company(db, company, lambda _c: adapter)
    drafts = db.tables["compliance_excise_drafts"]
    assert len(drafts) == 1 and drafts[0]["source_label"] == "Prepared by Lola from QuickBooks" and drafts[0]["status"] == "draft"
    created = [e for e in db.tables["compliance_department_events"] if e["subject_type"] == "excise_draft"]
    assert created[0]["actor_id"] is None  # no person is credited with it


def test_law_watch_starts_once(env):
    client, db, *_ = env
    for _ in range(2):
        assert client.post("/d/law-watch/start").status_code == 201
    items = db.tables["watch_items"]
    assert len(items) == 3 and all(i["status"] == "active" and i["confirmed_by"] == OWNER for i in items)
    assert all(t["on"] for t in client.get("/d/law-watch").json()["topics"])
