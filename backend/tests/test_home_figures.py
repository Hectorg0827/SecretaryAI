"""Home figures: same numbers as the reports, one permission per figure, no invented zeros."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from fastapi import HTTPException
from app.utils.company_date import company_today
from app.api import home_figures as api
from app.api.deps import get_adapter, get_db
from app.auth.jwt import create_access_token
from app.auth.rbac import ROLE_PERMISSIONS
from app.intelligence.home_figures import customer_figures, goal_pace, month_figures, month_goal
from app.intelligence.net_sales import detailed_sales
from app.intelligence.sales_ops.facts import SalesLine
from app.intelligence.sales_report import build_sales_facts, prior_period
from app.main import app
import test_finance_planning_api as finance
from test_sales_ops import fakes

D = Decimal
TODAY = company_today(None, None)  # the day the app uses, not the server's UTC day
START, PRIOR = TODAY.replace(day=1), prior_period(TODAY.replace(day=1), TODAY)


def doc(iid, day, customer, total, *, tax="0", lines=None):
    return {"qb_id": iid, "date": day, "customer_id": customer, "customer_name": customer.upper(),
            "status": "open", "total": total, "tax": tax,
            "line_items": lines or [{"item_id": "p1", "quantity": "1", "amount": str(D(total) - D(tax))}]}


# ── arithmetic ────────────────────────────────────────────────────────────────

def test_month_equals_the_sales_report_and_names_the_biggest_changes():
    end, start = date(2026, 12, 27), date(2026, 12, 1)
    prior = prior_period(start, end)
    invoices = [doc("1", date(2026, 12, 3), "a", "110.00", tax="10.00"), doc("2", date(2026, 12, 9), "b", "50.00")]
    receipts, credits = [doc("3", date(2026, 12, 10), "a", "25.50")], [doc("4", date(2026, 12, 20), "b", "20.00")]
    earlier = [doc("5", date(2025, 12, 5), "a", "60.00"), doc("6", date(2025, 12, 30), "a", "999.00")]
    out = month_figures(detailed_sales(invoices, receipts, credits), detailed_sales(earlier),
                        start=start, end=end, prior=prior)
    assert (out["sales"], out["last_year"], out["change_pct"]) == ("155.50", "60.00", "159.2")
    assert out["movers"] == [{"id": "a", "name": "A", "change": "65.50"}, {"id": "b", "name": "B", "change": "30.00"}]
    report = build_sales_facts(
        current_invoices=invoices, current_receipts=receipts, current_credits=credits,
        prior_invoices=earlier[:1], prior_receipts=[], prior_credits=[], items={}, brand_overrides={},
        current=(start, end), prior=prior)
    assert sum(f[5] for f in report["facts"] if f[0] == 0) == 15550  # cents


def test_no_percentage_when_last_year_had_no_sales():
    out = month_figures(detailed_sales([doc("1", START, "a", "5.00")]), [], start=START, end=TODAY, prior=PRIOR)
    assert out["change_pct"] is None and out["last_year"] == "0.00"


GOAL = {"id": "g", "status": "active", "metric": "net_sales", "target_value": "550000", "brands": [], "states": [],
        "period_start": "2026-12-01", "deadline": "2026-12-31", "title": "December", "currency": "USD"}


def test_pace_uses_full_days_only_and_never_promises_less_than_already_sold():
    goal = month_goal([GOAL], date(2026, 12, 28))
    sales = detailed_sales([doc("1", date(2026, 12, 10), "a", "469800.00"), doc("2", date(2026, 12, 28), "a", "200.00")])
    out = goal_pace(goal, sales, today=date(2026, 12, 28))
    assert out["sold"] == "470000.00" and out["left"] == "80000.00" and out["days_left"] == 4
    assert out["needed_a_day"] == "20000.00" and out["average_a_day"] == "17400.00"
    assert out["at_this_pace"] == "539400.00"
    early = goal_pace(goal, sales, today=date(2026, 12, 7))
    assert early["at_this_pace"] is None and early["average_a_day"] is None  # under a week of sales
    done = goal_pace({**goal, "target": "100"}, sales, today=date(2026, 12, 31))
    assert done["left"] == "0.00" and D(done["at_this_pace"]) >= D(done["sold"])


@pytest.mark.parametrize("change", [
    {"status": "proposed"}, {"status": "archived"}, {"metric": "cases"}, {"brands": ["Vino"]}, {"states": ["NJ"]},
    {"deadline": "2026-12-01"}, {"deadline": None}, {"period_start": "2027-01-01", "deadline": "2027-02-01"},
])
def test_only_a_confirmed_running_whole_company_goal_is_used(change):
    assert month_goal([{**GOAL, **change}], date(2026, 12, 28)) is None


def test_the_goal_that_ends_soonest_wins():
    year = {**GOAL, "id": "y", "period_start": "2026-01-01"}
    assert month_goal([{**year, "deadline": "2027-01-31"}, GOAL], date(2026, 12, 28))["id"] == "g"


def line(account, day, revenue="10.00", *, order=True, item="p1"):
    return SalesLine(invoice_id=f"{account}{day}{item}", day=day, account_id=account, account_name=account.upper(),
                     rep_key="user:me", rep_label="", territory="", state="", item_id=item, item_name="", brand="",
                     category="", qty=D(1), revenue=D(revenue), cost=None, is_order=order)


def test_late_is_measured_against_each_customers_own_habit():
    end, start = date(2026, 12, 27), date(2026, 12, 1)
    ago = lambda *days: [end - timedelta(days=d) for d in days]
    lines = [line("late", d, "900.00") for d in ago(23, 37, 51, 65)]
    lines += [line("small", d) for d in ago(40, 50, 60, 70)]
    lines += [line("fine", d) for d in ago(15, 29, 43, 57)]
    lines += [line("new", d) for d in ago(50, 60)]                      # too few orders to call a habit
    lines += [line("fine", end, "-3.00", order=False)]                  # a credit is not an order
    lines += [line("freight", d, item="(other)") for d in ago(60, 70, 80, 90)]
    lines += [line("someone-elses", d) for d in ago(30, 40, 50, 60)]
    out = customer_figures(lines, {"late", "small", "fine", "new", "freight", "silent"},
                           start=start, end=end, prior=prior_period(start, end))
    assert [(r["id"], r["days_since"], r["usual_days"]) for r in out["late"]] == [("late", 23, 14), ("small", 40, 10)]
    assert out["late_count"] == 2 and out["customers"] == 6
    assert out["customers_ordered"] == 2  # "late" on Dec 4 and "fine" on Dec 12
    assert out["sales"] == "907.00"


# ── HTTP: permissions, scoping, outages ───────────────────────────────────────

def auth(role, company="tenant-a", sub=None):
    return {"Authorization": "Bearer " + create_access_token(
        {"sub": sub or f"user-{role}", "company_id": company, "role": role})}


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    def down():
        raise ConnectionError("no cache")
    monkeypatch.setattr(api, "_redis", down)


@pytest.fixture
def use():
    def install(adapter, db):
        app.dependency_overrides[get_adapter] = lambda: adapter
        app.dependency_overrides[get_db] = lambda: db
        return TestClient(app)
    yield install
    app.dependency_overrides.pop(get_adapter, None)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def client(use):
    db = finance.FakeDB(roles=list(ROLE_PERMISSIONS))
    db.tables["finance_planning_settings"] = [{"company_id": "tenant-a", "currency": "USD"}]
    return use(finance.FakeAdapter(), db)


ALLOWED = {
    "sales": {"owner", "manager"},
    "my-customers": {"sales_rep"},
    "receivables": {"owner", "manager", "finance_controller", "ar_specialist"},
    "payables": {"owner", "manager", "finance_controller", "ap_specialist"},
    "cash": {"owner", "manager", "finance_controller"},
    "margin": {"owner", "manager"},
    "ahead?start=2100-01-01&end=2100-01-31": {"owner", "manager"},
}


@pytest.mark.parametrize("role", sorted(ROLE_PERMISSIONS))
@pytest.mark.parametrize("path", sorted(ALLOWED))
def test_every_role_gets_only_its_own_figures(client, path, role):
    result = client.get(f"/api/home/{path}", headers=auth(role))
    assert (result.status_code == 403) == (role not in ALLOWED[path]), result.text
    if result.status_code == 200:
        assert result.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("path", sorted(ALLOWED))
def test_signed_out_gets_nothing(client, path):
    assert client.get(f"/api/home/{path}").status_code in (401, 403)


def test_a_removed_finance_person_is_refused_at_once(client):
    db = app.dependency_overrides[get_db]()
    next(u for u in db.tables["users"] if u["role"] == "ar_specialist")["is_active"] = False
    assert client.get("/api/home/receivables", headers=auth("ar_specialist")).status_code == 403


def test_money_figures(client):
    owed = client.get("/api/home/receivables", headers=auth("owner")).json()
    assert owed["past_due"] == "300.00" and owed["over_60"] == "0.00" and owed["customers_late"] == 1
    assert owed["buckets"]["days_31_60"] == "300.00"
    assert owed["first"] == [{"customer_id": "C1", "name": "Corner Deli", "past_due": "300.00", "over_60": "0.00",
                              "invoices": 1, "credit_to_apply": False}]
    bills = client.get("/api/home/payables", headers=auth("owner")).json()
    assert (bills["due_this_week"], bills["due_this_week_count"], bills["late_count"]) == ("400.00", 1, 0)
    cash = client.get("/api/home/cash", headers=auth("owner")).json()
    full = client.get("/api/finance/planning/cash-forecast", headers=auth("owner")).json()
    assert cash["in_bank"] == full["opening_cash"] == "500.00" and cash["lowest"] == full["lowest_week"]["closing"]


@pytest.mark.parametrize("path,source", [
    ("receivables", "invoice_summaries"), ("payables", "bills"), ("cash", "banks"), ("margin", "memos")])
def test_an_outage_is_an_error_not_a_zero(use, path, source):
    db = finance.FakeDB()
    db.tables["finance_planning_settings"] = [{"company_id": "tenant-a", "currency": "USD"}]
    assert use(finance.FakeAdapter(fail=source), db).get(
        f"/api/home/{path}", headers=auth("owner")).status_code == 503


def test_without_a_currency_no_amount_is_shown(use):
    result = use(finance.FakeAdapter(), finance.FakeDB()).get("/api/home/cash", headers=auth("owner")).json()
    assert result["state"] == "currency_needed" and "in_bank" not in result


class SalesAdapter(fakes.FakeAdapter):
    async def get_sales_report_inputs(self, *, current, prior):
        found = await super().get_sales_report_inputs(current=current, prior=prior)
        return {**found, "prior_invoices": [i for i in self.invoices if prior[0] <= i["date"] <= prior[1]],
                "prior_receipts": [], "prior_credits": []}


ACCOUNTS = [{"company_id": "tenant-a", "qb_customer_id": "c1", "assigned_rep_id": "user-sales_rep", "name": "C1"},
            {"company_id": "tenant-a", "qb_customer_id": "c2", "assigned_rep_id": "rep-2", "name": "C2"},
            {"company_id": "tenant-b", "qb_customer_id": "c2", "assigned_rep_id": "user-sales_rep", "name": "X"}]


def test_a_rep_sees_only_their_own_customers(use):
    db = fakes.FakeDB({"accounts": ACCOUNTS, "users": []})
    client = use(SalesAdapter([doc("1", TODAY, "c1", "100.00"), doc("2", TODAY, "c2", "7000.00")]), db)
    result = client.get("/api/home/my-customers", headers=auth("sales_rep"))
    assert result.status_code == 200, result.text
    body = result.json()
    assert (body["sales"], body["customers"], body["customers_ordered"]) == ("100.00", 1, 1)
    assert "7000" not in result.text and "c2" not in result.text.lower()
    nobody = client.get("/api/home/my-customers", headers=auth("sales_rep", sub="rep-9")).json()
    assert nobody["state"] == "no_customers" and "sales" not in nobody


def test_company_sales_with_a_goal_and_with_the_goals_down(use):
    goal = {**GOAL, "company_id": "tenant-a", "period_start": START.isoformat(),
            "deadline": (START + timedelta(days=40)).isoformat(), "target_value": "1000"}
    db = fakes.FakeDB({"owner_goals": [goal]})
    client = use(SalesAdapter([doc("1", TODAY, "c1", "100.00")]), db)
    body = client.get("/api/home/sales", headers=auth("owner")).json()
    assert body["sales"] == "100.00" and body["goal"]["left"] == "900.00" and body["goal_status"] == "observed"
    db.fail.add("owner_goals")
    body = client.get("/api/home/sales", headers=auth("owner")).json()
    assert body["sales"] == "100.00" and body["goal"] is None and body["goal_status"] == "unavailable"


def test_sales_outage_and_wrong_date(use):
    client = use(SalesAdapter(fail=["sales"]), fakes.FakeDB())
    assert client.get("/api/home/sales", headers=auth("owner")).status_code == 503
    far = (TODAY + timedelta(days=5)).isoformat()
    assert client.get(f"/api/home/sales?today={far}", headers=auth("owner")).status_code == 422


def test_saved_answers_never_cross_companies_or_people(use, monkeypatch):
    store = {}

    class Memory:
        def get(self, key):
            return store.get(key)

        def setex(self, key, seconds, value):
            assert seconds <= (api.LAST_SECONDS if ":last:" in key else 300)
            store[key] = value
    monkeypatch.setattr(api, "_redis", Memory)
    db = fakes.FakeDB({"accounts": ACCOUNTS, "users": []})
    client = use(SalesAdapter([doc("1", TODAY, "c1", "100.00"), doc("2", TODAY, "c2", "7000.00")]), db)
    get = lambda **who: client.get("/api/home/my-customers", headers=auth("sales_rep", **who)).json()
    first = get()
    assert get() == first and len(store) == 2               # the saved answer is reused
    assert get(sub="rep-2")["sales"] == "7000.00"           # another rep
    assert get(company="tenant-b")["sales"] == "7000.00"    # another company, its own customer list
    db.tables["accounts"][0]["assigned_rep_id"] = "rep-2"   # given to someone else
    assert get()["state"] == "no_customers"


def test_the_last_answer_is_encrypted_and_only_for_the_same_person_and_customers(use, monkeypatch):
    store = {}

    class Memory:
        def get(self, key):
            return store.get(key)

        def setex(self, key, _seconds, value):
            store[key] = value
    monkeypatch.setattr(api, "_redis", Memory)
    db = fakes.FakeDB({"accounts": ACCOUNTS, "users": []})
    adapter = SalesAdapter([doc("1", TODAY, "c1", "100.00"), doc("2", TODAY, "c2", "7000.00")])
    client = use(adapter, db)

    def last(what="my-customers", role="sales_rep", **who):
        return client.get(f"/api/home/{what}?last=true", headers=auth(role, **who))
    assert last().status_code == 404 and not store          # none yet, and QuickBooks is not read for it
    fresh = client.get("/api/home/my-customers", headers=auth("sales_rep")).json()
    kept = [value for key, value in store.items() if ":last:" in key]
    assert len(kept) == 1 and "100.00" not in kept[0]
    for key in [key for key in store if ":last:" not in key]:
        del store[key]
    assert last().json() == fresh
    assert last(sub="rep-2").status_code == 404
    assert last(company="tenant-b").status_code == 404
    assert last("sales").status_code == 403                 # permission first, as for a new answer
    db.tables["accounts"][0]["assigned_rep_id"] = "rep-2"   # given to someone else
    assert last().json()["state"] == "no_customers"         # and no old figures


def test_cash_says_when_purchase_orders_are_missing(client):
    adapter = app.dependency_overrides[get_adapter]()
    assert client.get("/api/home/cash", headers=auth("owner")).json()["orders_missing"] is False

    async def down():
        raise ConnectionError("purchase orders down")
    adapter.get_open_purchase_orders_read_only = down
    body = client.get("/api/home/cash", headers=auth("owner")).json()
    assert body["partial"] is True and body["orders_missing"] is True and body["in_bank"] == "500.00"


def test_currency_comes_from_quickbooks_when_the_company_has_not_set_one(use):
    adapter = finance.FakeAdapter()

    async def home_currency():
        return "USD"
    adapter.get_home_currency_read_only = home_currency
    body = use(adapter, finance.FakeDB()).get("/api/home/cash", headers=auth("owner")).json()
    assert (body["state"], body["currency"], body["in_bank"]) == ("observed", "USD", "500.00")


def test_a_missing_currency_is_asked_again_not_remembered(use, monkeypatch):
    store = {}

    class Memory:
        def get(self, key):
            return store.get(key)

        def setex(self, key, _seconds, value):
            store[key] = value
    monkeypatch.setattr(api, "_redis", Memory)
    client = use(finance.FakeAdapter(), finance.FakeDB())
    assert client.get("/api/home/cash", headers=auth("owner")).json()["state"] == "currency_needed"
    assert not store


def test_money_uses_the_companys_day(client, monkeypatch):
    seen = []

    async def record(_adapter, *, today, **_):
        seen.append(today)
        raise HTTPException(503, "stop")
    monkeypatch.setattr(api, "company_today", lambda *_: date(2026, 12, 28))
    monkeypatch.setattr(api.planning, "compute_cash_forecast", record)
    client.get("/api/home/cash", headers=auth("owner"))
    assert seen == [date(2026, 12, 28)]


def test_a_past_period_has_its_own_figures_and_no_goal(use):
    first, last = date(TODAY.year - 1, 3, 1), date(TODAY.year - 1, 3, 31)
    goal = {**GOAL, "company_id": "tenant-a", "period_start": START.isoformat(),
            "deadline": (START + timedelta(days=40)).isoformat(), "target_value": "1000"}
    client = use(SalesAdapter([doc("1", last, "c1", "80.00"), doc("2", last + timedelta(days=1), "c1", "500.00"),
                               doc("3", first.replace(year=first.year - 1), "c1", "100.00")]), fakes.FakeDB({"owner_goals": [goal]}))
    body = client.get(f"/api/home/sales?start={first}&end={last}", headers=auth("owner")).json()
    assert (body["sales"], body["last_year"], body["change_pct"]) == ("80.00", "100.00", "-20.0")
    assert body["goal"] is None and (body["start"], body["end"]) == (str(first), str(last))


@pytest.mark.parametrize("query", [
    "start=2026-01-01", "start=2026-02-01&end=2026-01-01", "start=2024-01-01&end=2026-01-01", "start=2099-01-01&end=2099-01-31"])
def test_periods_that_make_no_sense_are_refused(client, query):
    for path in ("sales", "margin"):
        assert client.get(f"/api/home/{path}?{query}", headers=auth("owner")).status_code == 422


def test_a_saved_answer_belongs_to_its_dates(use, monkeypatch):
    store = {}
    monkeypatch.setattr(api, "_redis", lambda: type("M", (), {
        "get": lambda self, k: store.get(k), "setex": lambda self, k, s, v: store.__setitem__(k, v)})())
    client = use(SalesAdapter([doc("1", TODAY, "c1", "100.00")]), fakes.FakeDB())
    past = f"start={TODAY - timedelta(days=60)}&end={TODAY - timedelta(days=40)}"
    assert client.get("/api/home/sales", headers=auth("owner")).json()["sales"] == "100.00"
    assert client.get(f"/api/home/sales?{past}", headers=auth("owner")).json()["sales"] == "0.00"


def test_the_coming_month_counts_only_money_due_in_it(use):
    first = (TODAY.replace(day=1) + timedelta(days=32)).replace(day=1)
    final = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    class Adapter(finance.FakeAdapter):
        async def get_invoice_summaries_last_n_days(self, days):
            def owed(number, due, balance, **more):
                return {"id": number, "qb_id": number, "customer_id": "C1", "customer_name": "C", "date": TODAY, "due_date": due,
                        "total": Decimal(balance), "balance": Decimal(balance), "status": "open", **more}
            return [owed("1", first, "10.00"), owed("2", final, "5.50"), owed("3", final + timedelta(days=1), "99.00"),
                    owed("4", first - timedelta(days=1), "99.00"), owed("5", first, "99.00", status="void"),
                    owed("6", first, "99.00", currency="EUR"), owed("7", None, "99.00"), owed("8", "soon", "99.00")]

        async def get_open_bills_read_only(self):
            bill = (await super().get_open_bills_read_only())[0]
            return [{**bill, "source_bill_id": str(n), "due_date": due.isoformat(), "balance": Decimal("20.00")}
                    for n, due in enumerate((first, final, final + timedelta(days=1), TODAY))]

        async def get_sales_documents_between(self, start, end):
            assert (start, end) == prior_period(first, final)
            return [{"id": "x", "date": start, "total": "321.00", "tax": "0", "customer_id": "C1", "customer_name": "C"}], [], []
    db = finance.FakeDB(roles=list(ROLE_PERMISSIONS))
    db.tables["finance_planning_settings"] = [{"company_id": "tenant-a", "currency": "USD"}]
    client = use(Adapter(), db)
    body = client.get(f"/api/home/ahead?start={first}&end={final}", headers=auth("owner")).json()
    assert (body["customers_due"], body["customers_due_count"]) == ("15.50", 2)
    assert (body["bills_due"], body["bills_due_count"]) == ("40.00", 2)
    assert body["last_year"] == "321.00" and body["left_out"] == 3 and body["accounting_reconciled"] is False
    assert client.get(f"/api/home/ahead?start={TODAY}&end={final}", headers=auth("owner")).status_code == 422
