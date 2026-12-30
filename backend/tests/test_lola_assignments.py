import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from app.leadership import assignments as a


AT = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
ROW = dict(id="a", company_id="one", kind="invoice", source_id="33", state="active",
           source_context=dict(customer="c", day="2026-12-01"), due_on="2026-12-27",
           revision=1, history=[], cadence_hours=168)


def invoice(**overrides):
    return SimpleNamespace(**{**dict(customer_id="c", date="2026-12-01", qb_id="33", total=100,
                                     status="open", balance=50, due_date=AT.date().replace(day=27)), **overrides})


class Fake:
    def __init__(self):
        self.row = ROW.copy()

    def table(self, name):
        assert name == a.TABLE
        self.match = True
        self.changes = {}
        return self

    def select(self, *_):
        return self

    limit = select

    def eq(self, field, value):
        self.match &= self.row[field] == value
        return self

    def update(self, changes):
        self.changes = changes
        return self

    def execute(self):
        if self.match:
            self.row.update(self.changes)
        return SimpleNamespace(data=[self.row.copy()] if self.match else [])


class TestAssignments(unittest.TestCase):
    def test_invoice_evidence(self):
        for source in (None, invoice(customer_id="b"), invoice(status="void", balance=0), invoice(qb_id="44")):
            self.assertEqual(a.evaluate(ROW, source, AT.date())["code"], "review")
        self.assertEqual(a.evaluate(ROW, invoice(), AT.date())["code"], "overdue")
        result = a.evaluate(ROW, invoice(balance=0), AT.date())
        self.assertEqual(result["code"], "zero_balance")
        self.assertIsNone(a.checkpoint(ROW, result, AT)["next_check"])
        with self.assertRaises(ValueError):
            a.evaluate(ROW, invoice(balance="NaN"), AT.date())

    def test_claim(self):
        row = dict(ROW, kind="claim")
        source = dict(status="short_paid", claimed_amount=100, received_amount=90)
        self.assertEqual(a.evaluate(row, source, AT.date())["code"], "review")
        source.update(status="paid", received_amount=100)
        self.assertEqual(a.evaluate(row, source, AT.date())["code"], "reimbursed")

    def test_goals_and_quality(self):
        row = dict(ROW, kind="goal")
        p = dict(state="achieved", actual="101", target="100", metric="cases", quality=dict(lines_skipped=0))
        self.assertEqual(a.evaluate(row, p, AT.date())["code"], "achieved")
        p["quality"]["lines_skipped"] = 1
        self.assertTrue(a.evaluate(row, p, AT.date())["attention"])
        self.assertEqual(a.evaluate(row, {"state": "unavailable"}, AT.date())["code"], "unavailable")

    def test_due_boundary_and_recovery(self):
        p = dict(code="waiting", attention=False, deadline="2026-12-28")
        self.assertEqual(a.checkpoint(ROW, p, AT)["next_check"], "2026-12-29T00:00:00+00:00")
        p.update(code="unavailable", attention=True)
        self.assertEqual(a.checkpoint(ROW, p, AT)["next_check"], "2026-12-28T18:00:00+00:00")

    def test_pause_wins_over_stale_run(self):
        db = Fake()
        cmd = a.Control(action="pause", revision=1)
        with self.assertRaises(LookupError):
            a.control(db, "other", "u", "a", cmd)
        self.assertTrue(a.control(db, "one", "u", "a", cmd))
        self.assertFalse(a.update(db, "one", ROW, dict(state="verified"), {}, AT))
        self.assertFalse(a.control(db, "one", "u", "a", cmd))
        self.assertEqual(db.row["state"], "paused")
        self.assertTrue(a.control(db, "one", "u", "a", a.Control(action="resume", revision=2)))
        self.assertEqual(db.row["state"], "active")

    def test_replay_and_bounded_history(self):
        db = Fake()
        row = dict(ROW, history=[{}] * 30)
        self.assertTrue(a.update(db, "one", row, {}, {}, AT))
        self.assertFalse(a.update(db, "one", row, {}, {}, AT))
        self.assertEqual(len(db.row["history"]), 30)

    def test_forbid_scope_and_unbounded_cadence(self):
        for fields in (dict(company_id="other"), dict(cadence_hours=1), dict(title="fake")):
            with self.assertRaises(ValueError):
                a.Assignment(kind="invoice", source_id="1", **fields)

    def test_next_step(self):
        self.assertEqual(a.plan(ROW, dict(code="overdue")), "collect")
        self.assertEqual(a.plan(dict(ROW, kind="claim"), dict(code="overdue")), "supplier")
        self.assertEqual(a.plan(dict(ROW, kind="goal"), dict(code="behind", attention=True)), "recover")
        self.assertEqual(a.plan(ROW, dict(code="review")), "inspect")
        self.assertEqual(a.plan(ROW, dict(code="unavailable")), "retry")

    def test_event_scoping_and_pause(self):
        db = Fake()
        a.wake(db, "other", "invoice", "33")
        self.assertEqual(db.row["revision"], 1)
        a.wake(db, "one", "invoice", "33")
        self.assertEqual(db.row["history"][0]["action"], "changed")
        db.row.update(state="paused")
        a.wake(db, "one", "invoice", "33")
        self.assertEqual(db.row["revision"], 2)

    def test_monitor_modes(self):
        self.assertEqual(a.Assignment(kind="claim", source_id="1").mode, "recommend")
        with self.assertRaises(ValueError):
            a.Assignment(kind="claim", source_id="1", mode="send")

    def test_proposal_requires_confirmation(self):
        db = Fake()
        db.row.update(state="proposed", next_check=None)
        a.wake(db, "one", "invoice", "33")
        self.assertIsNone(db.row["next_check"])
        for action in ("resume", "check"):
            self.assertFalse(a.control(db, "one", "u", "a", a.Control(action=action, revision=1)))
        self.assertTrue(a.control(db, "one", "u", "a", a.Control(action="confirm", revision=1)))
        self.assertEqual(db.row["state"], "active")
        self.assertTrue(db.row["next_check"])

    def test_invoice_due_date_and_explicit_promise(self):
        newer = invoice(due_date=AT.date().replace(year=2027, month=1, day=15))
        actual = a.evaluate(ROW, newer, AT.date())
        self.assertEqual((actual["code"], actual["deadline"]), ("waiting", "2027-01-15"))
        promised = dict(ROW, source_context=dict(ROW["source_context"], promised_on="2026-12-27"))
        self.assertEqual(a.evaluate(promised, newer, AT.date())["code"], "overdue")
        self.assertEqual(a.evaluate(ROW, invoice(due_date=None), AT.date())["code"], "review")

    def test_open_monitors_paginate_independently_of_archive(self):
        from unittest.mock import Mock
        db = Mock()
        query = db.table.return_value.select.return_value.eq.return_value
        ordered = query.in_.return_value.order.return_value.order.return_value
        ordered.range.return_value.execute.side_effect = [
            SimpleNamespace(data=[{"state":"active"}] * 200),
            SimpleNamespace(data=[{"state":"paused"}])]
        ordered.limit.return_value.execute.return_value.data = [{"state":"closed"}] * 500
        rows = a.rows(db, "one")
        self.assertEqual(len(rows), 701)
        self.assertEqual(rows[200]["state"], "paused")
        self.assertEqual(query.in_.call_args_list[0].args[1], ["proposed", "active", "paused"])
