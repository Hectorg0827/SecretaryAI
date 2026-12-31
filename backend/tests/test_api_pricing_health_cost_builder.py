"""Pricing health, cost creep and landed price builder endpoints + scheduler pieces."""
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.connectors.base import Invoice
from app.main import app
from app.scheduler.pricing_health import (
    COST_CREEP_SNAPSHOT, compute_pricing_health, pricing_briefing_section, store_pricing_health_report,
)
from pricing_ws_fakedb import FakeAdapter, FakeDB
from test_api_pricing_integrity import TODAY, tables as integrity_tables


def cost_tables():
    snaps, lines = [], []
    for tenant, factor in (("tenant-a", 1), ("tenant-b", 50)):
        for i, freight in enumerate(("2.00", "2.10", "2.20"), start=1):
            sid = f"{tenant}-s{i}"
            snaps.append({"id": sid, "company_id": tenant, "sku": "RUM", "shipment_ref": f"SH{i}",
                          "currency": "USD", "accepted_cases": "1000",
                          "cost_as_of": (TODAY - timedelta(days=200 - i * 50)).isoformat(),
                          "evidence_status": "reconciled", "created_at": str(i)})
            parts = {"product": "60", "international_freight": str(Decimal(freight) * factor), "insurance": "0.5",
                     "duty": "1.5", "customs_brokerage": "0.75", "port_fees": "0.25", "domestic_freight": "1",
                     "excise": "2", "other_taxes": "0"}
            lines += [{"company_id": tenant, "cost_snapshot_id": sid, "expense_line_ref": f"{sid}-{k}",
                       "component": k, "cost_per_case": v} for k, v in parts.items()]
    return {
        "pricing_cost_snapshots": snaps, "pricing_cost_lines": lines, "logistics_events": [],
        "pricing_sku_profiles": [{"company_id": "tenant-a", "sku": "RUM", "bottles_per_case": 12,
                                  "annual_volume_cases": "4000"}],
        "pricing_state_inputs": [
            {"company_id": "tenant-a", "state_code": "FL", "importer_margin_pct": "30",
             "state_excise_per_case": "6", "wholesaler_markup_pct": "25", "retailer_markup_pct": "33",
             "sales_tax_pct": None, "source_note": "Owner entry"},
            {"company_id": "tenant-b", "state_code": "TX", "importer_margin_pct": "10"},
        ],
    }


@pytest.fixture
def client():
    def build(*, role="owner", db=None, adapter=None):
        db = db or FakeDB({**integrity_tables(), **cost_tables()}, role=role)
        adapter = adapter or FakeAdapter(inventory=[{"qb_id": "1", "sku": "RUM", "product_name": "Rum"}], invoices=[])
        app.dependency_overrides[get_current_user] = lambda: {"sub": "user-1", "company_id": "tenant-a", "role": role}
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_adapter] = lambda: adapter
        return TestClient(app), db
    yield build
    for dep in (get_current_user, get_db, get_adapter):
        app.dependency_overrides.pop(dep, None)


def test_cost_creep_endpoint_uses_tenant_costs_and_company_volume(client):
    web, db = client()
    body = web.get("/api/insights/cost-creep").json()
    assert body["status"] == "analysis_only"
    alert = body["alerts"][0]
    assert alert["component"] == "freight" and alert["change_pct"] == "6.7"
    # 3 shipments: freight 3.00 -> 3.20 per case (incl. $1 domestic); x 4,000 company-supplied cases
    assert alert["yearly_impact"] == "800.00"
    assert body["sources"] == {"pricing_cost_snapshots": 3, "logistics_cost_events": 0}
    assert web.get("/api/insights/cost-creep?window=1").status_code == 422


def test_cost_creep_outage_is_503(client):
    web, _ = client(db=FakeDB(cost_tables(), fail_tables={"logistics_events"}))
    assert web.get("/api/insights/cost-creep").status_code == 503


def test_landed_and_ladder_use_company_rates_and_flag_missing_tax(client):
    web, _ = client()
    overview = web.get("/api/insights/landed-price-builder").json()
    rum = overview["items"][0]
    assert rum["landed_per_case"] == "68.2000" and rum["landed_per_bottle"] == "5.6833"
    ladder = web.get("/api/insights/landed-price-builder/ladder?sku=RUM&state=fl").json()
    steps = {s["step"]: s for s in ladder["steps"]}
    assert steps["importer_price"]["per_case"] == "97.43"
    assert steps["retail_shelf_price"]["status"] == "calculated"
    assert steps["retail_shelf_price_with_tax"]["status"] == "rate_needed"
    assert ladder["legal_rates_supplied_by_lion_bi"] is False
    # Tenant B's TX rates are invisible to tenant A.
    tx = web.get("/api/insights/landed-price-builder/ladder?sku=RUM&state=TX").json()
    assert tx["rates_supplied_by"] is None and "importer_margin_pct" in tx["inputs_missing"]
    assert web.get("/api/insights/landed-price-builder/ladder?sku=NOPE&state=FL").status_code == 404


def test_state_and_sku_inputs_are_owner_only_and_tenant_bound(client):
    web, db = client(role="pricing_billbacks")
    assert web.put("/api/insights/landed-price-builder/state-inputs/GA",
                   json={"wholesaler_markup_pct": "20"}).status_code == 403
    web, db = client()
    saved = web.put("/api/insights/landed-price-builder/state-inputs/ga",
                    json={"wholesaler_markup_pct": "20", "source_note": "From GA distributor agreement"})
    assert saved.status_code == 200
    row = db.tables["pricing_state_inputs"][-1]
    assert row["company_id"] == "tenant-a" and row["state_code"] == "GA" and row["retailer_markup_pct"] is None
    assert web.put("/api/insights/landed-price-builder/state-inputs/GA",
                   json={"wholesaler_markup_pct": 20.0}).status_code == 422
    assert web.put("/api/insights/landed-price-builder/sku-profiles/RUM",
                   json={"bottles_per_case": 6}).status_code == 200
    listed = web.get("/api/insights/landed-price-builder/state-inputs").json()
    assert {s["state_code"] for s in listed["states"]} == {"FL", "GA"}


def _invoice(day, amount, inv):
    return Invoice(id=inv, qb_id=inv, customer_id="c1", customer_name="Cust c1", date=day, due_date=None,
                   total=Decimal(amount), balance=Decimal("0"), status="Paid", sales_rep="Ana",
                   line_items=[{"item_id": "1", "quantity": Decimal("10"), "amount": Decimal(amount)}])


def test_health_endpoint_store_and_briefing(client):
    first_of_month = TODAY.replace(day=1)
    last_month_day = first_of_month - timedelta(days=5)
    adapter = FakeAdapter(inventory=[{"qb_id": "1", "sku": "RUM", "product_name": "Rum"}],
                          invoices=[_invoice(last_month_day, "900", "I1")])
    db = FakeDB({**integrity_tables(), **cost_tables()})
    web, _ = client(db=db, adapter=adapter)
    body = web.get("/api/insights/pricing-health").json()
    assert body["report_month"] == last_month_day.isoformat()[:7]
    assert body["giveaway_needing_action"] == "100.00" and body["stored"] is False
    assert len(body["trend"]) == 6
    assert web.get("/api/insights/pricing-health?month=2099-01").status_code == 422
    assert web.get("/api/insights/pricing-health/latest").json()["report"] is None

    import asyncio
    report = asyncio.run(compute_pricing_health(adapter, db, "tenant-a",
                                                report_month=last_month_day, today=TODAY))
    store_pricing_health_report(db, "tenant-a", report)
    assert db.tables["pricing_health_reports"][0]["report_month"].endswith("-01")
    latest = web.get("/api/insights/pricing-health/latest").json()
    assert latest["report"]["giveaway_needing_action"] == "100.00"

    db.tables["report_snapshots"] = [{"company_id": "tenant-a", "report_type": COST_CREEP_SNAPSHOT,
                                      "payload": {"alerts": [{"message": "Freight per case rose 6.7%."}]}}]
    db.table = _with_maybe_single(db.table)
    text = pricing_briefing_section(db, "tenant-a")
    assert "PRICING HEALTH" in text and "$100.00" in text and "Freight per case rose 6.7%." in text


def _with_maybe_single(table_fn):
    def table(name):
        query = table_fn(name)
        if name == "report_snapshots":
            from types import SimpleNamespace
            query.maybe_single = lambda: SimpleNamespace(
                execute=lambda: SimpleNamespace(data=(query.execute().data or [None])[0]))
        return query
    return table


def test_monthly_task_isolates_company_failures(monkeypatch):
    from tasks.pricing_health import run_company_pricing_health

    class Broken:
        def set_db(self, db):
            pass

        async def get_inventory_merged(self):
            raise RuntimeError("down")

    db = FakeDB(integrity_tables())
    assert run_company_pricing_health({"id": "tenant-a"}, db=db, adapter_factory=lambda c: Broken(),
                                      today=TODAY) == "failed"
    assert "pricing_health_reports" not in db.tables


def test_beat_schedule_registers_pricing_tasks():
    from celery_app import app as celery

    assert celery.conf.beat_schedule["pricing-health-monthly"]["task"] == "tasks.pricing_health.monthly_report_all"
    assert celery.conf.beat_schedule["pricing-cost-creep"]["task"] == "tasks.pricing_health.cost_creep_all"
