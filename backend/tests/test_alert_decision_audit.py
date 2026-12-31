"""Approve / Edit / Ignore decisions are recorded with who, what, when and why."""
import pytest

from app.actions.audit import record_alert_decision
from test_kill_switch import FakeDB

COMPANY = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"


def decide(db, decision, **kw):
    return record_alert_decision(
        db, company_id=COMPANY, user_id="user-1", user_role="owner",
        alert_id="alert-9", alert_type="low_stock", decision=decision, **kw)


def test_approve_records_actor_alert_and_time():
    db = FakeDB()
    decide(db, "approve")
    row = db.store["action_log"][0]
    assert row["actor"] == "user-1" and row["approved_by"] == "user-1"
    assert row["status"] == "approved" and row["action_type"] == "alert_decision"
    assert row["data_involved"]["alert_id"] == "alert-9"
    assert row["data_involved"]["decided_by_role"] == "owner"
    assert row["created_at"] and row["autonomy_level"] == "control"
    assert "chain_seq" not in row and "row_hash" not in row  # set by the DB trigger


def test_edit_keeps_before_after_and_reason():
    db = FakeDB()
    decide(db, "edit", reason="Order 20 cases, not 50",
           original={"qty": 50}, edited={"qty": 20})
    row = db.store["action_log"][0]
    assert row["status"] == "edited" and row["reason"] == "Order 20 cases, not 50"
    assert row["data_involved"]["original"] == {"qty": 50}
    assert row["data_involved"]["edited"] == {"qty": 20}


def test_ignore_requires_reason_and_has_no_approver():
    db = FakeDB()
    with pytest.raises(ValueError):
        decide(db, "ignore")
    decide(db, "ignore", reason="Seasonal dip, expected")
    row = db.store["action_log"][0]
    assert row["status"] == "ignored" and row["approved_by"] is None


@pytest.mark.parametrize("bad", ["delete", "", "APPROVE"])
def test_unknown_decision_rejected(bad):
    with pytest.raises(ValueError):
        decide(FakeDB(), bad, reason="x")


def test_edit_without_content_rejected():
    with pytest.raises(ValueError):
        decide(FakeDB(), "edit", reason="x")
