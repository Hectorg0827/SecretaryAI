"""Pricing Desk and Rate Changes, end to end through the API."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.main import app
from app.pricing_desk import quickbooks_sync, review, store, workflow
from pricing_desk_fakedb import DeskDB

CO, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
USERS = {role: f"33333333-3333-4333-8333-3333333333{n}" for n, role in enumerate(
    ("owner", "manager", "pricing_billbacks", "compliance", "finance_controller", "sales_rep", "warehouse"), start=10)}
DESK, RATES = "/api/pricing-desk", "/api/rate-changes"
DR_TARIFF = "tariff.additional.do|US|all|-"


class QuickBooks:
    def __init__(self):
        self.items = {"1": {"id": "1", "name": "Ron Viejo 12/750ml 40%", "sku": "RUM", "price": D("150"), "cost": D("60"), "brand": "Viejo", "active": True}}
        self.log = []

    async def get_product_items(self):
        return [dict(i) for i in self.items.values()]

    async def create_product_item(self, values, *, idempotency_key):
        self.log.append(("create", values["sku"], idempotency_key))
        item = {"id": str(len(self.items) + 1), "name": values["name"], "sku": values["sku"], "price": D(values["price"]) if values["price"] else None,
                "cost": None, "brand": None, "active": True}
        self.items[item["id"]] = item
        return dict(item)

    async def update_product_item(self, item_id, values):
        self.log.append(("update", item_id, values))
        self.items[item_id].update({k: D(v) if k == "price" else v for k, v in values.items()})
        return dict(self.items[item_id])


class Desk:
    def __init__(self):
        self.db, self.qb, self.role = DeskDB(CO, USERS), QuickBooks(), "owner"
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_adapter] = lambda: self.qb
        app.dependency_overrides[get_current_user] = lambda: {"sub": USERS[self.role], "company_id": CO, "role": self.role}
        self.web = TestClient(app)

    def __call__(self, role, method, path, status=200, **kwargs):
        self.role = role
        response = self.web.request(method, path, **kwargs)
        assert response.status_code == status, (role, method, path, response.status_code, response.text)
        return response.json()

    def confirm_all_rates(self):
        keys = [r["key"] for r in self("owner", "GET", f"{DESK}/rates")["rates"]]
        self("owner", "POST", f"{DESK}/rates/confirm", json={"keys": keys, "checked_official_links": True})

    def add_rum(self, **extra):
        self("pricing_billbacks", "PUT", f"{DESK}/products", json={
            "sku": "RUM", "name": "Ron Viejo", "tax_class": "spirits", "abv_pct": "40", "bottle_ml": "750", "bottles_per_case": 12,
            "origin_country": "DO", "fob_per_case": "60", "freight_per_case": "4", "shipment_cases": "1000", "sell_price_per_case": "150", **extra})

    def feed(self, kind):
        return [e for e in self.db.rows("feed_events") if e["event_type"] == kind]


@pytest.fixture
def desk(monkeypatch):
    from app.safety.kill_switch import KillSwitch
    monkeypatch.setattr(KillSwitch, "is_paused", lambda self, company_id: False)
    yield Desk()
    for dep in (get_db, get_adapter, get_current_user):
        app.dependency_overrides.pop(dep, None)


def test_only_the_right_roles_get_in_and_compliance_never_sees_costs(desk):
    desk.add_rum()
    for role in ("sales_rep", "warehouse"):
        desk(role, "GET", f"{DESK}/products", 403)
        desk(role, "GET", RATES, 403)
    row = desk("compliance", "GET", f"{DESK}/products")["products"][0]
    assert not {"cost", "fob_per_case", "freight_per_case", "margin_pct"} & set(row)
    desk("compliance", "PUT", f"{DESK}/products", 403, json={"sku": "X", "name": "X"})
    desk("compliance", "POST", f"{DESK}/rates/confirm", 403, json={"keys": [DR_TARIFF], "checked_official_links": True})
    # A role removed in the database stops working at once, whatever the session says.
    next(u for u in desk.db.tables["users"] if u["role"] == "manager")["is_active"] = False
    desk("manager", "GET", f"{DESK}/products", 403)


def test_price_needs_only_fob_once_rates_are_confirmed(desk):
    desk.add_rum()
    before = desk("owner", "GET", f"{DESK}/products")
    assert before["products"][0]["cost"]["complete"] is False
    assert {n["rule_key"] for n in before["rates_needed"]} >= {"duty.spirits", "tariff.additional.do", "fee.mpf", "excise_rate"}
    desk.confirm_all_rates()
    after = desk("owner", "GET", f"{DESK}/products")
    assert after["rates_needed"] == [] and after["products"][0]["cost"]["total_per_case"] == "112.7603"
    assert after["products"][0]["margin_pct"] == "24.8"


def test_import_preview_saves_nothing_and_keeps_approved_prices(desk):
    preview = desk("pricing_billbacks", "POST", f"{DESK}/products/import/text", json={"text": "SKU\tName\tFOB\nA1\tVino Tinto 12/750ml 13%\t40\n"})
    assert preview["summary"]["new"] == 1 and preview["rows"][0]["missing"] == ["country of origin"]
    assert desk.db.rows("pricing_product_cards") == []
    row = preview["rows"][0]
    keep = {k: row[k] for k in ("sku", "name", "tax_class", "abv_pct", "bottle_ml", "bottles_per_case", "fob_per_case")}
    assert desk("pricing_billbacks", "POST", f"{DESK}/products/import/save", json={"rows": [keep]})["saved"] == 1
    assert desk("pricing_billbacks", "POST", f"{DESK}/products/bulk-edit", json={"skus": ["A1", "NOPE"], "set": {"origin_country": "ES"}}) == {"changed": 1}
    desk.db.tables["pricing_price_book"] = [{"id": "b", "company_id": CO, "sku": "A1", "package_label": "12x750ml", "market_code": "NY", "channel": "retail",
        "customer_ref": "", "currency": "USD", "list_price_per_case": "90", "effective_from": "2026-01-01", "effective_to": None, "revision": 1, "status": "approved"}]
    saved = desk("pricing_billbacks", "POST", f"{DESK}/products/import/save", json={"rows": [{"sku": "A1", "sell_price_per_case": "10"}]})
    assert saved["kept_approved_price"] == ["A1"] and desk.db.rows("pricing_product_cards")[0]["sell_price_per_case"] is None
    desk("pricing_billbacks", "PUT", f"{DESK}/products", 409, json={"sku": "A1", "sell_price_per_case": "10"})
    desk("pricing_billbacks", "POST", f"{DESK}/products/import/text", 422, json={"text": "foo\tbar\n1\t2"})


def test_tariff_increase_from_alert_to_verified_posting(desk):
    desk.add_rum()
    desk.confirm_all_rates()
    report = {"rate_key": DR_TARIFF, "new_value": "17.5", "effective_on": (workflow.today() + timedelta(days=40)).isoformat(), "source_url": "https://ustr.gov/notice"}
    desk("compliance", "POST", RATES, 422, json={**report, "source_url": "https://news.example.com/story"})
    change = desk("compliance", "POST", RATES, 201, json=report)
    assert change["proposed"] == 1
    desk("compliance", "POST", RATES, 409, json=report)  # already waiting
    assert "Compliance, Pricing, Finance, Leadership" in desk.feed("rate_change_found")[0]["body"]

    price = desk("pricing_billbacks", "GET", f"{DESK}/proposals")["proposals"][0]
    # 5% of $60 FOB = $3 more cost; same 24.8% margin.
    assert D(price["new_cost"]) - D(price["current_cost"]) == D("3.00") and price["options"]["recommended"] == "keep_margin"
    assert price["proposed_price"] == "153.99" and price["rate_confirmed"] is False
    path = f"{DESK}/proposals/{price['id']}"
    desk("pricing_billbacks", "POST", f"{path}/approve", 409, json={})
    desk("compliance", "POST", f"{RATES}/{change['id']}/confirm", 403, json={"checked_official_link": True})
    desk("owner", "POST", f"{RATES}/{change['id']}/confirm", json={"checked_official_link": True})

    price = next(p for p in desk("pricing_billbacks", "GET", f"{DESK}/proposals")["proposals"] if p["status"] == "proposed")
    path = f"{DESK}/proposals/{price['id']}"
    assert "second person" in desk("owner", "POST", f"{path}/approve", 409, json={})["detail"]
    approved = desk("pricing_billbacks", "POST", f"{path}/approve", json={})
    start, due = date.fromisoformat(approved["effective_from"]), date.fromisoformat(approved["posting_due_on"])
    assert start.day == 1 and due.day == 5 and (start - due).days < 31
    assert desk.feed("price_to_post")[0]["body"].startswith("For Compliance")

    assert desk("compliance", "POST", f"{path}/posted", json={"posted_price": "150.00", "reference": "SLA 1"}) == {"matches": False}
    assert len(desk.feed("posted_price_mismatch")) == 1
    assert desk("compliance", "POST", f"{path}/posted", json={"posted_price": "153.99", "reference": "SLA 2"}) == {"matches": True}
    desk("compliance", "POST", f"{RATES}/{change['id']}/steps/done", 403, json={"department": "finance", "step_key": "review_cash"})
    desk("compliance", "POST", f"{RATES}/{change['id']}/steps/done", json={"department": "compliance", "step_key": "check_source"})
    desk("owner", "POST", f"{RATES}/{change['id']}/steps/done", 409, json={"department": "pricing", "step_key": "approve_prices"})
    assert desk("owner", "GET", RATES)["changes"][0]["status"] == "confirmed"
    desk("finance_controller", "POST", f"{RATES}/{change['id']}/steps/done", json={"department": "finance", "step_key": "review_cash"})
    assert desk("owner", "GET", RATES)["changes"][0]["status"] == "completed"

    # Until its start date the old tariff still prices today's cost.
    cost = desk("owner", "GET", f"{DESK}/products")["products"][0]["cost"]
    assert next(line["how"] for line in cost["lines"] if line["component"] == "tariff") == "12.5% of FOB"
    assert workflow.retire_replaced_rates(desk.db, CO) == 0
    assert workflow.retire_replaced_rates(desk.db, CO, on=workflow.today() + timedelta(days=41)) == 1


@pytest.mark.parametrize("day,reminded,escalated", [
    (date(2026, 12, 20), 2, 1),  # source check and rate confirmation
    (date(2026, 12, 28), 3, 2),  # the price deadline is close, so approving prices is late too
])
def test_late_steps_are_chased_once_a_day_and_raised_once(desk, monkeypatch, day, reminded, escalated):
    monkeypatch.setattr(workflow, "today", lambda: day)
    desk.add_rum()
    desk.confirm_all_rates()
    desk("compliance", "POST", RATES, 201, json={"rate_key": DR_TARIFF, "new_value": "17.5", "effective_on": workflow.today().isoformat(), "source_url": "https://ustr.gov/n"})
    later = workflow.today() + timedelta(days=4)
    first = workflow.chase(desk.db, CO, on=later)
    assert (first["reminded"], first["escalated"]) == (reminded, escalated)
    assert workflow.chase(desk.db, CO, on=later)["reminded"] == 0
    assert workflow.chase(desk.db, CO, on=later + timedelta(days=1))["escalated"] == 0


def test_dismissed_change_closes_everything(desk):
    desk.add_rum()
    desk.confirm_all_rates()
    change = desk("compliance", "POST", RATES, 201, json={"rate_key": DR_TARIFF, "new_value": "20", "effective_on": workflow.today().isoformat(), "source_url": "https://ustr.gov/n"})
    desk("owner", "POST", f"{RATES}/{change['id']}/dismiss", json={"reason": "The notice was withdrawn"})
    assert {p["status"] for p in desk.db.rows("price_change_proposals")} == {"rejected"}
    assert {s["status"] for s in desk.db.rows("regulatory_department_steps")} == {"not_needed"}
    desk("owner", "POST", f"{RATES}/{change['id']}/confirm", 409, json={"checked_official_link": True})


def _approved_rum(desk):
    desk.add_rum()
    desk.confirm_all_rates()
    made = desk("pricing_billbacks", "POST", f"{DESK}/proposals", 201, json={"sku": "RUM", "market_code": "NY", "price": "170.00", "wanted_from": workflow.today().isoformat()})
    desk("owner", "POST", f"{DESK}/proposals/{made['id']}/approve", json={})
    return made["effective_from"]


def test_published_prices_are_compared_and_flagged_once(desk):
    month = _approved_rum(desk)
    body = {"source": "sevenfifty", "price_month": month, "text": "SKU\tProduct\tBottle price\nRUM\tRon Viejo\t$14.17\n"}
    assert desk("compliance", "POST", f"{DESK}/published/text", json=body)["results"][0]["result"] == "match"  # 170.00 / 12
    wrong = {**body, "source": "sla_ny", "text": "Item\tDescription\tCase price\nRUM\tRon Viejo\t165.00\n"}
    out = desk("compliance", "POST", f"{DESK}/published/text", json=wrong)
    assert out["results"][0]["difference"] == "-5.00" and out["summary"]["different"] == 1
    desk("compliance", "POST", f"{DESK}/published/text", json=wrong)
    assert len(desk.feed("published_price_mismatch")) == 1
    missing = desk("compliance", "POST", f"{DESK}/published/text", json={**body, "source": "provi", "text": "SKU\tProduct\tCase price\nZZZ\tOther Thing\t9\n"})
    assert missing["summary"] == {"match": 0, "different": 0, "missing": 1, "unclear": 0, "approved_products": 1, "published_rows": 1, "only_published": 1, "market": "NY"}
    desk("compliance", "POST", f"{DESK}/published/text", 409, json={**body, "market": "TX"})


def test_sync_sends_nothing_until_both_switches_are_on(desk, monkeypatch):
    from app.config import get_settings
    desk.qb.items.clear()
    desk.add_rum()
    first = desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")
    assert (first["sent"], first["waiting"], desk.qb.log) == (0, 1, [])
    monkeypatch.setattr(get_settings(), "quickbooks_product_sync_enabled", True)
    assert desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")["sent"] == 0  # company switch still off
    desk("owner", "PUT", f"{DESK}/settings", json={"quickbooks_sync": True})
    assert desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")["sent"] == 1
    assert desk.qb.items["1"]["sku"] == "RUM" and desk.qb.items["1"]["price"] == D("150.00")
    again = desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")
    assert again["sent"] == 0 and again["unchanged"] == 1 and len(desk.qb.log) == 1


def test_sync_copies_the_side_that_changed_and_asks_when_both_did(desk, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "quickbooks_product_sync_enabled", True)
    desk("owner", "PUT", f"{DESK}/settings", json={"quickbooks_sync": True})
    added = desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")
    assert added["from_quickbooks"] == 1 and desk.db.rows("pricing_product_cards")[0]["sku"] == "RUM"
    assert desk.db.rows("pricing_product_cards")[0]["fob_per_case"] is None  # a QuickBooks cost is not assumed to be FOB
    desk.qb.items["1"]["price"] = D("155")
    desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")
    assert desk.db.rows("pricing_product_cards")[0]["sell_price_per_case"] == "155.00"
    desk("pricing_billbacks", "PUT", f"{DESK}/products", json={"sku": "RUM", "name": "Ron Viejo Anejo", "sell_price_per_case": "160"})
    desk.qb.items["1"]["price"] = D("158")
    clash = desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")
    assert clash["conflicts"] == 1 and clash["conflict_rows"][0]["fields"] == ["price"] and desk.qb.items["1"]["price"] == D("158")
    desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/settle", json={"sku": "RUM", "item_id": "1", "keep": "lion_bi"})
    desk("pricing_billbacks", "POST", f"{DESK}/quickbooks/sync")
    assert desk.qb.items["1"]["price"] == D("160.00") and desk.qb.items["1"]["name"] == "Ron Viejo Anejo"


def test_a_price_typed_over_an_approved_one_is_flagged_not_pulled():
    card = {"sku": "RUM", "name": "Ron", "qb_item_id": "1", "qb_unit": "case", "sell_price_per_case": "150", "qb_last_synced": {"name": "Ron", "sku": "RUM", "price": "170.00"}}
    item = {"id": "1", "name": "Ron", "sku": "RUM", "price": D("140"), "active": True}
    plan = quickbooks_sync.make_plan([card], [item], {"RUM": "170.00"})
    assert plan.conflicts[0]["why"].startswith("QuickBooks has a different price") and not plan.pull and not plan.push
    # A newly approved price does go out.
    plan = quickbooks_sync.make_plan([card], [{**item, "price": D("170")}], {"RUM": "175.00"})
    assert plan.push[0]["values"] == {"price": "175.00"}


def test_bottle_prices_and_lookalike_products():
    card = {"sku": "RUM", "name": "Ron", "qb_item_id": "1", "qb_unit": "bottle", "bottles_per_case": 12, "sell_price_per_case": "150", "qb_last_synced": {"name": "Ron", "sku": "RUM", "price": "10.00"}}
    plan = quickbooks_sync.make_plan([card], [{"id": "1", "name": "Ron", "sku": "RUM", "price": D("10"), "active": True}], {})
    assert plan.push[0]["values"] == {"price": "12.50"}
    twins = [{"id": str(n), "name": "Ron", "sku": "RUM", "price": D("10"), "active": True} for n in (1, 2)]
    plan = quickbooks_sync.make_plan([{"sku": "RUM", "name": "Ron", "qb_unit": "case"}], twins, {})
    assert plan.conflicts[0]["why"] == "Two QuickBooks products look the same" and not plan.create


def test_reads_fail_loudly_and_do_not_leak(desk):
    desk.db.down.add("pricing_product_cards")
    body = desk("owner", "GET", f"{DESK}/products", 503)
    assert "synthetic" not in str(body)


# ─── Monthly review ──────────────────────────────────────────────────────────

def page(body, kind="text/html"):
    return kind, ("<html><script>9.99</script>" + "Official rate table. " * 20 + body + "</html>").encode()


def test_monthly_review_finds_a_changed_duty_and_never_hides_an_unread_page(desk):
    desk("pricing_billbacks", "PUT", f"{DESK}/products", json={"sku": "W", "name": "Rioja", "tax_class": "still_wine", "abv_pct": "13", "bottle_ml": "750", "bottles_per_case": 12, "origin_country": "ES", "fob_per_case": "200", "sell_price_per_case": "400"})
    desk.confirm_all_rates()

    def fetch(url):
        if "2204.21.50" in url:
            return "application/json", '[{"htsno":"2204.21.50","general":"150¢/liter"}]'.encode()
        if "federalregister.gov/api" in url:
            return "application/json", b'{"results":[{"title":"New <b>duty</b>","html_url":"https://www.federalregister.gov/d/1","publication_date":"2026-12-20"},{"title":"x","html_url":"https://evil.example/x"}]}'
        if url.startswith("https://www.nj.gov/"):
            return page("Beer $0.12 Wine $0.95 Liquor $5.50")
        raise review.PageUnreadable("it is a PDF")

    out = review.run_review(desk.db, CO, fetch=fetch)
    by_title = {r["title"]: r for r in out["results"]}
    assert out["summary"]["changed"] == 1 and len(out["summary"]["notices"]) == 1
    assert by_title["New Jersey excise tax: beer"]["result"] == "same"
    assert by_title["New Jersey excise tax: wine"]["why"] == "the confirmed rate is no longer printed on the page"
    assert by_title["Federal excise tax: beer"]["result"] == "check_by_hand"
    change = desk("owner", "GET", RATES)["changes"][0]
    assert (change["found_by"], change["status"], D(change["new_value"])) == ("monthly_review", "needs_confirmation", D("1.5"))
    again = review.run_review(desk.db, CO, fetch=fetch)
    assert again["summary"]["rate_changes"] == [] and len(desk.db.rows("regulatory_reviews")) == 1


@pytest.mark.parametrize("text,value,expected", [
    ("tax is $1.07 per gallon", "1.07", True), ("48 cents per gallon", "0.48", True), ("$.30 a gallon", "0.30", True), ("6.3¢/liter", "0.063", True),
    ("$11.07", "1.07", False), ("$1.075", "1.07", False), ("0.34641%", "0.3464", False), ("13.50", "13.5", True)])
def test_recognizing_a_rate_on_a_page(text, value, expected):
    assert review.value_is_printed(text, D(value)) is expected


@pytest.mark.parametrize("url,ok", [("https://www.ttb.gov/x", True), ("http://www.ttb.gov/x", False), ("https://ttb.gov.evil.com/x", False),
                                    ("https://user:pw@ttb.gov/", False), ("https://www.ttb.gov:8443/", False), ("https://sevenfifty.com", False)])
def test_only_official_pages_are_opened(url, ok):
    assert review.official(url) is ok


def test_tariff_schedule_wording_it_does_not_know_is_left_to_a_person():
    row = '[{"htsno":"2204.21.50","general":"%s"}]'
    assert review.tariff_schedule_value((row % "Free").encode(), "2204.21.50") == 0
    assert review.tariff_schedule_value((row % "6.3¢/liter").encode(), "2204.21.50") == D("0.063")
    for odd in ("6.3¢/liter + 5%", "See 9903.05.34"):
        with pytest.raises(review.PageUnreadable):
            review.tariff_schedule_value((row % odd).encode(), "2204.21.50")


# ─── Posting calendar ────────────────────────────────────────────────────────

@pytest.mark.parametrize("today,wanted,kind,start,due", [
    ("2026-12-24", "2027-01-15", "retail", "2027-02-01", "2027-01-05"),
    ("2027-01-05", "2027-02-01", "retail", "2027-02-01", "2027-01-05"),
    ("2027-01-06", "2027-02-01", "retail", "2027-03-01", "2027-02-05"),
    ("2026-12-24", "2027-02-01", "wholesale", "2027-02-01", "2026-12-25"),
    ("2026-12-26", "2027-02-01", "wholesale", "2027-03-01", "2027-01-25"),
])
def test_new_york_posting_calendar(today, wanted, kind, start, due):
    from app.pricing_desk.posting import plan
    got = plan("NY", wanted=date.fromisoformat(wanted), today=date.fromisoformat(today), posting_states=["NY"], ny_type=kind)
    assert got == (date.fromisoformat(start), date.fromisoformat(due))


def test_scheduled_jobs_are_registered():
    import celery_app
    jobs = {entry["task"] for entry in celery_app.app.conf.beat_schedule.values()}
    assert {"tasks.pricing_desk.monthly_review_all", "tasks.pricing_desk.follow_up_all"} <= jobs


def test_daily_follow_up_checks_quickbooks_prices(desk, monkeypatch):
    from tasks.pricing_desk import follow_up_company
    _approved_rum(desk)
    for row in desk.db.rows("pricing_price_book"):
        row["effective_from"] = workflow.today().isoformat()
    out = follow_up_company(desk.db, {"id": CO, "qb_connection_status": "connected"}, lambda company: desk.qb)
    assert out["prices"]["different"] == 1  # approved 170, QuickBooks still 150
    assert len(desk.feed("published_price_mismatch")) == 1
    assert follow_up_company(desk.db, {"id": CO, "qb_connection_status": "disconnected"}, None)["reminded"] == 0


def _day(days):
    return workflow.today() + timedelta(days=days)


def _change(desk, value, days, key=DR_TARIFF, confirm=True):
    made = desk("compliance", "POST", RATES, 201, json={"rate_key": key, "new_value": value, "effective_on": _day(days).isoformat(), "source_url": "https://ustr.gov/n"})
    if confirm:
        desk("owner", "POST", f"{RATES}/{made['id']}/confirm", json={"checked_official_link": True})
    return made["id"]


def _open(desk, change_id):
    return [p for p in desk.db.rows("price_change_proposals") if p["rate_change_id"] == change_id and p["status"] == "proposed"]


def test_a_second_change_never_loses_the_first_ones_price(desk):
    desk.add_rum()
    desk.confirm_all_rates()
    first = _change(desk, "17.5", 40)
    second = _change(desk, "0.2", 40, key=next(r["key"] for r in desk("owner", "GET", f"{DESK}/rates")["rates"] if r["rule_key"] == "fee.hmf"), confirm=False)
    assert len(_open(desk, first)) == 1 and len(_open(desk, second)) == 1
    desk("owner", "POST", f"{RATES}/{second}/dismiss", json={"reason": "It was withdrawn"})
    assert len(_open(desk, first)) == 1 and not _open(desk, second)


def test_the_newest_confirmed_price_absorbs_one_that_starts_the_same_day(desk):
    desk.add_rum()
    desk.confirm_all_rates()
    first = _change(desk, "17.5", 40)
    second = _change(desk, "0.2", 40, key=next(r["key"] for r in desk("owner", "GET", f"{DESK}/rates")["rates"] if r["rule_key"] == "fee.hmf"))
    assert not _open(desk, first) and len(_open(desk, second)) == 1
    # It covers both rates: $3.00 of tariff and 0.075% of $60 in harbor fee.
    row = _open(desk, second)[0]
    assert D(row["new_cost"]) - D(row["current_cost"]) == D("3.045")
    step = next(s for s in desk.db.rows("regulatory_department_steps") if s["rate_change_id"] == first and s["step_key"] == "approve_prices")
    assert step["status"] == "done"


def test_a_price_already_approved_for_later_is_not_brought_forward(desk):
    _approved_rum(desk)
    later = desk("pricing_billbacks", "POST", f"{DESK}/proposals", 201, json={"sku": "RUM", "market_code": "NY", "price": "190.00", "wanted_from": _day(200).isoformat()})
    desk("owner", "POST", f"{DESK}/proposals/{later['id']}/approve", json={})
    change = _change(desk, "17.5", 60)
    prices = sorted(_open(desk, change), key=lambda p: p["effective_from"])
    assert [str(D(p["current_price"])) for p in prices] == ["170.00", "190.00"]
    assert prices[0]["effective_from"] < later["effective_from"] == prices[1]["effective_from"]
    desk("pricing_billbacks", "POST", f"{DESK}/proposals/{prices[0]['id']}/approve", json={})
    kept = next(b for b in desk.db.rows("pricing_price_book") if D(b["list_price_per_case"]) == 190)
    new = next(b for b in desk.db.rows("pricing_price_book") if b["effective_from"] == prices[0]["effective_from"] and b["status"] == "approved")
    assert kept["status"] == "approved" and new["effective_to"] < kept["effective_from"]


@pytest.mark.parametrize("order", [((40, "17.5"), (100, "20")), ((100, "20"), (40, "17.5"))])
def test_two_future_rates_each_apply_on_their_own_dates(desk, order):
    desk.add_rum()
    desk.confirm_all_rates()
    for days, value in order:
        _change(desk, value, days)
    rows = [r for r in desk.db.rows("compliance_rulebook_rules") if r["rule_key"] == "tariff.additional.do"]
    assert len({r["version"] for r in rows}) == 3
    rules = store.read_rules(desk.db, CO)
    find = store.resolver(rules, CO)
    card = store.read_cards(desk.db, CO)[0]
    from app.intelligence.pricing.fob import calculate_landed
    for days, how in ((0, "12.5% of FOB"), (50, "17.5% of FOB"), (120, "20% of FOB")):
        cost = calculate_landed(card, find, state="NY", on_date=_day(days), defaults=store.read_settings(desk.db, CO))
        assert cost["complete"] and next(l["how"] for l in cost["lines"] if l["component"] == "tariff") == how
    assert workflow.retire_replaced_rates(desk.db, CO, on=_day(50)) == 1
    assert workflow.retire_replaced_rates(desk.db, CO, on=_day(120)) >= 1
