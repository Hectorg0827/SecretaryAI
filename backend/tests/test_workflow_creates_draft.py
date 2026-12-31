"""Automatic workflows must leave a real draft waiting for a person."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.actions.outbound_email import SENDABLE_ACTION_TYPES, missing_send_fields
from app.workflows import auto_drafts
from app.workflows.auto_drafts import AutoDrafter, close_reviewed_runs
from lola_alert_fakes import FakeDB

COMPANY = {"id": "co-1", "name": "Synthetic Imports", "preferred_language": "en"}


def _event(event_id, event_type, data, **extra):
    return {"id": event_id, "company_id": "co-1", "event_type": event_type, "is_read": False,
            "is_dismissed": False, "action_data": data, "entity_id": "e",
            "created_at": datetime.now(timezone.utc).isoformat(), **extra}


LOW = _event("ev-low", "low_stock", {"item_id": "i-1", "product_name": "Test Gin"})
QUIET = _event("ev-quiet", "dormant_account", {"customer_id": "c-1", "account_name": "Test Bar"})
LATE = _event("ev-late", "overdue_invoice",
              {"account_name": "Test Bar", "invoice_id": "inv-1", "balance": 999.0})


class Adapter:
    calls = 0

    def finance_source_system(self):
        return "quickbooks"

    async def get_all_customers(self):
        Adapter.calls += 1
        return [{"qb_id": "c-1", "name": "Test Bar", "email": "bar@example.test"}]


def _invoice(inv_id, balance):
    today = date.today()
    return {"qb_id": inv_id, "customer_id": "c-1", "date": today - timedelta(days=90),
            "due_date": today - timedelta(days=60), "total": Decimal(balance),
            "balance": Decimal(balance), "status": "open", "currency": "USD"}


@pytest.fixture(autouse=True)
def _allowed(monkeypatch):
    async def evaluate(self, proposal):
        return SimpleNamespace(effect="allow")

    monkeypatch.setattr("app.domain.policy.PolicyEngine.evaluate", evaluate)
    monkeypatch.setattr("app.workflows.engine.WorkflowEngine._ensure_running", lambda *a: None)
    monkeypatch.setattr(auto_drafts, "get_settings",
                        lambda: SimpleNamespace(finance_collection_reminder_drafts_enabled=True))
    Adapter.calls = 0


def _db(*events, **tables):
    db = FakeDB(feed_events=events, **tables)
    original = db.table

    def table(name):
        query = original(name)
        insert = query.insert

        def checked(row):
            # The live drafts table has no workflow column.
            assert not (name == "drafts" and "workflow_run_id" in row)
            if name == "workflow_runs":
                row = {"started_at": datetime.now(timezone.utc).isoformat(), **row}
            return insert(row)

        query.insert = checked
        return query

    db.table = table
    return db


def _run(db, company=COMPANY):
    return asyncio.run(AutoDrafter(db, company, lambda _c: Adapter()).run())


def test_low_stock_leaves_an_order_draft_without_inventing_a_quantity():
    db = _db(LOW)
    assert _run(db) == 1
    draft, run = db.tables["drafts"][0], db.tables["workflow_runs"][0]
    assert (draft["action_type"], draft["status"], draft["created_by"]) == ("purchase_order", "pending", "ai")
    assert draft["content"]["qty"] is None
    assert missing_send_fields("purchase_order", draft["content"]) == ["to", "qty"]
    assert (run["status"], run["awaiting_entity_id"]) == ("awaiting_approval", draft["id"])


def test_dormant_customer_gets_a_check_in_addressed_from_the_customer_record():
    db = _db(QUIET, accounts=[{"company_id": "co-1", "qb_customer_id": "c-1", "email": "bar@example.test"},
                              {"company_id": "other", "qb_customer_id": "c-1", "email": "leak@example.test"}])
    assert _run(db) == 1
    draft = db.tables["drafts"][0]
    assert draft["action_type"] in SENDABLE_ACTION_TYPES
    assert missing_send_fields(draft["action_type"], draft["content"]) == []
    assert draft["content"]["to"] == "bar@example.test"
    assert "Test Bar" in draft["content"]["body"] and "Synthetic Imports" in draft["content"]["body"]


def test_dormant_customer_without_an_address_asks_the_approver_and_uses_spanish():
    db = _db(QUIET)
    assert _run(db, {**COMPANY, "preferred_language": "Spanish"}) == 1
    content = db.tables["drafts"][0]["content"]
    assert missing_send_fields("email_reply", content) == ["to"]
    assert content["body"].startswith("Hola Test Bar")


def test_spanish_order_stays_spanish_when_the_approver_adds_the_quantity():
    db = _db(LOW)
    assert _run(db, {**COMPANY, "preferred_language": "Spanish"}) == 1
    content = db.tables["drafts"][0]["content"]
    assert content["language"] == "es"
    assert "Hola" in content["body"] or "Estimad" in content["body"]


def test_reminder_works_when_building_quickbooks_access_needs_its_own_event_loop():
    async def invoices(_adapter, _days):
        return [_invoice("inv-1", "100.10")]

    async def refresh():
        return Adapter()

    db = _db(LATE, finance_planning_settings=[{"company_id": "co-1", "currency": "USD"}])
    with patch("app.connectors.unified_adapter.read_invoice_summaries", invoices), \
         patch("app.api.finance_planning.SETTINGS_TABLE", "finance_planning_settings"):
        assert asyncio.run(AutoDrafter(db, COMPANY, lambda _c: asyncio.run(refresh())).run()) == 1


@pytest.mark.parametrize("status", ["approved", "rejected", "edited_and_approved"])
def test_a_reviewed_button_draft_is_not_made_again(status):
    db = _db(LOW, drafts=[{"id": "d-1", "company_id": "co-1", "status": status,
                           "action_type": "purchase_order",
                           "created_at": datetime.now(timezone.utc).isoformat(),
                           "content": {"lola_source": {"item_source": "feed", "item_id": "ev-low"}}}])
    assert _run(db) == 0
    assert len(db.tables["drafts"]) == 1


def test_overdue_reminder_uses_current_quickbooks_balances_and_covers_every_invoice():
    async def invoices(_adapter, _days):
        return [_invoice("inv-1", "100.10"), _invoice("inv-2", "200.20")]

    second = {**LATE, "id": "ev-late-2"}
    db = _db(LATE, second, finance_planning_settings=[{"company_id": "co-1", "currency": "USD"}])
    with patch("app.connectors.unified_adapter.read_invoice_summaries", invoices), \
         patch("app.api.finance_planning.SETTINGS_TABLE", "finance_planning_settings"):
        assert _run(db) == 1
        assert _run(db) == 0
    assert Adapter.calls == 1
    content = db.tables["drafts"][0]["content"]
    assert "2 invoice(s) past due, totaling USD 300.30" in content["body"]
    assert "999" not in content["body"]
    assert missing_send_fields("draft_collection_reminder", content) == []
    skipped = [r for r in db.tables["workflow_runs"] if r["status"] == "cancelled"]
    assert skipped[0]["step_results"][0]["result"]["reason"] == "reminder_already_waiting"


@pytest.mark.parametrize("enabled,currency", [(False, "USD"), (True, None)])
def test_overdue_reminder_waits_for_the_switch_and_a_confirmed_currency(monkeypatch, enabled, currency):
    monkeypatch.setattr(auto_drafts, "get_settings",
                        lambda: SimpleNamespace(finance_collection_reminder_drafts_enabled=enabled))
    monkeypatch.setattr("app.api.finance_planning.load_settings", lambda *_a: {"currency": currency})
    db = _db(LATE)
    assert _run(db) == 0
    assert not db.tables.get("drafts") and not db.tables.get("workflow_runs")
    assert Adapter.calls == 0


def test_two_different_products_each_get_a_draft_and_nothing_repeats():
    other = _event("ev-low-2", "low_stock", {"item_id": "i-2", "product_name": "Test Rum"})
    db = _db(LOW, other)
    assert _run(db) == 2
    assert _run(db) == 0
    for draft in db.tables["drafts"]:
        draft["status"] = "rejected"
    close_reviewed_runs(db, "co-1")
    assert _run(db) == 0, "a rejected draft must not come back"


def test_old_read_and_dismissed_alerts_are_left_alone():
    db = _db({**LOW, "created_at": "2020-01-01T00:00:00+00:00"},
             {**LOW, "id": "b", "is_read": True}, {**LOW, "id": "c", "is_dismissed": True})
    assert _run(db) == 0
    assert not db.tables.get("drafts")


def test_alert_already_drafted_from_the_button_is_not_drafted_again():
    db = _db(LOW, drafts=[{"id": "d", "company_id": "co-1", "status": "pending",
                           "content": {"lola_source": {"item_id": "ev-low"}}}])
    assert _run(db) == 0
    assert len(db.tables["drafts"]) == 1


def test_company_policy_can_block_automatic_drafts(monkeypatch):
    async def deny(self, proposal):
        return SimpleNamespace(effect="deny")

    monkeypatch.setattr("app.domain.policy.PolicyEngine.evaluate", deny)
    db = _db(LOW)
    assert _run(db) == 0
    assert not db.tables.get("drafts")
    assert db.tables["workflow_runs"][0]["status"] == "cancelled"


def test_a_failed_save_is_retried_only_three_times():
    db = _db(LOW)

    async def broken(*_a, **_k):
        raise RuntimeError("storage down")

    with patch("app.actions.approval_queue.ApprovalQueue.enqueue", broken):
        for _ in range(5):
            assert _run(db) == 0
    assert [r["status"] for r in db.tables["workflow_runs"]] == ["failed"] * 3


def test_reviewed_drafts_close_their_runs():
    def run(n):
        return {"id": f"r{n}", "company_id": "co-1", "workflow_name": "low_stock_reorder",
                "status": "awaiting_approval", "awaiting_entity_id": f"d{n}",
                "current_step": 1, "total_steps": 3, "step_results": []}

    db = _db(workflow_runs=[run(1), run(2), run(3)],
             drafts=[{"id": "d1", "company_id": "co-1", "status": "approved"},
                     {"id": "d2", "company_id": "co-1", "status": "rejected"},
                     {"id": "d3", "company_id": "co-1", "status": "pending"}])
    assert close_reviewed_runs(db, "co-1") == 2
    assert [r["status"] for r in db.tables["workflow_runs"]] == ["completed", "cancelled", "awaiting_approval"]


def test_rejecting_a_draft_cancels_only_its_own_companys_run():
    base = {"status": "awaiting_approval", "awaiting_entity_id": "d1"}
    db = _db(workflow_runs=[{"id": "r1", "company_id": "co-1", **base}, {"id": "r2", "company_id": "x", **base}])
    auto_drafts.cancel_run_for_draft(db, "co-1", "d1")
    assert [r["status"] for r in db.tables["workflow_runs"]] == ["cancelled", "awaiting_approval"]


def test_runner_drafts_end_to_end():
    from tasks import workflow_runner

    db = _db(LOW)
    with patch.object(AutoDrafter, "run", autospec=True, side_effect=AutoDrafter.run) as ran:
        query_type = type(db.table("workflow_runs"))
        query_type.lt = lambda self, col, val: self.gt(col, "~")  # nothing is timed out
        try:
            workflow_runner._process_company(db, COMPANY)
        finally:
            del query_type.lt
    assert ran.call_count == 1
    assert db.tables["drafts"][0]["status"] == "pending"
