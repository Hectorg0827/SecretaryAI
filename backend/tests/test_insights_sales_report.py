"""Year-over-year sales report: facts engine, QBO field parsing and endpoints."""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from app.api.deps import get_adapter, get_db
from app.api.insights import sales_report as route
from app.auth.rbac import get_current_user
from app.connectors.base import Invoice
from app.connectors.qb_online import (
    _invoice_sales_rep, item_brand_hint, sales_rep_field_status_from_preferences,
)
from app.intelligence.sales_report import (
    build_sales_facts, prior_period, same_day_last_year, validate_period,
)
from app.main import app

URL = "/api/insights/sales-report"
BRANDS_URL = "/api/insights/sales-report/brands"
CUR = (date(2026, 1, 1), date(2026, 3, 31))
PRI = (date(2025, 1, 1), date(2025, 3, 31))


def inv(inv_id, customer, day, lines, *, status="paid", rep=None, name=None, total=None, **extra):
    if total is None:
        total = sum((x["amount"] for x in lines), Decimal("0"))
    return Invoice(id=inv_id, qb_id=inv_id, customer_id=customer, customer_name=name or customer,
                   date=day, due_date=None, total=Decimal(str(total)), balance=Decimal("0"),
                   status=status, line_items=lines, sales_rep=rep, **extra)


def line(item_id, qty, amount, name=""):
    return {"item_id": item_id, "name": name, "quantity": Decimal(str(qty)), "amount": Decimal(str(amount))}


ITEMS = {
    "A": {"name": "Reposado 750ml", "sku": "REP-750", "brand": "Casa Verde"},
    "B": {"name": "Blanco 1L", "sku": "BLA-1L", "brand": None},
}


def facts(current=None, prior=None, overrides=None, items=ITEMS):
    return build_sales_facts(
        current_invoices=current or [], prior_invoices=prior or [],
        current=CUR, prior=PRI, items=items, brand_overrides=overrides or {},
    )


# ── periods ────────────────────────────────────────────────────────────────────

def test_prior_period_is_same_dates_last_year_and_leap_day_safe():
    assert prior_period(*CUR) == PRI
    assert same_day_last_year(date(2028, 2, 29)) == date(2027, 2, 28)


@pytest.mark.parametrize("start,end,today", [
    (date(2026, 3, 1), date(2026, 2, 1), date(2026, 6, 1)),   # reversed
    (date(2026, 1, 1), date(2026, 7, 1), date(2026, 6, 1)),   # future end
    (date(2024, 1, 1), date(2025, 6, 1), date(2026, 6, 1)),   # > 1 year
])
def test_invalid_periods_rejected(start, end, today):
    with pytest.raises(ValueError):
        validate_period(start, end, today=today)


# ── facts engine ───────────────────────────────────────────────────────────────

def test_facts_split_current_and_prior_with_exact_cents():
    result = facts(
        current=[inv("1", "C1", date(2026, 2, 1), [line("A", 2, "10.005"), line("B", 1, 5)], rep="Ana")],
        prior=[inv("9", "C1", date(2025, 2, 1), [line("A", 1, "4.99")])],
    )
    current = [f for f in result["facts"] if f[0] == 0]
    prior = [f for f in result["facts"] if f[0] == 1]
    assert sum(f[5] for f in current) == 1501       # 10.01 + 5.00 (half-up cents)
    assert sum(f[5] for f in prior) == 499
    assert result["reps"] == ["", "Ana"]
    assert result["invoice_count"] == 2
    assert result["customers"] == [{"id": "C1", "name": "C1"}]


def test_each_fact_carries_the_day_inside_its_own_period():
    result = facts(
        current=[inv("1", "C1", CUR[0], [line("A", 1, 1)]), inv("2", "C1", CUR[1], [line("A", 1, 1)])],
        prior=[inv("9", "C1", date(2025, 2, 1), [line("A", 1, 1)])],
    )
    assert result["fact_columns"][7] == "day"
    assert [(f[0], f[7]) for f in result["facts"]] == [(0, 0), (0, 89), (1, 31)]


def test_void_draft_out_of_period_and_duplicate_invoices_are_excluded_and_counted():
    result = facts(current=[
        inv("1", "C1", date(2026, 1, 5), [line("A", 1, 100)]),
        inv("1", "C1", date(2026, 1, 5), [line("A", 1, 100)]),            # duplicate
        inv("2", "C1", date(2026, 1, 6), [line("A", 1, 100)], status="voided"),
        inv("3", "C1", date(2026, 1, 7), [line("A", 1, 100)], status="Draft"),
        inv("4", "C1", date(2026, 6, 1), [line("A", 1, 100)]),            # outside
    ])
    assert sum(f[5] for f in result["facts"]) == 10000
    q = result["quality"]
    assert q["invoices_duplicate"] == 1 and q["invoices_excluded_status"] == 2
    assert q["invoices_outside_period"] == 1 and q["invoices_used"] == 1


def test_returns_and_negative_lines_reduce_sales_and_bad_lines_are_skipped():
    result = facts(current=[inv("1", "C1", date(2026, 1, 5), [
        line("A", 5, 50), line("A", -1, -10), {"item_id": "", "amount": 3}, "junk",
    ], total=43)])
    # The unreadable lines are not lost: the invoice total still counts.
    assert sum(f[5] for f in result["facts"]) == 4300
    assert result["quality"]["lines_skipped"] == 2


def test_missing_rep_is_unassigned_and_counted():
    result = facts(current=[inv("1", "C1", date(2026, 1, 5), [line("A", 1, 1), line("B", 1, 1)])])
    assert {f[4] for f in result["facts"]} == {0}
    assert result["quality"]["lines_without_rep"] == 2


def test_brand_precedence_override_then_quickbooks_then_none():
    result = facts(
        current=[inv("1", "C1", date(2026, 1, 5), [line("A", 1, 1), line("B", 1, 1), line("Z", 1, 1, "Mystery")])],
        overrides={"B": "Sol Azul"},
    )
    by_id = {p["id"]: p for p in result["products"]}
    assert (by_id["A"]["brand"], by_id["A"]["brand_source"]) == ("Casa Verde", "quickbooks")
    assert (by_id["B"]["brand"], by_id["B"]["brand_source"]) == ("Sol Azul", "override")
    assert (by_id["Z"]["brand"], by_id["Z"]["brand_source"], by_id["Z"]["name"]) == ("", "none", "Mystery")


def test_names_with_control_characters_are_single_line():
    result = facts(current=[inv("1", "C1", date(2026, 1, 5), [line("A", 1, 1)], rep="Ana\nEvil", name="Bad\x00Name")])
    assert result["reps"][1] == "Ana Evil"
    assert result["customers"][0]["name"] == "Bad Name"


# ── QuickBooks field parsing ───────────────────────────────────────────────────

def test_invoice_sales_rep_custom_field_parsing():
    assert _invoice_sales_rep({"CustomField": [
        {"Name": "PO Number", "StringValue": "123"},
        {"Name": "Sales  Rep", "StringValue": "  Maria  Lopez "},
    ]}) == "Maria Lopez"
    assert _invoice_sales_rep({"CustomField": [{"Name": "Sales Rep", "StringValue": "  "}]}) is None
    assert _invoice_sales_rep({}) is None


def _prefs(name, enabled=True):
    return {"SalesFormsPrefs": {"CustomField": [
        {"CustomField": [{"Name": "SalesFormsPrefs.UseSalesCustom1", "BooleanValue": enabled}]},
        {"CustomField": [{"Name": "SalesFormsPrefs.SalesCustomName1", "StringValue": name}]},
    ]}}


def test_sales_rep_field_status_from_preferences():
    assert sales_rep_field_status_from_preferences(_prefs("Sales Rep")) == "configured"
    assert sales_rep_field_status_from_preferences(_prefs("Sales Rep", enabled=False)) == "missing"
    assert sales_rep_field_status_from_preferences(_prefs("Crew #")) == "missing"
    assert sales_rep_field_status_from_preferences({}) == "unknown"


def test_item_brand_hint_uses_parent_or_category_path():
    assert item_brand_hint({"ParentRef": {"value": "7", "name": "Casa Verde"}}) == "Casa Verde"
    assert item_brand_hint({"FullyQualifiedName": "Sol Azul:Blanco 1L"}) == "Sol Azul"
    assert item_brand_hint({"Name": "Pump"}) is None


# ── endpoints ──────────────────────────────────────────────────────────────────

def _adapter():
    today = date.today()
    adapter = AsyncMock()
    adapter.get_sales_report_inputs.return_value = {
        "current_invoices": [inv("1", "C1", today - timedelta(days=2), [line("A", 3, 30)], rep="Ana")],
        "prior_invoices": [inv("9", "C1", same_day_last_year(today - timedelta(days=2)), [line("A", 1, 10)])],
        "current_receipts": [], "current_credits": [], "prior_receipts": [], "prior_credits": [],
        "items": ITEMS, "rep_field": "configured",
    }
    return adapter


class _DB:
    def __init__(self, overrides=None, fail=False, upsert_rows=None):
        self.overrides = overrides or []
        self.fail = fail
        self.upsert_rows = upsert_rows
        self.upserts = []

    def table(self, name):
        db = self

        class Q:
            def select(self, *_):
                return self

            def eq(self, *_):
                return self

            order = range = eq

            def upsert(self, row, **_):
                db.upserts.append(row)
                self.row = row
                return self

            def insert(self, *_a, **_k):
                return self

            def execute(self):
                if db.fail is True and name == "product_brand_overrides" or db.fail == name:
                    raise RuntimeError("table missing")
                if name == "product_brand_overrides" and db.upserts:
                    rows = db.upsert_rows if db.upsert_rows is not None else [db.upserts[-1]]
                    return SimpleNamespace(data=rows)
                return SimpleNamespace(data=db.overrides)
        return Q()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(route, "_cache_get", lambda key: None)
    monkeypatch.setattr(route, "_cache_set", lambda key, value: None)

    def make(role="owner", adapter=None, db=None):
        app.dependency_overrides[get_current_user] = lambda: {
            "sub": "user-1", "company_id": "tenant-a", "role": role,
        }
        app.dependency_overrides[get_adapter] = lambda: adapter or _adapter()
        app.dependency_overrides[get_db] = lambda: db or _DB()
        return TestClient(app)

    yield make
    for dep in (get_current_user, get_adapter, get_db):
        app.dependency_overrides.pop(dep, None)


def _period():
    end = date.today()
    return {"start": (end - timedelta(days=29)).isoformat(), "end": end.isoformat()}


def test_route_is_mounted():
    paths = {getattr(ctx, "path", "") for ctx in iter_route_contexts(app.routes)}
    assert {URL, BRANDS_URL} <= paths


def test_report_returns_advisory_facts_with_brand_overrides_applied(client):
    db = _DB(overrides=[{"item_id": "A", "brand": "House Brand"}])
    response = client(db=db).get(URL, params=_period())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "analysis_only" and body["actions_executed"] is False
    assert body["rep_field"] == "configured"
    assert body["products"][0]["brand"] == "House Brand"
    assert body["products"][0]["brand_source"] == "override"
    assert sum(f[5] for f in body["facts"] if f[0] == 0) == 3000
    assert sum(f[5] for f in body["facts"] if f[0] == 1) == 1000
    assert body["can_edit_brands"] is True


def test_report_still_works_when_brand_storage_missing(client):
    response = client(db=_DB(fail=True)).get(URL, params=_period())
    assert response.status_code == 200
    body = response.json()
    assert body["brand_edits_available"] is False and body["can_edit_brands"] is False
    assert body["products"][0]["brand"] == "Casa Verde"


def test_report_refuses_when_rep_assignments_cannot_be_read(client):
    """A sale credited to the wrong rep is worse than no report."""
    adapter = _adapter()
    assert client(adapter=adapter, db=_DB(fail="accounts")).get(URL, params=_period()).status_code == 503
    adapter.get_sales_report_inputs.assert_not_awaited()


def test_report_source_failure_is_503_not_empty(client):
    adapter = AsyncMock()
    adapter.get_sales_report_inputs.side_effect = RuntimeError("QBO down SECRET")
    response = client(adapter=adapter).get(URL, params=_period())
    assert response.status_code == 503
    assert "SECRET" not in response.text


def test_report_rejects_future_or_reversed_period(client):
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert client().get(URL, params={"start": date.today().isoformat(), "end": tomorrow}).status_code == 422


def test_report_requires_financial_permission(client):
    assert client(role="viewer").get(URL, params=_period()).status_code == 403


def test_cached_report_skips_quickbooks(client, monkeypatch):
    adapter = _adapter()
    cached = build_sales_facts(current_invoices=[], prior_invoices=[], current=CUR, prior=PRI,
                               items={}, brand_overrides={})
    cached["rep_field"] = "missing"
    monkeypatch.setattr(route, "_cache_get", lambda key: cached)
    response = client(adapter=adapter).get(URL, params=_period())
    assert response.status_code == 200 and response.json()["rep_field"] == "missing"
    adapter.get_sales_report_inputs.assert_not_awaited()


def test_cache_key_is_tenant_hashed():
    credit = route.RepCredit({"c1": "u1"}, {"u1": "Elena Ruiz"})
    key = route._cache_key("tenant-a", *CUR, credit)
    assert "tenant-a" not in key and "Elena" not in key and "2026-01-01:2026-03-31" in key
    # Giving a customer to another rep must not show the earlier answer.
    assert key != route._cache_key("tenant-a", *CUR, route.RepCredit({"c1": "u2"}, {"u1": "Elena Ruiz"}))


def test_owner_can_set_and_clear_brand(client):
    db = _DB()
    c = client(db=db)
    assert c.put(BRANDS_URL, json={"item_id": "B", "brand": "  Sol\nAzul "}).status_code == 200
    assert db.upserts[-1]["brand"] == "Sol Azul" and db.upserts[-1]["company_id"] == "tenant-a"
    assert c.put(BRANDS_URL, json={"item_id": "B", "brand": None}).status_code == 200
    assert db.upserts[-1]["brand"] is None


@pytest.mark.parametrize("role", ["finance_controller", "ar_specialist"])
def test_non_owner_manager_cannot_edit_brands(client, role):
    db = _DB()
    response = client(role=role, db=db).put(BRANDS_URL, json={"item_id": "B", "brand": "X"})
    assert response.status_code in (403,)
    assert db.upserts == []


def test_unconfirmed_brand_save_is_503(client):
    db = _DB(upsert_rows=[])
    assert client(db=db).put(BRANDS_URL, json={"item_id": "B", "brand": "X"}).status_code == 503


def test_brand_body_rejects_unknown_fields(client):
    assert client().put(BRANDS_URL, json={"item_id": "B", "brand": "X", "company_id": "other"}).status_code == 422
