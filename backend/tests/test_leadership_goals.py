"""Owner goals: validation, tenant-scoped storage and progress from sales data."""
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.connectors.base import Invoice
from app.leadership import goals as g
from leadership_fakes import FakeDB

CO, OTHER = "co-a", "co-b"
TODAY = date(2026, 6, 30)


def inv(inv_id, customer, day, lines, status="paid"):
    return Invoice(id=inv_id, qb_id=inv_id, customer_id=customer, customer_name=customer,
                   date=day, due_date=None, total=sum((x["amount"] for x in lines), Decimal("0")), balance=Decimal("0"),
                   status=status, line_items=lines)


def line(item_id, qty, amount):
    return {"item_id": item_id, "quantity": Decimal(str(qty)), "amount": Decimal(str(amount))}


ITEMS = {"A": {"name": "Cañita 750", "brand": "Cañita"}, "B": {"name": "Other", "brand": None}}


def inputs(invoices, overrides=None, states=None):
    return g.SalesInputs(invoices=invoices, items=ITEMS, brand_overrides=overrides or {},
                         customer_states=states or {"C1": "NJ", "C2": "NY", "C3": None},
                         as_of="2026-06-30T00:00:00+00:00")


def goal(**kw):
    base = {"id": "g1", "title": "Cañita NJ", "status": "active", "metric": "net_sales",
            "target_value": "1000.00", "brands": ["Cañita"], "states": ["NJ"],
            "period_start": "2026-01-01", "deadline": "2026-12-31", "blockers": []}
    base.update(kw)
    return base


def test_create_requires_metric_for_sales_target_and_valid_states():
    with pytest.raises(ValidationError):
        g.GoalCreate(title="x", goal_type="sales_target")
    with pytest.raises(ValidationError):
        g.GoalCreate(title="x", states=["New Jersey"])
    with pytest.raises(ValidationError):
        g.GoalCreate(title="x", metric="net_sales", target_value=Decimal("10"),
                     period_start=date(2026, 5, 1), deadline=date(2026, 1, 1))
    ok = g.GoalCreate(title=" Launch ", goal_type="launch", brands=["Cañita", "cañita"], states=["nj"])
    assert ok.title == "Launch" and ok.brands == ["Cañita"] and ok.states == ["NJ"]


def test_storage_is_tenant_scoped_and_chat_goals_start_proposed():
    db = FakeDB()
    body = g.GoalCreate(title="Sell", metric="net_sales", target_value=Decimal("500.10"))
    proposed = g.create_goal(db, CO, "u1", body, created_via="chat")
    assert proposed["status"] == "proposed" and proposed["confirmed_at"] is None
    assert proposed["target_value"] == "500.10"
    g.create_goal(db, OTHER, "u9", body, confirm=True)
    assert [x["id"] for x in g.list_goals(db, CO)] == [proposed["id"]]
    with pytest.raises(g.GoalNotFound):
        g.get_goal(db, OTHER, proposed["id"])
    with pytest.raises(ValueError):
        g.update_goal(db, CO, proposed["id"], g.GoalUpdate(status="achieved"))
    active = g.confirm_goal(db, CO, proposed["id"], "u1")
    assert active["status"] == "active" and active["confirmed_by"] == "u1"
    with pytest.raises(ValueError):
        g.confirm_goal(db, CO, proposed["id"], "u1")
    with_blocker = g.add_blocker(db, CO, proposed["id"], "Waiting on NJ label approval", "u1")
    assert with_blocker["blockers"][0]["resolved"] is False
    resolved = g.resolve_blocker(db, CO, proposed["id"], 0)
    assert resolved["blockers"][0]["resolved"] is True


def test_store_outage_is_an_error_not_empty():
    db = FakeDB()
    db.fail_tables.add("owner_goals")
    with pytest.raises(g.GoalStoreUnavailable):
        g.list_goals(db, CO)


def test_progress_filters_brand_and_state_with_exact_decimal():
    data = inputs([
        inv("1", "C1", date(2026, 2, 1), [line("A", 2, "100.105"), line("B", 1, 50)]),
        inv("2", "C2", date(2026, 3, 1), [line("A", 1, 999)]),          # NY: excluded
        inv("3", "C3", date(2026, 3, 1), [line("A", 1, 999)]),          # no state: counted
        inv("4", "C1", date(2026, 4, 1), [line("A", 1, "0.10")], status="void"),
        inv("1", "C1", date(2026, 2, 1), [line("A", 2, "100.105")]),    # duplicate id
        inv("5", "C1", date(2025, 12, 31), [line("A", 1, 77)]),         # before window
    ])
    p = g.compute_goal_progress(goal(), data, today=TODAY)
    assert p["actual"] == "100.11"          # 100.105 half-up, B excluded by brand
    assert p["cases"] == "2"
    assert p["percent_complete"] == "10.0"
    assert p["quality"]["customers_without_state"] == 1
    assert p["first_sale_date"] == "2026-02-01"
    assert p["state"] == "behind"           # ~49.6% of the year elapsed
    assert p["source"] == "quickbooks" and p["as_of"]


def test_progress_brand_override_and_states():
    data = inputs([inv("1", "C1", date(2026, 2, 1), [line("B", 3, 1200)])], overrides={"B": "Cañita"})
    p = g.compute_goal_progress(goal(metric="cases", target_value="3"), data, today=TODAY)
    assert p["state"] == "achieved"
    missed = g.compute_goal_progress(goal(deadline="2026-03-01"), inputs([]), today=TODAY)
    assert missed["state"] == "missed" and missed["actual"] == "0.00"


def test_launch_goal_reports_first_sale_and_outage_is_unavailable():
    launch = goal(metric=None, target_value=None, goal_type="launch")
    p = g.compute_goal_progress(launch, inputs([]), today=TODAY)
    assert p["state"] == "no_sales_yet" and p["percent_complete"] is None
    p2 = g.compute_goal_progress(
        launch, inputs([inv("1", "C1", date(2026, 5, 2), [line("A", 1, 5)])]), today=TODAY)
    assert p2["state"] == "first_sale_recorded" and p2["first_sale_date"] == "2026-05-02"
    assert g.compute_goal_progress(launch, None, today=TODAY)["state"] == "unavailable"


async def test_progress_for_goals_reads_once_and_marks_outage():
    class Adapter:
        calls = 0

        async def get_sales_report_inputs(self, *, current, prior):
            Adapter.calls += 1
            return {"current_receipts": [], "current_credits": [], 
                    "current_invoices": [inv("1", "C1", date(2026, 2, 1), [line("A", 1, 10)])],
                    "items": ITEMS}

        async def get_all_customers(self):
            from types import SimpleNamespace
            return [SimpleNamespace(qb_id="C1", id="C1", state="NJ")]

    db = FakeDB(product_brand_overrides=[{"company_id": OTHER, "item_id": "A", "brand": "X"}])
    out = await g.progress_for_goals([goal(), goal(id="g2")], adapter=Adapter(), db=db,
                                     company_id=CO, today=TODAY)
    assert Adapter.calls == 1 and [p["actual"] for p in out] == ["10.00", "10.00"]

    class Broken:
        async def get_sales_report_inputs(self, **_):
            raise RuntimeError("qb down")

    out = await g.progress_for_goals([goal()], adapter=Broken(), db=db, company_id=CO, today=TODAY)
    assert out[0]["state"] == "unavailable"


def test_alert_tagging_and_report_text():
    goals = [goal(), goal(id="g3", title="Archived", status="archived", brands=["Malta"])]
    assert g.related_goals("Cañita 750 is low on stock", goals)[0]["goal_id"] == "g1"
    assert g.related_goals("Malta low", goals) == []
    assert g.related_goals("Shipment to NJ delayed", goals)[0]["goal_id"] == "g1"
    tagged = g.tag_lines_with_goals(["Cañita low", "Rum fine"], goals)
    assert "Related goal: Cañita NJ" in tagged[0] and tagged[1] == "Rum fine"
    progress = [g.compute_goal_progress(goal(), inputs([]), today=TODAY)]
    text = g.goals_progress_text(goals, progress)
    assert "Cañita NJ" in text and "Archived" not in text


async def test_goal_window_older_than_read_limit_is_not_understated():
    class Adapter:
        seen = None

        async def get_sales_report_inputs(self, *, current, prior):
            Adapter.seen = current
            return {"current_receipts": [], "current_credits": [], 
                    "current_invoices": [inv("1", "C1", date(2025, 2, 1), [line("A", 1, 10)])], "items": ITEMS}

        async def get_all_customers(self):
            return []

    old = goal(id="old", period_start="2020-01-01", deadline="2026-12-31", brands=[], states=[])
    recent = goal(id="new", period_start="2025-01-01", deadline="2026-12-31", brands=[], states=[])
    out = await g.progress_for_goals([old, recent], adapter=Adapter(), db=FakeDB(), company_id=CO, today=TODAY)
    assert Adapter.seen[0] == date(2024, 1, 1)
    by_id = {p["goal_id"]: p for p in out}
    assert by_id["old"]["state"] == "unavailable" and "percent_complete" not in by_id["old"]
    assert "2024-01-01" in by_id["old"]["explanation"]
    assert by_id["new"]["actual"] == "10.00"


def test_a_company_goal_is_net_of_credits_and_a_brand_goal_of_its_own_returns():
    from app.intelligence.net_sales import detailed_sales

    invoice = inv("1", "C1", date(2026, 2, 1), [line("A", 10, 100), line("B", 5, 50)])
    invoice.total = Decimal("140")  # a 10.00 discount on the whole invoice
    sales = detailed_sales([invoice], [], [
        {"id": "9", "txn_date": "2026-01-15", "customer_id": "C1", "total": "20", "line_items": [line("A", 2, 20)]}])
    company = g.compute_goal_progress(goal(brands=[], states=[]), inputs(sales), today=TODAY)
    assert (company["actual"], company["cases"]) == ("120.00", "13")
    assert company["quality"]["invoices_used"] == 1
    assert company["first_sale_date"] == "2026-02-01"  # the credit is not a first sale
    brand = g.compute_goal_progress(goal(), inputs(sales), today=TODAY)
    assert (brand["actual"], brand["cases"]) == ("80.00", "8")
