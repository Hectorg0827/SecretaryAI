"""Bottleneck finder, business health at a glance and the monthly report."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.leadership import bottlenecks as bn
from app.leadership import health as h
from leadership_fakes import FakeDB

CO = "co-a"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def ago(days):
    return (NOW - timedelta(days=days)).isoformat()


def seeded():
    return FakeDB(
        drafts=[
            {"id": "d1", "company_id": CO, "action_type": "draft_purchase_order", "status": "pending", "created_at": ago(5)},
            {"id": "d2", "company_id": CO, "action_type": "draft_customer_email", "status": "pending", "created_at": ago(3)},
            {"id": "d3", "company_id": CO, "action_type": "draft_purchase_order", "status": "approved", "created_at": ago(30)},
            {"id": "dx", "company_id": "other", "action_type": "x", "status": "pending", "created_at": ago(90)},
        ],
        workflow_runs=[],
        purchasing_orders=[
            {"id": "p1", "company_id": CO, "po_number": "PO-1", "supplier_ref": "S", "status": "approved", "updated_at": ago(20)},
            {"id": "p2", "company_id": CO, "po_number": "PO-2", "supplier_ref": "S", "status": "approved", "updated_at": ago(2)},
            {"id": "p3", "company_id": CO, "po_number": "PO-3", "supplier_ref": "S", "status": "received", "updated_at": ago(60)},
        ],
        logistics_events=[
            {"company_id": CO, "shipment_id": "S1", "code": "departed", "recorded_at": ago(30)},
            {"company_id": CO, "shipment_id": "S2", "code": "departed", "recorded_at": ago(40)},
            {"company_id": CO, "shipment_id": "S2", "code": "delivered", "recorded_at": ago(35)},
        ],
        follow_up_notes=[
            {"id": "f1", "company_id": CO, "text": "Call Acme", "due_date": "2026-12-10", "done": False},
            {"id": "f2", "company_id": CO, "text": "Later", "due_date": "2026-12-30", "done": False},
        ],
    )


def test_bottlenecks_ranked_and_tenant_scoped():
    out = bn.find_bottlenecks(seeded(), CO, now=NOW)
    keys = [c["key"] for c in out["ranked"]]
    assert set(keys) == {"pending_approvals", "unanswered_drafts", "stalled_purchase_orders",
                         "stalled_shipments", "overdue_tasks"}
    assert keys[0] == "stalled_shipments"            # 30 days old dominates
    approvals = next(c for c in out["ranked"] if c["key"] == "pending_approvals")
    assert approvals["count"] == 1 and approvals["oldest_age_days"] == 5   # other tenant excluded
    po = next(c for c in out["ranked"] if c["key"] == "stalled_purchase_orders")
    assert [i["id"] for i in po["items"]] == ["p1"]
    ship = next(c for c in out["ranked"] if c["key"] == "stalled_shipments")
    assert [i["id"] for i in ship["items"]] == ["S1"]
    assert out["clear"] == ["workflows_waiting"] and out["unavailable"] == []
    assert "1." in bn.bottlenecks_text(out)


def test_bottleneck_source_outage_reported():
    db = seeded()
    db.fail_tables.add("purchasing_orders")
    out = bn.find_bottlenecks(db, CO, now=NOW)
    assert [u["key"] for u in out["unavailable"]] == ["stalled_purchase_orders"]
    assert "Could not check" in bn.bottlenecks_text(out)


def snapshot_row():
    return {"company_id": CO, "report_type": "dashboard_summary", "generated_at": ago(1),
            "payload": {"source_read_status": "completed", "source_quality": "partial",
                        "accounts": {"healthy": 5, "slowing": 1, "at_risk": 2, "dormant": 0, "unknown": 0, "total": 8},
                        "sales_30d": 12345.678, "inventory_alerts": [
                            {"stock_status": "out_of_stock"}, {"stock_status": "low"}],
                        "inventory_unassessed": 3}}


class Adapter:
    async def get_inventory_merged(self):
        return [{"qb_id": "1", "sku": "A", "product_name": "A", "unit_price": "100", "purchase_cost": "60"},
                {"qb_id": "2", "sku": "B", "product_name": "B", "unit_price": "50", "purchase_cost": None}]

    async def get_orders_last_n_days(self, days):
        return [{"status": "paid", "line_items": [{"item_id": "1", "quantity": 2}, {"item_id": "2", "quantity": 5}]}]

    async def get_all_customers(self):
        return [SimpleNamespace(balance="100.50"), SimpleNamespace(balance="-20"), SimpleNamespace(balance=None)]


async def test_business_health_figures_have_source_and_as_of(monkeypatch):
    db = seeded()
    db.tables["report_snapshots"] = [snapshot_row()]
    out = await h.business_health(db, Adapter(), CO, now=NOW)
    assert out["sales"]["sales_30d"] == "12345.68" and out["sales"]["as_of"]
    assert out["margin"]["gross_margin_pct"] == "40.0" and out["margin"]["products_used"] == 1
    assert out["receivables"]["open_receivables"] == "100.50"
    assert out["cash"]["status"] == "not_connected"
    assert out["stock"]["out_of_stock"] == 1 and out["accounts"]["at_risk"] == 2
    assert any("at risk" in r["risk"] for r in out["open_risks"])
    assert all(r["source"] and r["as_of"] for r in out["open_risks"])


async def test_business_health_without_snapshot_or_adapter_is_unavailable():
    out = await h.business_health(FakeDB(), None, CO, now=NOW)
    assert out["sales"]["status"] == "unavailable" and out["margin"]["status"] == "unavailable"
    assert out["receivables"]["status"] == "unavailable"


async def test_monthly_portfolio_report_built_and_stored():
    db = seeded()
    db.tables["report_snapshots"] = [snapshot_row()]
    db.tables["owner_goals"] = [{"id": "g1", "company_id": CO, "title": "Grow A", "status": "active",
                                 "metric": None, "target_value": None, "brands": [], "states": [],
                                 "blockers": [], "created_at": ago(10)}]
    db.tables["research_findings"] = []

    class A2(Adapter):
        async def get_sales_report_inputs(self, *, current, prior):
            return {"current_receipts": [], "current_credits": [], 
                    "current_invoices": [], "items": {}}

    report = await h.build_portfolio_report(db, A2(), {"id": CO, "name": "Lion Imports"}, now=NOW)
    assert report["delivery"] == "stored_in_app_only"
    assert "Lion Imports" in report["report_text"] and "Grow A" in report["report_text"]
    assert "Cash: not connected" in report["report_text"]
    h.store_portfolio_report(db, CO, report)
    assert h.read_portfolio_report(db, CO)["month"] == "December 2026"


async def test_the_report_made_on_the_first_is_named_after_the_month_that_ended():
    first = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
    report = await h.build_portfolio_report(seeded(), None, {"id": CO, "name": "Lion"}, now=first)
    assert report["month"] == "December 2026" and "December 2026" in report["email_subject"]


def test_weekly_report_includes_goal_progress_and_survives_outage():
    from tasks.weekly_report import _with_goal_progress

    db = FakeDB(owner_goals=[{"id": "g1", "company_id": CO, "title": "Sell 1k", "status": "active",
                              "metric": "net_sales", "target_value": "1000", "brands": [], "states": [],
                              "deadline": "2026-12-31", "blockers": [], "created_at": ago(3)}])

    class A2:
        async def get_sales_report_inputs(self, *, current, prior):
            return {"current_receipts": [], "current_credits": [], 
                    "current_invoices": [{"id": "i1", "customer_id": "c", "date": "2026-03-01",
                                          "status": "paid", "total": "250",
                                          "line_items": [{"item_id": "x", "amount": "250"}]}],
                    "items": {}}

        async def get_all_customers(self):
            return []

    text = _with_goal_progress("Sales...", db=db, company_id=CO, adapter=A2(), today=NOW.date())
    assert "Sell 1k" in text and "25.0% of 1000" in text
    db.fail_tables.add("owner_goals")
    assert "not available" in _with_goal_progress("S", db=db, company_id=CO, adapter=A2(), today=NOW.date())


def test_portfolio_task_stores_report_per_company():
    from tasks.leadership import run_company_portfolio_report

    db = seeded()
    out = run_company_portfolio_report({"id": CO, "name": "Lion"}, db=db,
                                       adapter_factory=lambda c: (_ for _ in ()).throw(RuntimeError()), now=NOW)
    assert out == {"status": "stored"}
    assert h.read_portfolio_report(db, CO)["health"]["margin"]["status"] == "unavailable"
