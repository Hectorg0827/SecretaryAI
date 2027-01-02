"""/api/logistics/inventory: plan, supply profiles, lot receipts/allocations/recall."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import logistics, logistics_inventory
from app.auth.rbac import get_current_user

CID = "11111111-1111-4111-8111-111111111111"


class _Res:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.rng, self.op, self.payload = db, name, {}, None, "select", None

    def select(self, *_):
        return self

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, a, b):
        self.rng = (a, b)
        return self

    def upsert(self, rows, **kw):
        self.op, self.payload, self.kw = "upsert", rows, kw
        return self

    def execute(self):
        store = self.db.tables.setdefault(self.name, [])
        if self.db.fail == self.name:
            raise RuntimeError("down")
        if self.op == "upsert":
            rows = self.payload if isinstance(self.payload, list) else [self.payload]
            self.db.writes.append((self.name, rows, self.kw))
            store.extend(rows)
            return _Res(rows)
        rows = [r for r in store if all(str(r.get(k)) == str(v) for k, v in self.filters.items())]
        if self.rng:
            rows = rows[self.rng[0]:self.rng[1] + 1]
        return _Res(rows)


class _DB:
    def __init__(self):
        self.tables, self.writes, self.fail = {}, [], None

    def table(self, name):
        return _Q(self, name)


class _Adapter:
    async def get_inventory_merged(self):
        return [
            {"qb_id": "1", "sku": "RIOJA", "product_name": "Rioja", "total_qty": 500,
             "weekly_sell_rate": 70, "weekly_sell_rate_observed": True},
            {"qb_id": "2", "sku": "NEW", "product_name": "New wine", "total_qty": 40,
             "weekly_sell_rate_observed": False},
        ]


def _client(role="manager", db=None):
    db = db or _DB()
    app = FastAPI()
    app.include_router(logistics.router, prefix="/api/logistics")
    app.dependency_overrides[get_current_user] = lambda: {"sub": "user-1", "company_id": CID, "role": role}
    app.dependency_overrides[logistics_inventory.get_db] = lambda: db
    app.dependency_overrides[logistics_inventory.get_adapter] = lambda: _Adapter()
    return TestClient(app), db


def test_plan_uses_profiles_and_flags_unassessed():
    client, db = _client()
    db.tables["sku_supply_profiles"] = [{"company_id": CID, "sku": "RIOJA", "cases_per_pallet": 60,
                                         "pallets_per_20ft": 10, "pallets_per_40ft": 20, "moq_cases": "300",
                                         "lead_time_days": 60, "service_level": "0.950",
                                         "safety_stock_override": None}]
    r = client.get("/api/logistics/inventory/plan")
    assert r.status_code == 200, r.text
    skus = {s["sku"]: s for s in r.json()["skus"]}
    assert skus["RIOJA"]["status"] == "order_now"
    assert skus["RIOJA"]["reorder_point"] is not None
    assert skus["RIOJA"]["container_plan"]["container"] in ("20ft", "40ft")
    assert skus["NEW"]["status"] == "unassessed" and skus["NEW"]["suggested_order_cases"] == "0"


def test_plan_fails_closed_when_profiles_unavailable():
    client, db = _client()
    db.fail = "sku_supply_profiles"
    assert client.get("/api/logistics/inventory/plan").status_code == 503


def test_profile_save_is_tenant_scoped_and_role_gated():
    client, db = _client()
    r = client.put("/api/logistics/inventory/profiles/RIOJA", json={"cases_per_pallet": 60, "moq_cases": "300"})
    assert r.status_code == 200
    name, rows, kw = db.writes[-1]
    assert name == "sku_supply_profiles" and rows[0]["company_id"] == CID and rows[0]["moq_cases"] == "300"
    viewer, _ = _client(role="sales_rep")
    assert viewer.put("/api/logistics/inventory/profiles/RIOJA", json={}).status_code == 403


def test_lot_receipt_allocation_and_recall_csv():
    client, db = _client()
    r = client.post("/api/logistics/inventory/lots/receipts", json={
        "receipt_ref": "RCV-1", "supplier_name": "Bodega Uno", "received_on": "2026-11-01",
        "lines": [{"sku": "RIOJA", "lot": "L-A", "good_cases": "100", "expiry_date": "2028-01-01"}]})
    assert r.status_code == 201, r.text
    assert db.tables["inventory_lot_movements"][0]["company_id"] == CID
    assert db.tables["inventory_lot_movements"][0]["source_system"] == "user_confirmed"

    r = client.post("/api/logistics/inventory/lots/allocations", json={
        "sku": "RIOJA", "quantity_cases": "30", "customer_id": "cust-1", "customer_name": "Wine Bar",
        "invoice_ref": "INV-9", "invoice_date": "2026-12-01"})
    assert r.status_code == 200, r.text
    assert r.json()["fully_traced"] is True and r.json()["saved"] is True

    r = client.get("/api/logistics/inventory/lots/recall", params={"sku": "RIOJA", "lot": "L-A"})
    body = r.json()
    assert body["customers"][0]["customer_id"] == "cust-1" and body["on_hand_cases"] == "70.0000"

    r = client.get("/api/logistics/inventory/lots/recall", params={"sku": "RIOJA", "lot": "L-A", "format": "csv"})
    assert r.headers["content-type"].startswith("text/csv")
    assert "sold_to_customer" in r.text and "INV-9" in r.text


def test_allocation_dry_run_does_not_write_and_shortfall_reported():
    client, db = _client()
    r = client.post("/api/logistics/inventory/lots/allocations", json={
        "sku": "RIOJA", "quantity_cases": "5", "customer_id": "c", "invoice_ref": "I",
        "invoice_date": "2026-12-01", "dry_run": True})
    assert r.status_code == 200
    assert r.json()["unallocated_cases"] == "5.0000" and r.json()["saved"] is False
    assert not db.writes


def test_receipt_requires_supplier_and_positive_quantity():
    client, _ = _client()
    bad = {"receipt_ref": "R", "received_on": "2026-11-01",
           "lines": [{"sku": "X", "lot": "L", "good_cases": "1"}]}
    assert client.post("/api/logistics/inventory/lots/receipts", json=bad).status_code == 422
    bad.update(supplier_name="S", lines=[{"sku": "X", "lot": "L", "good_cases": "0"}])
    assert client.post("/api/logistics/inventory/lots/receipts", json=bad).status_code == 422


def test_recall_requires_manage_inventory():
    client, _ = _client(role="sales_rep")
    assert client.get("/api/logistics/inventory/lots/recall", params={"sku": "X", "lot": "L"}).status_code == 403


def test_allocation_retry_over_api_is_idempotent_and_conflict_is_409():
    client, db = _client()
    client.post("/api/logistics/inventory/lots/receipts", json={
        "receipt_ref": "RCV-1", "supplier_name": "Bodega Uno", "received_on": "2026-11-01",
        "lines": [{"sku": "RIOJA", "lot": "L-A", "good_cases": "10"},
                  {"sku": "RIOJA", "lot": "L-B", "good_cases": "10"}]})
    body = {"sku": "RIOJA", "quantity_cases": "10", "customer_id": "c1", "invoice_ref": "INV-1",
            "invoice_line_ref": "1", "invoice_date": "2026-12-01"}
    first = client.post("/api/logistics/inventory/lots/allocations", json=body)
    retry = client.post("/api/logistics/inventory/lots/allocations", json=body)
    assert first.json()["newly_recorded"] == 1 and retry.json()["newly_recorded"] == 0
    sold = [r for r in db.tables["inventory_lot_movements"] if r["movement_type"] == "sale_allocation"]
    assert len(sold) == 1 and sold[0]["quantity_cases"] == "10.0000"

    original = _Q.execute

    def oversell(self):
        if self.op == "upsert" and self.name == "inventory_lot_movements":
            raise RuntimeError("insufficient lot balance for RIOJA lot L-B (available 0, requested 4)")
        return original(self)

    _Q.execute = oversell
    try:
        r = client.post("/api/logistics/inventory/lots/allocations", json=dict(
            body, invoice_ref="INV-2", quantity_cases="4"))
    finally:
        _Q.execute = original
    assert r.status_code == 409


def test_recalled_lot_is_blocked_on_preview_and_save():
    client, db = _client()
    assert client.post("/api/logistics/inventory/lots/receipts", json={
        "receipt_ref":"R", "supplier_name":"Supplier", "received_on":"2026-11-01",
        "lines":[{"sku":"RIOJA","lot":"L-A","good_cases":"10"}]}).status_code == 201
    db.tables["compliance_recalls"] = [{"id":"r", "company_id":CID, "sku":"rioja", "lot_code":"l-a", "status":"open"}]
    body = {"sku":"RIOJA", "quantity_cases":"2", "customer_id":"C", "invoice_ref":"I",
            "invoice_date":"2026-12-01", "lot_code":"L-A"}
    for dry_run in (True, False):
        r = client.post("/api/logistics/inventory/lots/allocations", json={**body,"dry_run":dry_run})
        assert r.status_code == 409, r.text
    assert not any(m["movement_type"] == "sale_allocation" for m in db.tables["inventory_lot_movements"])
    db.fail = "compliance_recalls"
    assert client.post("/api/logistics/inventory/lots/allocations", json=body).status_code == 503
