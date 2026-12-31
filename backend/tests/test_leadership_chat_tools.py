"""Lola leadership tools: RBAC, proposals stay proposed, read-only calculations."""
from app.ai.veteran_intelligence import VeteranToolRuntime
from app.leadership import chat_tools as ct
from leadership_fakes import FakeDB

CO = "co-a"


class Adapter:
    async def get_inventory_merged(self):
        return [{"qb_id": "1", "sku": "A", "product_name": "Cañita", "unit_price": "100", "purchase_cost": "60"}]

    async def get_orders_last_n_days(self, days):
        return []

    async def get_all_customers(self):
        return []

    async def get_sales_report_inputs(self, *, current, prior):
        return {"current_receipts": [], "current_credits": [], 
                    "current_invoices": [], "items": {}}


def runtime(role="owner", db=None):
    return VeteranToolRuntime(user={"sub": "u1", "company_id": CO, "role": role},
                              adapter=Adapter(), db=db if db is not None else FakeDB())


def test_tools_offered_only_to_leaders():
    names = runtime().authorized_tool_names()
    assert set(ct.TOOL_SCHEMAS) <= set(names)
    assert {s["name"] for s in runtime().tool_schemas()} >= set(ct.TOOL_SCHEMAS)
    for role in ("sales_rep", "finance_controller", "viewer"):
        assert not set(ct.TOOL_SCHEMAS) & set(runtime(role).authorized_tool_names())


async def test_sales_rep_cannot_call_leadership_tool():
    out = await runtime("sales_rep").execute("propose_company_goal", {"title": "x"})
    assert out.startswith("[ACCESS DENIED]")


async def test_goal_and_watch_proposals_stay_proposed():
    db = FakeDB()
    rt = runtime(db=db)
    out = await rt.execute("propose_company_goal", {
        "title": "Launch Cañita in NJ", "goal_type": "launch", "deadline": "2027-04-30",
        "brands": ["Cañita"], "states": ["NJ"], "company_id": "evil"})
    assert "PROPOSED" in out
    row = db.tables["owner_goals"][0]
    assert row["status"] == "proposed" and row["company_id"] == CO and row["created_via"] == "chat"
    bad = await rt.execute("propose_company_goal", {"title": "x", "goal_type": "sales_target"})
    assert "not saved" in bad and len(db.tables["owner_goals"]) == 1
    out = await rt.execute("propose_watch_item", {"topic": "NJ rules for RTDs", "region": "NJ",
                                                   "product_type": "RTD", "frequency": "weekly"})
    assert "PROPOSED" in out and db.tables["watch_items"][0]["status"] == "proposed"
    review = await rt.execute("review_company_goals", {})
    assert "awaiting owner confirmation" in review


async def test_read_only_tools():
    rt = runtime(db=FakeDB(drafts=[], workflow_runs=[], purchasing_orders=[], logistics_events=[],
                           follow_up_notes=[]))
    out = await rt.execute("run_what_if_scenario", {"kind": "price_change", "percent_change": "10"})
    assert "Selling price +10%" in out and "45.5%" in out
    bad = await rt.execute("run_what_if_scenario", {"kind": "price_change", "percent_change": "-99"})
    assert "not run" in bad
    assert "No work is piling up" in await rt.execute("find_work_bottlenecks", {})
    health = await rt.execute("business_health_at_a_glance", {})
    assert "cash: not connected" in health
