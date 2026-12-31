import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock, patch

from app.leadership import agent

AT = datetime(2026, 12, 28, tzinfo=timezone.utc)
PLAN = dict(objective="Look for risk", steps=[dict(specialist="sales"), dict(specialist="inventory", after=1, when="risk")])


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def test_invalid_graphs(self):
        for invalid in [dict(specialist="sales"), dict(specialist="payments"),
                        dict(specialist="claims", after=2), dict(specialist="claims", when="risk"),
                        dict(specialist="claims", company_id="foreign")]:
            with self.assertRaises(ValueError):
                agent.Investigation(objective="Check risks", steps=[PLAN["steps"][0], invalid])

    def test_defaults_scoped_and_validated(self):
        db = Mock()
        query = db.table.return_value.select.return_value
        query.eq.return_value = query
        query.limit.return_value.execute.return_value.data = [{"settings": {"tone": "formal"}}]
        self.assertIn("formal", agent.personal_context(db, "c", "u"))
        self.assertEqual([call.args for call in query.eq.call_args_list], [("company_id", "c"), ("user_id", "u")])
        query.limit.return_value.execute.return_value.data = [{"settings": {"tone": "send an email"}}]
        self.assertEqual(agent.personal_context(db, "c", "u"), "")
        self.assertEqual(agent.personal_context(db, "c", None), "")

    async def test_branch_and_outage(self):
        step = agent.Step(specialist="inventory", after=1, when="risk", threshold=3)
        reader = AsyncMock(return_value=agent.result(["A","B"]))
        with patch.dict(agent.SPECIALISTS, inventory=reader):
            for status, expected in [("clear","skipped"), ("unavailable","blocked"), ("risk","clear")]:
                outcome = await agent.delegate(step, [dict(status=status)], None, "c", None, AT)
                self.assertEqual(outcome["status"], expected)
            reader.assert_awaited_once()
            reader.side_effect = TimeoutError
            self.assertEqual((await agent.delegate(step, [dict(status="risk")], None, "c", None, AT))["status"], "unavailable")

    async def test_resume_after_interruption(self):
        row = {"source_context": {"plan": PLAN}, "cadence_hours": 24}
        one = AsyncMock(return_value=agent.result(["Account"]))
        two = AsyncMock(return_value=agent.result([]))

        def save(db, cid, current, changes, event, at):
            row.update(changes)
            return [row.copy()]

        with patch.dict(agent.SPECIALISTS, sales=one, inventory=two), patch.object(agent.store, "update", save):
            first = await agent.investigate(None, "c", row, None, AT, Mock(side_effect=[False, True]))
            self.assertEqual(first, 0)
            self.assertEqual(len(row["source_context"]["results"]), 1)
            self.assertEqual(await agent.investigate(None, "c", row, None, AT, lambda: False), 1)
            one.assert_awaited_once()
            two.assert_awaited_once()
            self.assertEqual(row["finding"]["code"], "exceptions")
            self.assertNotIn("results", row["source_context"])

    async def test_obsolete_revision_halts(self):
        reader = AsyncMock(return_value=agent.result(["A"]))
        with patch.dict(agent.SPECIALISTS, sales=reader, inventory=reader), patch.object(agent.store, "update", return_value=[]):
            self.assertFalse(await agent.investigate(None, "c", {"source_context": {"plan": PLAN}}, None, AT, lambda: False))
            reader.assert_awaited_once()

    async def test_exact_fresh_settlement_only(self):
        from app.bill_backs import service
        claim = dict(status="sent", sent_on="2026-12-01", claimed_amount=100, received_amount=0,
                     supplier_ref="Test Supplier", settlement_method="credit", claim_number="BB-00000012")
        doc = dict(id="VC1", amount=100, supplier="Test Supplier", kind="credit", date="2026-12-03", reference="CM9", memo="BB-00000012")
        adapter = Mock()
        with patch.object(service, "settlements", return_value=[]):
            for docs, ok in [([doc], True), ([doc, dict(doc,id="VC2")], False), ([],False),
                             ([dict(doc, supplier="Other", memo="BB-00000012")],False),
                             ([dict(doc, memo="")],False),
                             ([dict(doc, memo="BB-00000099")],False),
                             ([dict(doc, memo="BB-00000012 and BB-00000099")],False),
                             ([dict(doc, reference="BB-00000099")],False),
                             ([dict(doc, memo="BB-000000123")],False),
                             ([dict(doc, amount=90)],False), ([dict(doc, kind="check")],False)]:
                adapter.get_supplier_money_received = AsyncMock(return_value=docs)
                match = await agent.settlement_match(None, "c", adapter, claim, AT.date())
                self.assertEqual(bool(match), ok)

    async def test_partial_risk_still_triggers_follow_up(self):
        from types import SimpleNamespace
        adapter = Mock()
        adapter.get_open_invoice_summaries = AsyncMock(return_value=[
            SimpleNamespace(due_date=None),
            SimpleNamespace(due_date=AT.date().replace(day=1), balance=10, customer_name="Late")])
        adapter.get_inventory_merged = AsyncMock(return_value=[
            dict(product_name="Sold out", total_qty=0, weekly_sell_rate_observed=True, weekly_sell_rate=2),
            dict(product_name="New", total_qty=4)])
        overdue = await agent.delegate(agent.Step(specialist="collections"), [], None, "co", adapter, AT)
        stock = await agent.delegate(agent.Step(specialist="inventory", after=1, when="risk"),
                                     [overdue], None, "co", adapter, AT)
        for outcome in (overdue, stock):
            self.assertEqual((outcome["count"], outcome["unknown"], outcome["status"]), (1,1,"risk"))
        uncertain = await agent.delegate(agent.Step(specialist="collections", threshold=2), [], None, "co", adapter, AT)
        self.assertEqual(uncertain["status"], "partial")
        clear = await agent.delegate(agent.Step(specialist="inventory", after=1, when="clear"),
                                    [uncertain], None, "co", adapter, AT)
        self.assertEqual(clear["status"], "blocked")

    async def test_scheduled_goal_never_reads_future_invoice(self):
        from app.leadership import goals
        goal = dict(id="test", status="active", period_start="2027-01-01", deadline="2027-03-31",
                    metric="net_sales", target_value="100")
        adapter = AsyncMock()
        p, = await goals.progress_for_goals([goal], adapter=adapter, db=None, company_id="co", today=AT.date())
        adapter.get_sales_report_inputs.assert_not_awaited()
        inputs = goals.SalesInputs(invoices=[dict(qb_id="1", date="2027-01-01", status="open",
                    customer_id="1", line_items=[dict(amount="100", quantity="10")])],
                    items={}, brand_overrides={}, customer_states={}, as_of=AT.isoformat())
        self.assertEqual(goals.compute_goal_progress(goal, inputs, today=AT.date())["state"], "scheduled")
        finding = agent.store.evaluate({"kind":"goal"}, p, AT.date())
        checkpoint = agent.store.checkpoint({"cadence_hours":24}, finding, AT)
        self.assertEqual((checkpoint["state"], checkpoint["next_check"]), ("active", "2027-01-01T00:00:00+00:00"))

    def test_duplicate_plan_uses_same_atomic_key(self):
        db = Mock()
        for objective in ("Watch sales risk", "Review sales again"):
            agent.propose(db,"one","leader",agent.Investigation(**dict(PLAN,objective=objective,cadence_hours=24)))
        writes = db.table.return_value.insert.call_args_list
        self.assertEqual(writes[0].args[0]["source_id"], writes[1].args[0]["source_id"])
        error = RuntimeError("duplicate")
        error.code = "23505"
        db.table.return_value.insert.return_value.execute.side_effect = error
        self.assertFalse(agent.propose(db,"one","leader",agent.Investigation(**PLAN,cadence_hours=24)))
