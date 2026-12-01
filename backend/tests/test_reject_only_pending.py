"""
A draft can only be rejected while it is still pending.

Ported from PR #108 (commit 1b5808e). Approve already re-checks "still
pending" inside its database update (tests/test_approval_claim_race.py), but
reject did not: if a durable approval won between the reject route's read and
its update, the reject overwrote the approved draft with "rejected" and wrote
a "draft_rejected" audit record, while the approved email stayed queued (the
worker's claim does not re-read the draft). The queue and the audit trail
then said "rejected" for an email that was still going out.
"""
from unittest.mock import MagicMock, patch

import pytest

from app.actions.approval_queue import ApprovalQueue
from app.api import actions

COMPANY = "co1"
USER = {"company_id": COMPANY, "sub": "owner1", "role": "owner"}


def _db(update_matches: bool) -> MagicMock:
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value.data = [{
        "id": "draft1", "status": "pending", "action_type": "email_reply",
        "workflow_run_id": "run1", "content": {"to": "a@example.invalid", "body": "Synthetic only"},
    }]
    update = db.table.return_value.update.return_value.eq.return_value.eq.return_value.eq.return_value
    update.execute.return_value.data = [{"id": "draft1"}] if update_matches else []
    return db


@pytest.mark.asyncio
async def test_queue_reject_only_matches_a_pending_draft():
    db = _db(update_matches=False)
    result = await ApprovalQueue(db).reject("draft1", "owner1", COMPANY, reason="no")
    assert result["status"] == "not_pending"
    eq_calls = db.table.return_value.update.return_value.eq.return_value.eq.return_value.eq.call_args_list
    assert eq_calls[-1].args == ("status", "pending")


@pytest.mark.asyncio
async def test_rejection_that_loses_the_race_says_so_and_records_nothing():
    db = _db(update_matches=False)
    with patch.object(actions, "write_audit_event") as audit, \
         patch("app.workflows.engine.WorkflowEngine") as engine:
        response = await actions.reject_draft(
            "draft1", actions.RejectionRequest(reason="changed my mind"), user=USER, db=db,
        )
    assert response["already_processed"] is True
    assert response["status"] != "rejected"
    audit.assert_not_called()
    engine.assert_not_called()


@pytest.mark.asyncio
async def test_rejecting_a_pending_draft_still_works_and_is_audited():
    """Control: the ordinary rejection is unchanged."""
    db = _db(update_matches=True)
    with patch.object(actions, "write_audit_event") as audit, \
         patch("app.workflows.engine.WorkflowEngine") as engine:
        response = await actions.reject_draft(
            "draft1", actions.RejectionRequest(reason="wrong recipient"), user=USER, db=db,
        )
    assert response["status"] == "rejected"
    assert audit.call_args.kwargs["event_type"] == "draft_rejected"
    engine.return_value.resume_after_approval.assert_called_once_with("run1", approved=False)
