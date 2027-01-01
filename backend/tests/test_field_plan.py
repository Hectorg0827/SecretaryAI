"""Plan my day, rep goals and the payment alert: own customers only, no invented numbers."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.api import field_plan, field_sales, home_figures
from app.api.deps import get_adapter, get_db
from app.auth.jwt import create_access_token
from app.intelligence import day_plan
from app.main import app
from app.utils.company_date import company_today
from test_sales_ops import fakes

TODAY = company_today(None, None)
ME, OTHER = "rep-me", "rep-other"


# ── rules ─────────────────────────────────────────────────────────────────────

def test_payments_counts_late_and_the_next_seven_days_and_skips_unknown_balances():
    day = date(2026, 12, 10)
    bill = lambda due, balance: {"due_date": due, "balance_due": balance}
    out = day_plan.payments([bill("2026-12-01", 100.10), bill("2026-12-08", 0.20), bill("2026-12-10", 5), bill("2026-12-17", 7),
                             bill("2026-12-18", 900), bill("2026-12-02", None), bill(None, 50), bill("2026-12-02", 0)], day)
    assert out == {"past_due": {"amount": "100.30", "days": 9}, "due_soon": {"amount": "12.00", "days": 0}}
    assert day_plan.payments([], day) == {"past_due": None, "due_soon": None}


def visit(n, **data):
    return {"id": f"v{n}", "created_at": f"2026-12-{n:02d}T10:00:00+00:00", "data": data}


def test_a_follow_up_stays_open_until_a_later_visit_closes_that_one():
    first, second = visit(1, follow_up="Bring the price"), visit(5, notes="Order-only visit; no inventory counted.")
    assert day_plan.open_follow_up([first, second])["text"] == "Bring the price"
    assert day_plan.open_follow_up([first, second, visit(9, follow_up_done="v1")]) is None
    assert day_plan.open_follow_up([visit(9, follow_up_done="v1", follow_up="Tasting"), first])["text"] == "Tasting"
    assert day_plan.last_note([visit(2, notes="Rosa was out"), second]) == {"text": "Rosa was out", "date": "2026-12-02"}


def sale(sku, day="2026-12-01", observed=True, quantity="2"):
    return {"invoice_date": day, "line_items_observed": observed, "lines": [{"sku": sku, "quantity": quantity}] if observed else []}


def test_product_ideas_compare_only_within_one_license_type():
    today = date(2026, 12, 10)
    kinds = {"a": "Liquor", "b": "Liquor", "c": "Liquor", "g1": "Grocery", "g2": "Grocery", "new": "Liquor", "blur": "Liquor"}
    bought = {"a": [sale("wine")], "b": [sale("wine"), sale("rum")], "c": [sale("wine"), sale("rum"), sale("gone")],
              "g1": [sale("beer")], "g2": [sale("beer")], "blur": [sale("wine"), sale("x", observed=False)]}
    catalog = [{"id": k, "name": k.title()} for k in ("wine", "rum", "beer")] + [{"id": "gone", "name": "Gone", "active": False}]
    ideas = day_plan.product_ideas(kinds, bought, catalog, today)
    assert ideas["a"] == [{"item_id": "rum", "name": "Rum", "stores": 2}]   # never beer for a liquor store
    assert ideas["b"] == [] and ideas["g1"] == []
    assert ideas["new"] == [] and ideas["blur"] == []                       # no history, or unclear history: no guess
    old = {**bought, "b": [sale("wine"), sale("rum", "2026-08-01")]}
    assert day_plan.product_ideas(kinds, old, catalog, today)["a"] == []    # one recent buyer is not a pattern


@pytest.mark.parametrize("today,sold,gap,days_left", [
    (date(2026, 12, 1), "0", "0", 23),          # first morning: nobody starts behind
    (date(2026, 12, 14), "100", "10", 14),      # 9 of 23 weekdays done: 90 expected
    (date(2026, 12, 14), "60", "-30", 14),
    (date(2026, 12, 13), "90", "0", 14),        # a Sunday adds nothing
])
def test_pace_is_measured_against_today_not_the_whole_month(today, sold, gap, days_left):
    out = day_plan.month_pace({"unit": "cases", "amount": 230}, {"cases": sold, "sales": "1"}, today)
    assert (out["gap"], out["days_left"], out["goal"]) == (gap, days_left, "230")


def test_no_goal_or_unknown_cases_gives_no_pace():
    day = date(2026, 12, 14)
    pace = day_plan.month_pace({"unit": "dollars", "amount": 2300}, {"sales": "899.93"}, day)
    assert pace["gap"] == "-0.07"
    assert day_plan.month_pace(None, {"cases": "5"}, day) is None
    assert day_plan.month_pace({"unit": "cases", "amount": None}, {"cases": "5"}, day) is None
    assert day_plan.month_pace({"unit": "cases", "amount": 10}, {"cases": None}, day) is None
    assert day_plan.month_pace({"unit": "dollars", "amount": 2300}, {"cases": None, "sales": "900.00"}, day)["gap"] == "0"


# ── HTTP ──────────────────────────────────────────────────────────────────────

def auth(role="sales_rep", sub=ME, company="tenant-a"):
    return {"Authorization": "Bearer " + create_access_token({"sub": sub, "company_id": company, "role": role})}


def invoice(iid, customer, days_ago=5, balance=0, due_in=None, sku="wine"):
    return {"qb_id": iid, "customer_id": customer, "customer_name": customer, "date": TODAY - timedelta(days=days_ago),
            "due_date": None if due_in is None else TODAY + timedelta(days=due_in), "total": 20, "balance": balance, "status": "open",
            "line_items_observed": True, "line_items": [{"item_id": sku, "name": sku, "quantity": 2, "unit_price": 10, "amount": 20}]}


class Books(fakes.FakeAdapter):
    def finance_source_system(self):
        return "quickbooks_online"

    async def get_home_currency_read_only(self):
        return "USD"

    products = [{"id": "wine", "name": "Wine"}, {"id": "rum", "name": "Rum"}]

    async def get_all_customers(self):
        return [{"qb_id": k, "name": k.upper(), "balance": 0} for k in ("mine1", "mine2", "private")]

    async def get_customer_addresses(self):
        return [{"id": k, "name": k, "street": "1 Main", "city": "Queens", "state": "NY", "zip": "11001"} for k in ("mine1", "mine2", "private")]

    async def get_orders_last_n_days(self, _days):
        return self.invoices

    async def get_open_invoice_summaries(self):
        if "open" in self.fail:
            raise ConnectionError("down")
        return [i for i in self.invoices if i["balance"]]


def tables():
    return {
        "users": [{"id": i, "full_name": n, "company_id": "tenant-a", "role": "sales_rep", "is_active": True} for i, n in ((ME, "Me"), (OTHER, "Other"))],
        "accounts": [{"company_id": "tenant-a", "qb_customer_id": k, "assigned_rep_id": r, "name": k} for k, r in
                     (("mine1", ME), ("mine2", ME), ("private", OTHER))],
        "field_settings": [{"company_id": "tenant-a", "kind": "license", "ref": "mine1", "data": {"permit": "111"}},
                           {"company_id": "tenant-a", "kind": "plan", "ref": OTHER, "data": {"date": TODAY.isoformat(), "stops": [
                               {"type": "account", "id": "private", "name": "PRIVATE STORE", "follow_up": "", "offer": "", "done": False}]}}],
        "field_visits": [
            {"id": "v1", "company_id": "tenant-a", "account": "mine1", "created_at": datetime.now(timezone.utc).isoformat(), "data": {"notes": "Hi", "follow_up": "Bring the price"}},
            {"id": "v2", "company_id": "tenant-a", "account": "private", "created_at": datetime.now(timezone.utc).isoformat(), "data": {"follow_up": "secret note"}}],
    }


@pytest.fixture
def use(monkeypatch):
    async def licenses(_where):
        return [{"licensepermitid": "111", "class": "0100", "description": "LIQUOR STORE", "dba": "Mine", "zipcode": "11001", "actualaddressofpremises": "1 Main",
                 "georeference": {"coordinates": [-73.9, 40.7]}, "expirationdate": "2099-01-01", "effectivedate": "2020-01-01"}]

    def down():
        raise ConnectionError("no cache")
    monkeypatch.setattr(field_sales, "licenses", licenses)
    monkeypatch.setattr(home_figures, "_redis", down)

    def install(invoices=(), db=None, fail=()):
        db = db or fakes.FakeDB(tables())
        app.dependency_overrides[get_adapter] = lambda: Books(invoices, fail=fail)
        app.dependency_overrides[get_db] = lambda: db
        return TestClient(app), db
    yield install
    app.dependency_overrides.pop(get_adapter, None)
    app.dependency_overrides.pop(get_db, None)


def test_a_rep_plans_with_their_own_customers_only(use):
    client, _ = use([invoice("1", "mine1", balance=20, due_in=-3), invoice("2", "mine2", balance=8, due_in=2), invoice("3", "private", balance=999, due_in=-9)])
    result = client.get("/api/field/plan", headers=auth())
    assert result.status_code == 200, result.text
    first, second = result.json()["accounts"]
    assert first["id"] == "mine1" and first["past_due"] == {"amount": "20.00", "days": 3} and first["point"] == [40.7, -73.9]
    assert first["follow_up"]["text"] == "Bring the price"
    assert second["due_soon"] == {"amount": "8.00", "days": 2} and second["point"] is None and second["zip"] == "11001"
    assert "private" not in result.text.lower() and "secret" not in result.text and "999" not in result.text


@pytest.mark.parametrize("role", ["owner", "manager", "viewer", "back_office", "warehouse"])
def test_only_reps_plan_a_day(use, role):
    client, _ = use()
    assert client.get("/api/field/plan", headers=auth(role, "x")).status_code == 403


def test_save_read_and_refuse_someone_elses_customer(use, monkeypatch):
    client, db = use()
    stop = lambda key: {"type": "account", "id": key, "name": key, "follow_up": "Call", "offer": "Rum"}
    lead = {"type": "prospect", "id": "NY:222", "name": "New Shop", "address": "2 Main"}
    assert client.get("/api/field/plan/today", headers=auth()).json()["stops"] is None
    body = {"date": TODAY.isoformat(), "stops": [stop("mine1"), lead]}
    monkeypatch.delenv("FIELD_PROSPECTING_ENABLED", raising=False)
    assert client.put("/api/field/plan", json=body, headers=auth()).status_code == 404
    monkeypatch.setenv("FIELD_PROSPECTING_ENABLED", "true")
    assert client.put("/api/field/plan", json=body, headers=auth()).status_code == 200
    assert [s["id"] for s in client.get("/api/field/plan/today", headers=auth()).json()["stops"]] == ["mine1", "NY:222"]
    assert client.put("/api/field/plan", json={**body, "stops": [stop("private")]}, headers=auth()).status_code == 404
    assert client.put("/api/field/plan", json={**body, "stops": [lead, lead]}, headers=auth()).status_code == 422
    old = (TODAY - timedelta(days=9)).isoformat()
    assert client.put("/api/field/plan", json={**body, "date": old}, headers=auth()).status_code == 422
    db.tables["accounts"][0]["assigned_rep_id"] = OTHER            # given to someone else
    assert [s["id"] for s in client.get("/api/field/plan/today", headers=auth()).json()["stops"]] == ["NY:222"]
    assert client.get("/api/field/plan/today", headers=auth(sub=OTHER)).json()["stops"][0]["id"] == "private"


def test_yesterdays_plan_is_not_shown_and_a_failed_save_says_so(use, monkeypatch):
    client, db = use()
    db.tables["field_settings"].append({"company_id": "tenant-a", "kind": "plan", "ref": ME,
                                        "data": {"date": (TODAY - timedelta(days=1)).isoformat(), "stops": []}})
    assert client.get("/api/field/plan/today", headers=auth()).json()["stops"] is None

    def refuse(*_a, **_k):
        raise RuntimeError("check constraint")
    monkeypatch.setattr(fakes._Query, "upsert", refuse)
    result = client.put("/api/field/plan", json={"date": TODAY.isoformat(), "stops": []}, headers=auth())
    assert result.status_code == 503 and "constraint" not in result.text


def test_managers_set_goals_and_the_rep_sees_the_pace_at_once(use):
    client, db = use([invoice("1", "mine1", days_ago=0)])
    assert client.get("/api/home/my-customers", headers=auth()).json()["pace"] is None
    goal = {"rep_id": ME, "unit": "cases", "amount": 230}
    assert client.put("/api/field/goals", json=goal, headers=auth()).status_code == 403
    assert client.put("/api/field/goals", json={**goal, "rep_id": "stranger"}, headers=auth("owner", "o")).status_code == 404
    assert client.put("/api/field/goals", json=goal, headers=auth("manager", "m")).status_code == 200
    assert client.get("/api/field/goals", headers=auth("owner", "o")).json()["reps"][0] == {"id": ME, "name": "Me", "unit": "cases", "amount": 230}
    body = client.get("/api/home/my-customers", headers=auth()).json()
    assert body["pace"]["goal"] == "230" and body["pace"]["sold"] == "2" and body["cases"] == "2.00"
    db.fail.add("field_settings")
    body = client.get("/api/home/my-customers", headers=auth()).json()
    assert body["pace"] is None and body["pace_status"] == "unavailable" and body["sales"]


def test_payment_alert_is_a_count_without_names_or_amounts(use):
    rows = [invoice("1", "mine1", balance=20, due_in=3), invoice("2", "mine1", balance=20, due_in=4), invoice("3", "mine2", balance=77, due_in=-1),
            invoice("4", "private", balance=999, due_in=1)]
    client, _ = use(rows)
    result = client.get("/api/home/my-payments", headers=auth())
    assert {k: result.json()[k] for k in ("due_soon", "past_due")} == {"due_soon": 1, "past_due": 1}
    assert "mine" not in result.text and "77" not in result.json().values()
    assert client.get("/api/home/my-payments", headers=auth("owner", "o")).status_code == 403
    client, _ = use(rows, fail=["open"])
    assert client.get("/api/home/my-payments", headers=auth()).status_code == 503   # an outage is never "0"


def test_a_visit_can_leave_and_close_a_follow_up():
    body = field_sales.Visit(id="11111111-1111-4111-8111-111111111111", notes="", counts=[], follow_up="Bring samples")
    assert body.model_dump(mode="json")["follow_up"] == "Bring samples" and body.follow_up_done is None
    assert field_plan.MAX_STOPS == 25


def performance_db():
    data = tables()
    for key in ('lead', 'district'):
        data['users'].append(dict(company_id='tenant-a', id=key, full_name=key, role='sales_rep', is_active=True))
    data['field_settings'].extend([
        dict(company_id='tenant-a', kind='team', ref='structure', data={'paths': {ME: ['lead', 'district']}}),
        dict(company_id='tenant-a', kind='goal', ref=ME, data={'amount': 8, 'unit': 'cases'}),
        dict(company_id='tenant-a', kind='goal', ref=OTHER, data={'amount': 100, 'unit': 'dollars'}),
    ])
    return fakes.FakeDB(data)


@pytest.mark.parametrize("actor", ["lead", "district"])
def test_team_performance_only_includes_reports_and_no_financial_detail(use, actor):
    client, _ = use([invoice('a','mine1',0), invoice('b','private',0)], db=performance_db())
    path = '/api/field/team-performance'
    result = client.get(path, headers=auth(sub=actor))
    assert result.status_code == 200, result.text
    assert "no-store" in result.headers['cache-control']
    data = result.json()
    assert data['goals'] == [dict(unit='cases', target=8, actual='2.00', percent=25, remaining='6.00', reps=1)]
    assert data['ordered'] == 1 and data['assigned'] == 2 and data['sales'] == '20.00'
    assert [r['id'] for r in data['rows']] == [ME]
    assert not any(key in result.text for key in ('private', OTHER, 'margin', 'cost', 'mine1'))
    for rep in (ME, OTHER):
        assert client.get(path, headers=auth(sub=rep)).status_code == 403


def test_team_performance_separates_units_and_blocks_failed_provider(use):
    path = '/api/field/team-performance'
    client, _ = use([invoice('a','mine1',0), invoice('b','private',0)], db=performance_db())
    data = client.get(path, headers=auth('manager','boss')).json()
    assert [(g['unit'],g['percent']) for g in data['goals']] == [('cases',25),('dollars',20)]
    assert data['sales']=='40.00' and len(data['rows'])==2
    client, _ = use(db=performance_db(),fail=['sales'])
    assert client.get(path, headers=auth(sub="lead")).status_code == 503


def test_team_missing_quantity_and_missing_goal(use):
    db = performance_db()
    db.tables['field_settings'].pop()
    row = invoice('q','mine1',0)
    row['line_items'][0]['quantity'] = None
    client, _ = use([row,invoice('b','private',0)],db=db)
    data = client.get('/api/field/team-performance',headers=auth('owner','boss')).json()
    assert len(data['goals'])==1 and data['goals'][0]['actual'] is None
    assert data['goals'][0]['percent'] is None and data['sales']=='40.00'
    assert next(r for r in data['rows'] if r['id']==OTHER)['goal'] is None


def test_team_header_only_sale_and_provenance(use):
    row = invoice("q", "mine1", 0)
    row["line_items"] = []
    client, _ = use([row, invoice("b", "mine1", 0)], db=performance_db())
    data = client.get("/api/field/team-performance", headers=auth(sub="lead")).json()
    assert data["source_system"] == "quickbooks_online" and data["currency"] == "USD"
    assert datetime.fromisoformat(data["source_observed_at"]).tzinfo
    assert data["quantity_unit"] == "cases" and data["accounting_reconciled"] is False
    assert data["sales"] == "40.00" and data["goals"][0]["percent"] is None
    assert data["rows"][0]["cases"] is None and data["rows"][0]["gap"] is None


def test_roster_second_page():
    db = performance_db()
    db.tables["users"].extend(dict(db.tables["users"][0], id=f"user-{i}") for i in range(1001))
    ctx = field_sales.access(dict(company_id="tenant-a", sub="boss", role="owner"), db)
    assert "user-1000" in ctx[3]


def test_team_disconnected(use, monkeypatch):
    from app.connectors.errors import QuickBooksNotConnected

    async def disconnected(*args, **kwargs):
        raise QuickBooksNotConnected()

    monkeypatch.setattr(Books, "get_sales_report_inputs", disconnected)
    client, _ = use(db=performance_db())
    response = client.get("/api/field/team-performance", headers=auth(sub="lead"))
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "quickbooks_not_connected"
