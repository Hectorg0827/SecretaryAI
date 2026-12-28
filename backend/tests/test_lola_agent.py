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
        doc = dict(id="VC1", amount=100, supplier="Test Supplier", kind="credit", date="2026-12-03", reference="CM9")
        adapter = Mock()
        with patch.object(service, "settlements", return_value=[]):
            for docs, ok in [([doc], True), ([doc, dict(doc,id="VC2")], False), ([],False),
                             ([dict(doc, supplier="Other", memo="BB-00000012")],False),
                             ([dict(doc, amount=90)],False), ([dict(doc, kind="check")],False)]:
                adapter.get_supplier_money_received = AsyncMock(return_value=docs)
                match = await agent.settlement_match(None, "c", adapter, claim, AT.date())
                self.assertEqual(bool(match), ok)
