"""Finance planning HTTP API: scopes, live-role check, outages, settings, reminder drafts."""
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_adapter, get_db
from app.api import finance_planning
from app.auth.jwt import create_access_token
from app.connectors.base import Customer, Invoice
from app.main import app
from app.utils.company_date import company_today

TODAY = company_today(None, None)  # the day the app uses, not the server's UTC day
D = Decimal


class Result:
    def __init__(self, data):
        self.data = data


class Query:
    def __init__(self, db, table):
        self.db, self.table_name, self.filters, self.op, self.payload = db, table, [], "select", None

    def select(self, *_a, **_k):
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def limit(self, *_):
        return self

    def order(self, *_a, **_k):
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def upsert(self, payload, **_):
        self.op, self.payload = "upsert", payload
        return self

    def execute(self):
        if self.table_name in self.db.fail:
            raise ConnectionError("db down")
        rows = self.db.tables.setdefault(self.table_name, [])
        if self.op == "insert":
            rows.append(dict(self.payload))
            return Result([self.payload])
        if self.op == "upsert":
            key = "company_id" if self.table_name == "finance_planning_settings" else None
            if key:
                rows[:] = [r for r in rows if r.get(key) != self.payload[key]]
            elif self.table_name == "report_snapshots":
                rows[:] = [r for r in rows if not (r["company_id"] == self.payload["company_id"]
                                                   and r["report_type"] == self.payload["report_type"])]
            rows.append(dict(self.payload))
            return Result([self.payload])
        return Result([r for r in rows if all(str(r.get(k)) == str(v) for k, v in self.filters)])


class FakeDB:
    def __init__(self, roles=None):
        self.fail: set[str] = set()
        self.tables = {"users": [
            {"id": f"user-{role}", "company_id": "tenant-a", "role": role, "is_active": True}
            for role in (roles or ["owner", "manager", "finance_controller", "ar_specialist",
                                   "ap_specialist", "pricing_billbacks"])
        ], "companies": [{"id": "tenant-a", "name": "Lion Imports"}]}

    def table(self, name):
        return Query(self, name)


def inv(iid, cid, total, balance, due_offset, lines=()):
    return Invoice(id=iid, qb_id=iid, customer_id=cid, customer_name=cid,
                   date=TODAY - timedelta(days=20), due_date=TODAY + timedelta(days=due_offset),
                   total=D(total), balance=D(balance), status="open" if D(balance) else "paid",
                   line_items=[{"item_id": i, "quantity": D(q), "amount": D(a)} for i, q, a in lines])


class FakeAdapter:
    def __init__(self, fail=None):
        self.fail = fail
        self.calls = []

    def finance_source_system(self):
        return "quickbooks_online"

    async def _ret(self, name, value):
        self.calls.append(name)
        if self.fail == name:
            raise ConnectionError("QuickBooks unreachable")
        return value

    async def get_open_bills_read_only(self):
        return await self._ret("bills", [
            {"source_bill_id": "B1", "vendor_id": "V1", "vendor_name": "Ocean Freight Co",
             "total": D("400.00"), "balance": D("400.00"), "due_date": (TODAY + timedelta(days=2)).isoformat(),
             "line_accounts": [], "line_descriptions": [], "currency": None},
        ])

    async def get_vendor_credits_read_only(self):
        return await self._ret("credits", [])

    async def get_bank_balances_read_only(self):
        return await self._ret("banks", [{"id": "1", "name": "Checking", "balance": D("500.00"), "currency": "USD"}])

    async def get_customer_payments_read_only(self, *_):
        return await self._ret("payments", [])

    async def get_open_purchase_orders_read_only(self):
        return await self._ret("pos", [])

    async def get_invoice_summaries_last_n_days(self, days):
        return await self._ret("invoice_summaries", [
            inv("I1", "C1", "300.00", "300.00", -40),
            inv("I2", "C2", "50.00", "0.00", -5),
        ])

    async def get_all_customers(self):
        return await self._ret("customers", [
            Customer(id="C1", qb_id="C1", name="Corner Deli", email="ap@deli.test", phone=None,
                     state="FL", balance=D("300.00")),
            Customer(id="C2", qb_id="C2", name="Bay Grocers", email=None, phone=None,
                     state="GA", balance=D("0")),
        ])

    async def get_invoices_between(self, start, end):
        return await self._ret("invoices", [
            inv("I1", "C1", "300.00", "300.00", -40, lines=[("1", "10", "300.00")]),
        ])

    async def get_credit_memos_read_only(self, *_):
        return await self._ret("memos", [])

    async def get_item_costs_read_only(self):
        return await self._ret("items", {"1": {"name": "Rioja", "sku": "R1", "brand": "Bodega", "unit_cost": D("20")}})


def auth(role, company="tenant-a"):
    token = create_access_token({"sub": f"user-{role}", "company_id": company, "role": role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env():
    db, adapter = FakeDB(), FakeAdapter()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_adapter] = lambda: adapter
    yield TestClient(app), db, adapter
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_adapter, None)


BASE = "/api/finance/planning"
PERIOD = f"start={(TODAY - timedelta(days=30)).isoformat()}&end={TODAY.isoformat()}"


def test_ap_report_for_owner_discloses_source_and_uses_strings(env):
    client, _, _ = env
    r = client.get(f"{BASE}/ap?currency=USD", headers=auth("owner"))
    assert r.status_code == 200
    body = r.json()
    assert body["source_system"] == "quickbooks_online"
    assert body["accounting_reconciled"] is False and body["actions_executed"] is False
    assert body["open_total"] == "400.00"
    assert body["by_category"]["freight"] == "400.00"
    assert body["due_this_week"][0]["source_bill_id"] == "B1"
    assert r.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("role,path,expected", [
    ("ap_specialist", "/ap?currency=USD", 200),
    ("ar_specialist", "/ap?currency=USD", 403),
    ("ar_specialist", "/ar/collections?currency=USD", 200),
    ("ap_specialist", "/ar/collections?currency=USD", 403),
    ("finance_controller", "/cash-forecast?currency=USD", 200),
    ("ap_specialist", "/cash-forecast?currency=USD", 403),
    ("pricing_billbacks", f"/margins?{PERIOD}&currency=USD", 200),
    ("pricing_billbacks", f"/brand-pnl?{PERIOD}&currency=USD", 403),
    ("manager", f"/brand-pnl?{PERIOD}&currency=USD", 200),
    ("sales_rep", "/ap?currency=USD", 403),
    ("back_office", "/ap?currency=USD", 403),
])
def test_finance_scopes(env, role, path, expected):
    client, _, _ = env
    assert client.get(BASE + path, headers=auth(role)).status_code == expected


def test_revoked_role_in_database_is_denied_even_with_valid_jwt(env):
    client, db, _ = env
    db.tables["users"] = [{"id": "user-owner", "company_id": "tenant-a", "role": "viewer", "is_active": True}]
    assert client.get(f"{BASE}/ap?currency=USD", headers=auth("owner")).status_code == 403


def test_other_tenant_session_cannot_use_tenant_a_user_row(env):
    client, _, _ = env
    assert client.get(f"{BASE}/ap?currency=USD", headers=auth("owner", company="tenant-b")).status_code == 403


def test_no_currency_means_no_read_and_no_amounts(env):
    client, _, adapter = env
    body = client.get(f"{BASE}/ap", headers=auth("owner")).json()
    assert body["report_status"] == "unavailable" and body["exceptions"] == ["currency_unverified"]
    assert adapter.calls == []


def test_source_outage_is_503_not_zero(env):
    client, _, adapter = env
    adapter.fail = "bills"
    assert client.get(f"{BASE}/ap?currency=USD", headers=auth("owner")).status_code == 503


def test_cash_forecast_alert_stored_for_briefing(env):
    client, db, _ = env
    client.put(f"{BASE}/settings", json={"currency": "USD", "low_cash_threshold": "1000"},
               headers=auth("owner"))
    body = client.get(f"{BASE}/cash-forecast", headers=auth("owner")).json()
    assert body["opening_cash"] == "500.00"
    assert body["alert"]["week"] == 1
    assert body["alert_stored_for_briefing"] is True
    alert = finance_planning.read_cash_alert(db, "tenant-a")
    assert alert["week"] == 1 and alert["source_system"] == "quickbooks_online"
    assert finance_planning.read_cash_alert(db, "tenant-b") is None


def test_settings_only_owner_or_manager_can_change(env):
    client, db, _ = env
    assert client.put(f"{BASE}/settings", json={"currency": "USD"},
                      headers=auth("finance_controller")).status_code == 403
    bad = client.put(f"{BASE}/settings", json={"allocation_model": {"cost_pools": [
        {"key": "x", "amount": "1", "driver": "magic"}]}}, headers=auth("owner"))
    assert bad.status_code == 422
    ok = client.put(f"{BASE}/settings", json={
        "company_id": "tenant-b"}, headers=auth("owner"))
    assert ok.status_code == 422  # client-supplied company id is never accepted
    saved = client.put(f"{BASE}/settings", json={
        "currency": "USD", "vendor_categories": {"V1": "supplier"},
        "allocation_model": {"cost_pools": [{"key": "rep", "amount": "100", "driver": "revenue"}]},
    }, headers=auth("manager")).json()
    assert saved["currency"] == "USD"
    assert db.tables["finance_planning_settings"][0]["company_id"] == "tenant-a"
    pnl = client.get(f"{BASE}/brand-pnl?{PERIOD}", headers=auth("owner")).json()
    assert pnl["rows"][0]["allocated_costs"] == "100.00"
    assert pnl["rows"][0]["brand_profit"] == "0.00"   # 300 - 200 cogs - 100
    ap = client.get(f"{BASE}/ap", headers=auth("owner")).json()
    assert ap["by_category"]["supplier"] == "400.00"


def test_margins_endpoint_hides_internal_fields_and_validates_period(env):
    client, _, _ = env
    body = client.get(f"{BASE}/margins?{PERIOD}&dimension=territory&currency=USD", headers=auth("owner")).json()
    assert body["rows"][0]["label"] == "FL" and body["rows"][0]["gross_margin"] == "100.00"
    assert "_rows_exact" not in body
    future = f"start={TODAY.isoformat()}&end={(TODAY + timedelta(days=3)).isoformat()}"
    assert client.get(f"{BASE}/margins?{future}&currency=USD", headers=auth("owner")).status_code == 422


def test_collections_read_only(env):
    client, db, _ = env
    body = client.get(f"{BASE}/ar/collections?currency=USD", headers=auth("ar_specialist")).json()
    assert body["priorities"][0]["customer_name"] == "Corner Deli"
    assert body["priorities"][0]["collectible_overdue_amount"] == "300.00"
    assert body["reminder_drafts_enabled"] is False
    assert "drafts" not in db.tables


def test_reminder_drafts_disabled_by_default(env):
    client, db, _ = env
    r = client.post(f"{BASE}/ar/reminder-drafts", json={"currency": "USD"}, headers=auth("owner"))
    assert r.status_code == 404
    assert "drafts" not in db.tables


def test_reminder_drafts_go_to_approval_queue_once(env, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "finance_collection_reminder_drafts_enabled", True)
    client, db, _ = env
    r = client.post(f"{BASE}/ar/reminder-drafts", json={"currency": "USD", "language": "es"},
                    headers=auth("ar_specialist"))
    assert r.status_code == 200
    body = r.json()
    assert body["sent"] == 0 and len(body["created"]) == 1
    draft = db.tables["drafts"][0]
    assert draft["action_type"] == "draft_collection_reminder" and draft["status"] == "pending"
    assert draft["company_id"] == "tenant-a"
    assert draft["content"]["language"] == "es" and draft["content"]["to_email"] == "ap@deli.test"
    assert draft["content"]["external_send_authorized"] is False
    again = client.post(f"{BASE}/ar/reminder-drafts", json={"currency": "USD"}, headers=auth("owner")).json()
    assert again["created"] == [] and again["skipped"][0]["reason"] == "reminder_already_pending"
    assert client.post(f"{BASE}/ar/reminder-drafts", json={"currency": "USD"},
                       headers=auth("ap_specialist")).status_code == 403
