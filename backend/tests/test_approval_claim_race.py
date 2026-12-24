"""Only one concurrent approval request may claim and execute a draft."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.actions.approval_queue import ApprovalQueue
from app.api import actions


@pytest.mark.asyncio
@pytest.mark.parametrize("edited", [False, True])
async def test_queue_rejects_losing_conditional_approval(edited):
    db = MagicMock()
    db.table.return_value.update.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = []
    queue = ApprovalQueue(db)
    if edited:
        result = await queue.edit_and_approve(
            "draft1", {"body": "edited"}, "owner1", "co1"
        )
    else:
        result = await queue.approve("draft1", "owner1", "co1")
    assert result["already_processed"] is True
    eq_calls = db.table.return_value.update.return_value.eq.return_value.eq.return_value.eq.call_args_list
    assert eq_calls[-1].args == ("status", "pending")


@pytest.mark.asyncio
async def test_losing_concurrent_approval_never_repeats_external_action():
    """An idempotent durable RPC, not the legacy PostgREST queue, decides the race."""
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {"kind": "email", "value": "a@example.invalid"}]  # already confirmed by a person
    db.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value.data = [
        {"id": "draft1", "status": "pending", "action_type": "email_reply",
         "content": {"to": "a@example.invalid", "body": "Synthetic only"}}
    ]
    adapter = MagicMock()
    adapter.send_email_reply = AsyncMock()
    gateway = MagicMock()
    gateway.approve_and_enqueue = AsyncMock(return_value={
        "execution_id": "already-queued-execution",
        "status": "approved",
        "queued": False,
        "already_processed": True,
    })
    with patch.dict("os.environ", {"SECRETARYAI_DURABLE_APPROVAL_ENABLED": "1"}), \
         patch.object(actions, "_execution_policy_effect", new_callable=AsyncMock,
                      return_value="require_approval"), \
         patch.object(actions.PostgresDurableGateway, "from_environment",
                      return_value=gateway), \
         patch.object(actions.ApprovalQueue, "approve", new_callable=AsyncMock) as legacy, \
         patch.object(actions, "write_audit_event") as audit:
        response = await actions.approve_draft(
            "draft1", actions.ApprovalRequest(recipient_approved=True),
            user={"company_id": "co1", "sub": "owner1"}, db=db, adapter=adapter,
        )
    assert response["already_processed"] is True
    assert response["execution_status"] == "already_processed"
    assert response["execution_id"] == "already-queued-execution"
    gateway.approve_and_enqueue.assert_awaited_once()
    legacy.assert_not_awaited()
    adapter.send_email_reply.assert_not_awaited()
    audit.assert_not_called()
