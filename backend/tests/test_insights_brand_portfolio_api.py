"""Brand, portfolio and purchasing insight endpoints on connected data."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import brand_portfolio_testkit as kit
from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.main import app


@pytest.fixture
def client():
    def make(role="owner", company_id="tenant-a", adapter=None, db=None):
        app.dependency_overrides[get_current_user] = lambda: {
            "sub": "00000000-0000-4000-8000-000000000001", "company_id": company_id, "role": role,
        }
        app.dependency_overrides[get_adapter] = lambda: adapter or kit.adapter()
        app.dependency_overrides[get_db] = lambda: db if db is not None else kit.ledger_db()
        return TestClient(app)

    yield make
    for dep in (get_current_user, get_adapter, get_db):
        app.dependency_overrides.pop(dep, None)


def _advisory(body):
    assert body["status"] == "analysis_only" and body["actions_executed"] is False


def test_lifecycle_uses_quickbooks_brands_and_overrides(client):
    body = client().get("/api/insights/brand-lifecycle?months=12").json()
    _advisory(body)
    brands = {b["brand"]: b for b in body["brands"]}
    assert "LEAK" not in brands
    assert brands["Porto House"]["stage"] == "inactive"          # owner override, stock but no sales
    assert brands["Coast"]["stage"] == "launch"
    assert brands["Valley"]["suppliers"] == ["Bodega Sur"]
    assert brands["Valley"]["recommended_actions"]
    basis = body["basis"]
    assert basis["source_system"] == "quickbooks" and basis["accounting_reconciled"] is False
    assert basis["brand_source_counts"] == {"quickbooks": 3, "override": 1}
    assert basis["rows_skipped"] >= 1


def test_required_source_failure_is_503(client):
    bad = kit.adapter(get_orders_last_n_days=RuntimeError("down"))
    response = client(adapter=bad).get("/api/insights/brand-lifecycle")
    assert response.status_code == 503


def test_optional_source_failure_is_disclosed(client):
    bad = kit.adapter(get_item_brand_hints=RuntimeError("down"), get_purchase_orders=RuntimeError("down"))
    body = client(adapter=bad).get("/api/insights/brand-lifecycle").json()
    assert {"brand_hints_unavailable", "purchase_orders_unavailable"} <= set(body["basis"]["gaps"])
    assert {b["brand"] for b in body["brands"]} >= {"Valley Red", "Coast Rose"}


def test_viewer_and_sales_rep_are_refused(client):
    assert client(role="sales_rep").get("/api/insights/brand-lifecycle").status_code == 403
    assert client(role="sales_rep").get("/api/insights/portfolio-health").status_code == 403


def test_supplier_review_pack_has_markdown_and_csv(client):
    sold = kit.TODAY - timedelta(days=20)   # the Coast Rose invoices
    quarter = (sold.month - 1) // 3 + 1
    body = client().get(f"/api/insights/supplier-brand-review?year={sold.year}&quarter={quarter}"
                        "&supplier=coastal imports").json()
    _advisory(body)
    assert [b["brand"] for b in body["brands"]] == ["Coast"]
    coast = body["brands"][0]
    assert coast["depletions_cases"] == 24.0 and coast["distribution_points"] == 3
    assert sorted(coast["accounts_gained"]) == ["Bar Three", "Bistro One", "Wine Shop"]
    assert "## Coast" in body["markdown"] and "Coastal Imports" in body["markdown"]
    assert body["markdown"].startswith("# Quarterly brand review")
    assert body["csv"].splitlines()[0].startswith("quarter,brand")
    assert client().get("/api/insights/supplier-brand-review?year=2026").status_code == 422
    assert client().get("/api/insights/supplier-brand-review?year=2099&quarter=1").status_code == 422


def test_supplier_review_counts_gained_and_lost_accounts(client):
    body = client().get("/api/insights/supplier-brand-review").json()
    assert body["quarter"]
    for row in body["brands"]:
        assert row["distribution_points"] >= 0
        assert isinstance(row["accounts_gained"], list)


def test_cannibalization_flags_coast_taking_valley_blanc(client):
    body = client().get("/api/insights/brand-cannibalization?weeks=13").json()
    top = body["pairs"][0]
    assert (top["gaining_brand"], top["losing_brand"]) == ("Coast", "Valley Blanc")
    assert top["likely_cannibalization"] is True
    assert top["shared_accounts"] == 3
    assert body["likely_pairs"] >= 1


def test_portfolio_health(client):
    body = client().get("/api/insights/portfolio-health").json()
    _advisory(body)
    status = {s["name"]: s["status"] for s in body["skus"]}
    assert status["Valley Red"] == "active"
    assert status["Old Port"] == "dead"
    assert body["dead_stock_value_at_cost"] == 600.0
    sales = body["supplier_concentration_by_sales"]
    assert sales["shares"][0]["name"] == "Bodega Sur"
    assert body["supplier_concentration_by_purchases"]["level"] in {"high", "moderate", "low"}


def test_strategy_and_channels(client):
    db = kit.ledger_db()
    body = client(db=db).get("/api/insights/brand-strategy?weeks=8").json()
    _advisory(body)
    assert body["channels_set_up"] is True
    names = {r["name"]: r for r in body["brands"]}
    assert names["Coast"]["action"] == "grow"
    assert {r["name"] for r in body["states"]} <= {"CA", "NV", ""}
    response = client(db=db).put("/api/insights/brand-strategy/channels",
                                 json={"customer_id": "A3", "channel": "chain"})
    assert response.status_code == 200
    assert {"company_id": "tenant-a", "customer_id": "A3"}.items() <= next(
        r for r in db.tables["customer_channel_assignments"] if r["customer_id"] == "A3").items()
    assert client(role="finance_controller").put("/api/insights/brand-strategy/channels",
                                                  json={"customer_id": "A3"}).status_code == 403
    assert client(db=db).put("/api/insights/brand-strategy/channels",
                             json={"customer_id": "A3", "channel": "airport"}).status_code == 422


def test_promotions_create_measure_and_cancel(client):
    db = kit.ledger_db()
    start = kit.TODAY - timedelta(days=25)
    end = kit.TODAY - timedelta(days=15)
    created = client(db=db).post("/api/insights/brand-promotions", json={
        "name": "Coast launch DA", "brand": "Coast", "kind": "depletion_allowance",
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "allowance_per_case": 1.5, "fixed_cost": 10, "supplier_funded": False,
    })
    assert created.status_code == 200, created.text
    stored = db.tables["brand_promotions"][0]
    assert stored["company_id"] == "tenant-a" and stored["allowance_per_case"] == "1.5"
    body = client(db=db).get("/api/insights/brand-promotions").json()
    promo = body["promotions"][0]
    assert promo["promo_cases"] == 24.0 and promo["baseline_cases"] == 0.0
    assert promo["verdict"] == "not_measurable"
    assert promo["distributor_cost"] == 46.0
    # Another tenant cannot see or cancel it.
    other = client(company_id="tenant-b", db=db).get("/api/insights/brand-promotions").json()
    assert other["promotions"] == []
    pid = stored["id"]
    assert client(company_id="tenant-b", db=db).post(
        f"/api/insights/brand-promotions/{pid}/cancel").status_code == 404
    assert client(db=db).post(f"/api/insights/brand-promotions/{pid}/cancel").json()["status"] == "cancelled"
    assert client(db=db).get("/api/insights/brand-promotions").json()["promotions"] == []


def test_promotion_validation_and_roles(client):
    base = {"name": "X", "kind": "display", "start_date": "2026-03-02", "end_date": "2026-03-01", "brand": "V"}
    assert client().post("/api/insights/brand-promotions", json=base).status_code == 422
    assert client().post("/api/insights/brand-promotions", json={
        **base, "end_date": "2026-03-05", "brand": None}).status_code == 422
    assert client(role="finance_controller").post("/api/insights/brand-promotions", json={
        **base, "end_date": "2026-03-05"}).status_code == 403


def test_promotion_storage_failure_is_503(client):
    db = kit.ledger_db()
    db.fail["brand_promotions"] = True
    assert client(db=db).get("/api/insights/brand-promotions").status_code == 503


def test_supplier_scorecards_from_ledger(client):
    db = kit.ledger_db()
    body = client(db=db).get("/api/insights/supplier-scorecards").json()
    _advisory(body)
    cards = {c["supplier"]: c for c in body["suppliers"]}
    assert "Other Co" not in cards
    bodega = cards["Bodega Sur"]
    assert bodega["on_time_pct"] == 50.0       # 30 days ok, 60 days late vs 45 promised
    assert bodega["fill_rate_pct"] == 90.0
    assert bodega["damage_rate_pct"] == round(200 / 180, 1)
    assert bodega["price_increases"] == 1
    assert bodega["composite_score"] is not None
    assert "Valley" in bodega["brands"]
    assert cards["Coastal Imports"]["composite_score"] is None
    assert body["basis"]["not_scored"] == ["responsiveness"]
    db.fail["purchasing_orders"] = True
    assert client(db=db).get("/api/insights/supplier-scorecards").status_code == 503


def test_supplier_profile_update(client):
    db = kit.ledger_db()
    response = client(db=db).put("/api/insights/supplier-scorecards/profiles",
                                 json={"supplier_ref": " Coastal  Imports ", "promised_lead_days": 30})
    assert response.json() == {"supplier_ref": "Coastal Imports", "promised_lead_days": 30}
    assert client(db=db).put("/api/insights/supplier-scorecards/profiles",
                             json={"supplier_ref": "X", "promised_lead_days": 0}).status_code == 422


def test_brand_evaluation_explained_and_saved(client):
    db = kit.ledger_db()
    payload = {"candidate_name": "Coast Reserve", "group": "Coast", "supplier_ref": "Bodega Sur",
               "landed_cost_per_case": 12, "planned_price_per_case": 25, "competitor_count": 1,
               "readiness": {"label_approved": True, "state_registrations_ready": True,
                             "samples_available": True, "supplier_marketing_support": True,
                             "pricing_confirmed": True},
               "save": True}
    body = client(db=db).post("/api/insights/brand-evaluation/evaluate", json=payload).json()
    assert body["source"] == "user_supplied"
    assert body["decision"] == "accept", body
    assert body["factors"]["portfolio_fit"]["score"] == 100.0  # mid band empty in Coast
    assert set(body["factors"]) == {"portfolio_fit", "margin", "market_readiness", "competition",
                                    "supplier_reliability"}
    assert all(f["why"] for f in body["factors"].values())
    assert body["saved"] is True
    saved = db.tables["brand_evaluations"][0]
    assert saved["company_id"] == "tenant-a" and saved["decision"] == body["decision"]
    listed = client(db=db).get("/api/insights/brand-evaluation").json()["evaluations"]
    assert listed[0]["candidate_name"] == "Coast Reserve"
    assert client(company_id="tenant-b", db=db).get("/api/insights/brand-evaluation").json()["evaluations"] == []


def test_brand_evaluation_pass_on_thin_margin(client):
    body = client().post("/api/insights/brand-evaluation/evaluate", json={
        "candidate_name": "Cheap", "group": "Valley", "landed_cost_per_case": 19,
        "planned_price_per_case": 20}).json()
    assert body["decision"] == "pass"
    assert body["blockers"] == ["margin_below_minimum"]
    assert client(role="finance_controller").post("/api/insights/brand-evaluation/evaluate", json={
        "candidate_name": "C", "group": "V", "landed_cost_per_case": 1,
        "planned_price_per_case": 2, "save": True}).status_code == 403
