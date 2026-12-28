"""Leadership API: role gate, tenant scope, flows and what-if/health endpoints."""
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from app.api import leadership as route
from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.main import app
from leadership_fakes import FakeDB

CO = "co-a"


class Adapter:
    async def get_inventory_merged(self):
        return [{"qb_id": "1", "sku": "A", "product_name": "A", "unit_price": "100", "purchase_cost": "60"}]

    async def get_orders_last_n_days(self, days):
        return [{"status": "paid", "line_items": [{"item_id": "1", "quantity": 2}]}]

    async def get_all_customers(self):
        return []

    async def get_sales_report_inputs(self, *, current, prior):
        return {"current_receipts": [], "current_credits": [], 
                    "current_invoices": [], "items": {}}


@contextmanager
def client(role="owner", company=CO, db=None, adapter=Adapter()):
    db = db if db is not None else FakeDB()
    app.dependency_overrides[get_current_user] = lambda: {
        "sub": "u1", "company_id": company, "role": role, "company_name": "Lion"}
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[route._optional_adapter] = lambda: adapter
    try:
        yield TestClient(app), db
    finally:
        for dep in (get_current_user, get_db, route._optional_adapter):
            app.dependency_overrides.pop(dep, None)


@pytest.mark.parametrize("role", ["sales_rep", "viewer", "back_office", "finance_controller"])
def test_non_leaders_refused(role):
    with client(role=role) as (c, _):
        assert c.get("/api/leadership/goals").status_code == 403
        assert c.post("/api/leadership/what-if", json={"kind": "price_change", "percent_change": 5}).status_code == 403


def test_goal_lifecycle_and_tenant_isolation():
    db = FakeDB()
    with client(db=db) as (c, _):
        r = c.post("/api/leadership/goals", json={
            "title": "Cañita $50k", "goal_type": "sales_target", "metric": "net_sales",
            "target_value": "50000", "brands": ["Cañita"], "states": ["NJ"],
            "period_start": "2026-01-01", "deadline": "2026-12-31", "company_id": "evil"})
        assert r.status_code == 422          # extra field company_id refused
        r = c.post("/api/leadership/goals", json={
            "title": "Cañita $50k", "goal_type": "sales_target", "metric": "net_sales",
            "target_value": "50000", "brands": ["Cañita"], "states": ["NJ"],
            "period_start": "2026-01-01", "deadline": "2026-12-31"})
        assert r.status_code == 201 and r.json()["status"] == "active"
        gid = r.json()["id"]
        assert c.post(f"/api/leadership/goals/{gid}/blockers", json={"text": "Label approval"}).status_code == 200
        listed = c.get("/api/leadership/goals").json()["goals"]
        assert listed[0]["progress"]["actual"] == "0.00" and listed[0]["progress"]["open_blockers"] == 1
        assert c.post("/api/leadership/goals/related", json={"text": "Cañita stock low"}).json()["related"]
    with client(db=db, company="co-b") as (c, _):
        assert c.get("/api/leadership/goals").json()["goals"] == []
        assert c.patch(f"/api/leadership/goals/{gid}", json={"title": "x"}).status_code == 404


def test_watch_item_and_finding_review_flow():
    db = FakeDB()
    with client(db=db) as (c, _):
        r = c.post("/api/leadership/watch-items", json={"topic": "NJ RTD rules", "region": "NJ",
                                                        "feed_urls": ["https://www.example.gov/rss"]})
        assert r.status_code == 201
        wid = r.json()["id"]
        assert c.post("/api/leadership/watch-items", json={"topic": "x", "feed_urls": ["http://a.com"]}).status_code == 422
        assert c.get("/api/leadership/watch-items").json()["research_enabled"] is False
        db.tables["research_findings"] = [{"id": "f1", "company_id": CO, "watch_item_id": wid,
                                           "title": "t", "source_url": "https://www.example.gov/a",
                                           "verification_status": "unverified", "created_at": "2026-12-01"}]
        assert c.get("/api/leadership/research/findings?status=unverified").json()["findings"][0]["id"] == "f1"
        ok = c.post("/api/leadership/research/findings/f1/review", json={"decision": "confirmed"})
        assert ok.status_code == 200 and ok.json()["reviewed_by"] == "u1"
        again = c.post("/api/leadership/research/findings/f1/review", json={"decision": "rejected"})
        assert again.status_code == 422


def test_what_if_health_bottlenecks_and_report_preview():
    with client() as (c, _):
        r = c.post("/api/leadership/what-if", json={"kind": "price_change", "percent_change": "10"})
        assert r.status_code == 200
        body = r.json()
        assert body["products"][0]["new_margin_pct"] == "45.5" and body["actions_executed"] is False
        assert c.post("/api/leadership/what-if", json={"kind": "cost_component_change", "percent_change": 1,
                                                        "component": "nope"}).status_code == 422
        health = c.get("/api/leadership/health").json()
        assert health["cash"]["status"] == "not_connected" and health["sales"]["status"] == "unavailable"
        assert "ranked" in c.get("/api/leadership/bottlenecks").json()
        preview = c.post("/api/leadership/portfolio-report/preview").json()
        assert preview["delivery"] == "stored_in_app_only"
        assert c.get("/api/leadership/portfolio-report").json() == {"report": None}
    with client(adapter=None) as (c, _):
        assert c.post("/api/leadership/what-if", json={"kind": "price_change", "percent_change": 1}).status_code == 503
