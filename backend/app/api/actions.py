"""
Action approval endpoints — manage the DRAFT_AND_WAIT queue.

Approving a customer reply, supplier purchase order or payment reminder
freezes the exact email and queues it in the durable execution ledger; the
scheduled worker (tasks/approved_email_delivery.py) sends it once.
"""
import logging
import os
import uuid
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_db, get_adapter
from app.auth.rbac import get_current_user, require_permission
from app.actions.approval_queue import ApprovalQueue, is_expired
from app.actions.outbound_email import (
    SENDABLE_ACTION_TYPES, compose_purchase_order_email, missing_send_fields,
    recipient_of, refresh_purchase_order_email, valid_address,
)
from app.domain.contracts import ActionClass, ActionProposal
from app.domain.policy import PolicyEngine
from app.utils.audit import write_audit_event
from app.workflows.execution_gateway import (
    ExecutionDatabaseUnavailable, PostgresDurableGateway,
)

log = logging.getLogger(__name__)
router = APIRouter()


def _content_amount(content: dict) -> Optional[Decimal]:
    """Best-effort monetary amount from a draft's content for policy checks."""
    for key in ("amount", "total", "total_amount", "value"):
        v = content.get(key)
        if v is not None:
            try:
                return Decimal(str(v))
            except (InvalidOperation, ValueError, TypeError):
                return None
    return None


async def _execution_policy_effect(db, company_id: str, requested_by: str,
                                   draft: dict, content: dict) -> str:
    """
    Evaluate the tenant PolicyEngine for a COMMIT action about to execute.
    Returns the effect ('allow' | 'require_approval' | 'deny').

    On policy evaluation failure, fail CLOSED ('deny'). Human approval cannot
    override an unavailable policy system or a company hard limit.
    """
    try:
        proposal = ActionProposal(
            action_type=draft.get("action_type", "") or "unknown",
            action_class=ActionClass.COMMIT,
            description=f"Execute approved draft {draft.get('id')}",
            company_id=company_id,
            requested_by=requested_by,
            amount=_content_amount(content),
        )
        decision = await PolicyEngine(company_id, db).evaluate(proposal)
        return decision.effect
    except Exception as exc:
        log.error("Policy evaluation errored for draft %s (failing closed): %s",
                  draft.get("id"), exc)
        return "deny"


async def _execute_approved_draft(draft: dict, adapter) -> str:
    """Permanent compatibility tombstone for the retired inline executor.

    This function intentionally NEVER invokes a provider or queue. Legacy
    callers cannot bypass the tenant-scoped PostgreSQL approval + claim +
    receipt gateway by importing a private helper. Remove only after all
    downstream imports/tests have migrated.
    """
    raise RuntimeError(
        "Legacy inline action execution is disabled; use the durable gateway"
    )


@router.get("/pending")
async def list_pending_actions(
    user: dict = Depends(require_permission("approve_actions")),
    db=Depends(get_db),
):
    """List all drafts awaiting approval for this company."""
    company_id = user["company_id"]
    queue = ApprovalQueue(db)
    drafts = await queue.get_pending(company_id)
    return {"drafts": drafts, "company_id": company_id}


_DELIVERY_STATES = {
    "running": "sending", "completed": "sent", "failed": "failed",
    "needs_reconciliation": "needs_check",
}


def _delivery_status(execution: Optional[dict], paused: bool) -> str:
    if not execution:
        return "not_queued"
    state = execution.get("state")
    if state == "queued":
        if paused:
            return "paused"
        return "retrying" if (execution.get("attempt") or 0) > 0 else "queued"
    return _DELIVERY_STATES.get(state, "unknown")


@router.get("/recent")
async def recent_approved_drafts(
    user: dict = Depends(require_permission("approve_actions")),
    db=Depends(get_db),
):
    """The last approved emails for this company and whether each was sent.

    Read-only, scoped to the caller's company. Shows queued / sending / sent /
    retrying / failed (with a reason code) / needs a person to check.
    """
    company_id = user["company_id"]
    try:
        drafts = (
            db.table("drafts").select("id,action_type,content,status,reviewed_at")
            .eq("company_id", company_id)
            .in_("status", ["approved", "edited_and_approved"])
            .in_("action_type", sorted(SENDABLE_ACTION_TYPES))
            .order("reviewed_at", desc=True).limit(20).execute()
        ).data or []
        draft_ids = [d["id"] for d in drafts if d.get("id")]
        executions = (
            db.table("agent_executions")
            .select("id,draft_id,state,attempt,last_error_code,updated_at")
            .eq("company_id", company_id).in_("draft_id", draft_ids).execute()
        ).data or [] if draft_ids else []
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Delivery status is unavailable right now") from exc
    by_draft = {str(e.get("draft_id")): e for e in executions if isinstance(e, dict)}
    deliveries: dict[str, dict] = {}
    execution_ids = [str(e["id"]) for e in executions if isinstance(e, dict) and e.get("id")]
    if execution_ids:
        try:
            rows = (
                db.table("agent_execution_deliveries")
                .select("execution_id,last_error_code,next_attempt_at,sent_at,provider")
                .eq("company_id", company_id).in_("execution_id", execution_ids).execute()
            ).data or []
            deliveries = {str(r.get("execution_id")): r for r in rows if isinstance(r, dict)}
        except Exception:
            deliveries = {}
    try:
        from app.safety.kill_switch import KillSwitch
        paused = KillSwitch(db).is_paused(company_id)
    except Exception:
        paused = True

    items = []
    for draft in drafts:
        content = draft.get("content") if isinstance(draft.get("content"), dict) else {}
        execution = by_draft.get(str(draft.get("id")))
        delivery = deliveries.get(str(execution.get("id"))) if execution else None
        status = _delivery_status(execution, paused)
        items.append({
            "draft_id": draft.get("id"),
            "action_type": draft.get("action_type"),
            "recipient": recipient_of(content),
            "subject": str(content.get("subject") or "")[:300],
            "approved_at": draft.get("reviewed_at"),
            "delivery_status": status,
            "reason_code": ((delivery or {}).get("last_error_code")
                            or (execution or {}).get("last_error_code"))
            if status in ("failed", "needs_check", "retrying") else None,
            "attempts": (execution or {}).get("attempt") or 0,
            "next_attempt_at": (delivery or {}).get("next_attempt_at") if status == "retrying" else None,
            "sent_at": (delivery or {}).get("sent_at") if status == "sent" else None,
        })
    return {"items": items, "automation_paused": paused}


class ApprovalRequest(BaseModel):
    edited_content: Optional[dict] = None
    # The approver explicitly agreed to share the money amounts shown in this
    # message with its outside recipient (outbound watchdog rule W5).
    financial_disclosure_approved: bool = False
    # The approver confirmed this outside address. It is then remembered, so the
    # outbound watchdog (rule W4) lets this and later approved emails through.
    recipient_approved: bool = False


class RejectionRequest(BaseModel):
    reason: Optional[str] = None


def _durable_approval_enabled() -> bool:
    """Environment kill switch for approve-and-send. ON unless switched off.

    ``SECRETARYAI_DURABLE_APPROVAL_ENABLED=0`` (or false/off) stops every new
    approval from queuing an email. Sending itself is separately gated by the
    worker (tasks/approved_email_delivery.py).
    """
    value = os.getenv("SECRETARYAI_DURABLE_APPROVAL_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "off", "no", "disabled"}


def _final_send_content(action_type: str, original: dict, edited: Optional[dict]) -> Optional[dict]:
    """The edited content to freeze, re-rendering a PO email when its fields change."""
    if edited is None:
        return None
    if action_type == "purchase_order" and any(
        edited.get(k) != original.get(k) for k in ("qty", "product_name", "notes")
    ):
        return refresh_purchase_order_email(edited)
    return edited


def _needs_financial_consent(db, company_id: str, content: dict) -> bool:
    """True when the outbound watchdog would hold this email back without consent.

    Uses the watchdog's own ``contains_financial_data`` on the exact subject and
    body that will be frozen. Team members' own addresses are internal and
    need no consent; if the team list cannot be read, consent is required.
    """
    from app.safety.outbound_watchdog import contains_financial_data

    text = f"{content.get('subject') or ''}\n{content.get('body') or ''}"
    if not contains_financial_data(text):
        return False
    recipient = recipient_of(content).lower()
    try:
        rows = db.table("users").select("email").eq("company_id", company_id).execute().data
        internal = {str(r.get("email") or "").strip().lower() for r in rows or [] if isinstance(r, dict)}
    except Exception:
        internal = set()
    return recipient not in internal


def _is_new_outside_recipient(db, company_id: str, recipient: str) -> bool:
    """True when the outbound watchdog would refuse this address as unknown."""
    from app.safety.outbound_watchdog import _domain_allowed, load_allowlist

    address = recipient.strip().lower()
    try:
        allow = load_allowlist(db, company_id)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="The list of approved recipients could not be read; nothing was sent",
        ) from exc
    return not (address in allow.internal_addresses or address in allow.addresses
                or _domain_allowed(address.rsplit("@", 1)[-1], allow.domains))


def _remember_recipient(db, user: dict, recipient: str) -> None:
    address = recipient.strip().lower()
    try:
        db.table("outbound_recipient_allowlist").upsert({
            "company_id": user["company_id"], "kind": "email", "value": address,
            "note": "Confirmed by a person when approving an email", "created_by": user["sub"],
        }, on_conflict="company_id,kind,value", ignore_duplicates=True).execute()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="The recipient could not be saved; nothing was sent") from exc
    write_audit_event(
        db, company_id=user["company_id"], event_type="outbound_recipient_approved", actor_id=user["sub"],
        approved_by=user["sub"], action_class="outbound_recipient", metadata={"recipient": address},
    )


@router.post("/approve/{draft_id}")
async def approve_draft(
    draft_id: str,
    body: ApprovalRequest,
    user: dict = Depends(require_permission("approve_actions")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """Atomically approve, freeze the exact email, and queue it for sending.

    Never sends inline. The scheduled worker sends the frozen email once,
    after the kill switch, outbound watchdog, approver and mailbox checks.
    """
    # Fetch the draft — SCOPED TO THE CALLER'S COMPANY. A draft belonging to
    # another tenant must be invisible here, so cross-company approval/execution
    # is impossible (IDOR fix).
    try:
        draft_result = (
            db.table("drafts").select("*")
            .eq("id", draft_id).eq("company_id", user["company_id"]).execute()
        )
        draft = draft_result.data[0] if draft_result.data else {}
    except Exception:
        draft = {}

    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found")

    # Idempotency: only a still-pending draft may be approved/executed. A second
    # approval must NOT re-send the email / re-dispatch the PO.
    if draft.get("status") != "pending":
        return {"draft_id": draft_id, "status": draft.get("status"), "already_processed": True}
    if is_expired(draft):
        raise HTTPException(
            status_code=409,
            detail="This draft is too old to send because its details may have changed. Create a new one; nothing was sent",
        )

    # Policy gate: enforce the tenant PolicyEngine BEFORE approving/executing, so
    # a human approval can't push an action past a hard ceiling (e.g. an amount
    # over the company's limit). Blocked → 403, draft stays pending.
    content_for_policy = body.edited_content or draft.get("content", {}) or {}
    if await _execution_policy_effect(db, user["company_id"], user["sub"], draft, content_for_policy) == "deny":
        raise HTTPException(status_code=403, detail="This action is blocked by your company's action policy")

    # No legacy inline email send or PO dispatch: those effects cannot
    # atomically bind approval, idempotency, claim and provider receipt.
    if not _durable_approval_enabled():
        raise HTTPException(
            status_code=409,
            detail="Approving and sending is switched off on this server; nothing was sent",
        )

    action_type = draft.get("action_type")
    if action_type not in SENDABLE_ACTION_TYPES:
        raise HTTPException(
            status_code=409,
            detail="This kind of draft cannot be sent after approval yet; nothing was sent",
        )

    original = draft.get("content", {}) or {}
    if body.edited_content is not None and not isinstance(body.edited_content, dict):
        raise HTTPException(status_code=422, detail="Edited content must be an object")
    if original.get("source") == "lionbi_field_order":
        if body.edited_content is not None and body.edited_content != original:
            raise HTTPException(422, "Field order emails use the saved order request and configured email address and cannot be edited here")
        from app.order_entry import field_dispatch
        try:
            matching_orders = db.table("order_queue").select("source_ref,asked,account_name,requested_date,status,entry_state").eq(
                "company_id", user["company_id"]).eq("source", "rep").eq(
                "source_ref", original.get("field_source_ref")).execute().data or []
            order = matching_orders[0] if len(matching_orders) == 1 else {}
            valid = (order and order.get("status") != "cancelled" and order.get("entry_state") not in ("entered", "by_hand", "sending")
                     and field_dispatch.email_content(order) == original)
        except Exception:
            valid = False
        if not valid:
            raise HTTPException(409, "This field order was cancelled or changed, or its route could not be verified. Nothing was sent.")
    edited = _final_send_content(action_type, original, body.edited_content)
    missing = missing_send_fields(action_type, edited if edited is not None else original)
    if missing:
        raise HTTPException(status_code=422, detail={
            "code": "recipient_missing" if "to" in missing else "draft_incomplete",
            "fields": missing,
            "message": ("Add the recipient's email address before approving; nothing was sent."
                        if "to" in missing else
                        "This draft is missing details it needs before it can be sent; nothing was sent."),
        })

    # A payment reminder exists to state the overdue amount, and the approver
    # sees that amount in the draft; approving it is the explicit consent.
    disclosure = bool(body.financial_disclosure_approved) or action_type == "draft_collection_reminder"

    # Same rule the outbound watchdog applies before sending (W5): financial
    # details to an outside recipient need explicit consent. Ask now, while
    # the draft is still pending, instead of failing the send later.
    final = edited if edited is not None else original
    if not disclosure and _needs_financial_consent(db, user["company_id"], final):
        raise HTTPException(status_code=422, detail={
            "code": "financial_consent_required",
            "recipient": recipient_of(final),
            "message": ("This message includes financial details (such as amounts, an invoice or a "
                        "past-due balance). Confirm you want to share them with this recipient, then "
                        "approve again; nothing was sent."),
        })

    new_recipient = _is_new_outside_recipient(db, user["company_id"], recipient_of(final))
    if new_recipient and not body.recipient_approved:
        raise HTTPException(status_code=422, detail={
            "code": "recipient_confirmation_required",
            "recipient": recipient_of(final),
            "message": ("Lion BI has not emailed this address for you before. Check that it is right, "
                        "then approve again; nothing was sent."),
        })
    if new_recipient:
        _remember_recipient(db, user, recipient_of(final))

    # One PostgreSQL transaction approves, freezes the exact email and queues
    # it; never approve via PostgREST and enqueue afterward.
    try:
        gateway = PostgresDurableGateway.from_environment()
        durable = await gateway.approve_and_enqueue(
            company_id=user["company_id"],
            draft_id=draft_id,
            actor_id=user["sub"],
            expected_content=original,
            idempotency_key=f"approved-draft:{draft_id}",
            edited_content=edited,
            action_type=action_type,
            financial_disclosure_approved=disclosure,
        )
    except ExecutionDatabaseUnavailable as exc:
        from app.utils.log_safety import sanitize_log_value
        log.error("Durable approval unavailable for draft %s", sanitize_log_value(draft_id))
        raise HTTPException(
            status_code=503, detail="Sending is not available right now; the draft is still waiting and nothing was sent"
        ) from exc
    except Exception as exc:
        from app.utils.log_safety import sanitize_log_value
        log.exception("Durable approval rejected for draft %s", sanitize_log_value(draft_id))
        raise HTTPException(
            status_code=409, detail="Draft could not be durably approved"
        ) from exc

    # A duplicate idempotent approval is not a *new* queue event.
    # Never claim a new dispatch or write a second "approved" audit row.
    if durable.get("queued") is not True:
        if durable.get("already_processed") is True:
            return {
                "draft_id": draft_id,
                "status": durable.get("status", "already_processed"),
                "execution_status": "already_processed",
                "execution_id": durable["execution_id"],
                "already_processed": True,
            }
        raise HTTPException(
            status_code=409,
            detail="Durable approval was not queued; no action executed",
        )

    write_audit_event(
        db, company_id=user["company_id"],
        event_type="draft_approved", actor_id=user["sub"],
        approved_by=user["sub"], action_class=action_type,
        metadata={"draft_id": draft_id, "action_type": action_type,
                  "execution_status": "queued",
                  "financial_disclosure_approved": disclosure,
                  "execution_id": durable["execution_id"]},
    )
    return {
        "draft_id": draft_id,
        "status": durable.get("status", "approved"),
        "execution_status": "queued",
        "execution_id": durable["execution_id"],
        "already_processed": durable.get("already_processed", False),
    }


@router.post("/reject/{draft_id}")
async def reject_draft(
    draft_id: str,
    body: RejectionRequest,
    user: dict = Depends(require_permission("approve_actions")),
    db=Depends(get_db),
):
    """Reject a pending draft action."""
    queue = ApprovalQueue(db)

    # Fetch draft — SCOPED TO THE CALLER'S COMPANY (IDOR fix).
    try:
        draft_result = (
            db.table("drafts").select("*")
            .eq("id", draft_id).eq("company_id", user["company_id"]).execute()
        )
        draft = draft_result.data[0] if draft_result.data else {}
    except Exception:
        draft = {}

    if not draft:
        raise HTTPException(status_code=404, detail="Draft not found")

    # Idempotency: don't re-process an already-resolved draft.
    if draft.get("status") != "pending":
        return {"draft_id": draft_id, "status": draft.get("status"), "already_processed": True}

    result = await queue.reject(
        draft_id=draft_id,
        reviewed_by=user["sub"],
        company_id=user["company_id"],
        reason=body.reason,
    )
    # Someone approved it between our read and our update: report that, and
    # record no rejection and cancel nothing (its approved action stands).
    if result.get("status") != "rejected":
        return {"draft_id": draft_id, "status": "not_pending", "already_processed": True}

    write_audit_event(
        db,
        company_id=user["company_id"],
        event_type="draft_rejected",
        actor_id=user["sub"],
        action_class=draft.get("action_type"),
        metadata={"draft_id": draft_id, "reason": body.reason},
    )

    # Cancel linked workflow run if present
    workflow_run_id = draft.get("workflow_run_id")
    if workflow_run_id:
        try:
            from app.workflows.engine import WorkflowEngine
            wf_engine = WorkflowEngine(db, user["company_id"])
            wf_engine.resume_after_approval(workflow_run_id, approved=False)
            log.info("Cancelled workflow run %s after draft %s rejected", workflow_run_id, draft_id)
        except Exception as exc:
            log.warning("Failed to cancel workflow %s after rejection: %s", workflow_run_id, exc)
    else:
        # Automatic workflows point at their draft, not the other way round.
        try:
            from app.workflows.auto_drafts import cancel_run_for_draft
            cancel_run_for_draft(db, user["company_id"], draft_id)
        except Exception as exc:
            log.warning("Could not close the workflow of a rejected draft: %s", type(exc).__name__)

    return result


class DraftPORequest(BaseModel):
    item_id: str = Field(min_length=1, max_length=128)
    product_name: str = Field(min_length=1, max_length=255)
    qty: Optional[int] = Field(default=None, ge=1)
    notes: Optional[str] = Field(default=None, max_length=4000)
    # The supplier's email address. Optional here; without it the approver is
    # asked for it before the order can be approved and sent.
    supplier_email: Optional[str] = Field(default=None, max_length=320)


def _company_name(db, company_id: str) -> Optional[str]:
    try:
        rows = db.table("companies").select("name").eq("id", company_id).limit(1).execute().data
        name = rows[0].get("name") if isinstance(rows, list) and rows else None
        return name if isinstance(name, str) else None
    except Exception:
        return None


@router.post("/draft-po")
async def draft_purchase_order(
    body: DraftPORequest,
    user: dict = Depends(require_permission("draft_purchase_orders")),
    db=Depends(get_db),
):
    """
    Create a Draft PO for a low/critical stock item.
    Queued for human approval before any PO is actually sent to a vendor.
    """
    company_id = user["company_id"]
    supplier_email = (body.supplier_email or "").strip()
    if supplier_email and not valid_address(supplier_email):
        raise HTTPException(status_code=422, detail="Enter one valid supplier email address")
    queue = ApprovalQueue(db)

    company_name = _company_name(db, company_id)
    content = {
        "item_id":      body.item_id,
        "product_name": body.product_name,
        "qty":          body.qty,
        # Only what a person wrote: the supplier reads these notes.
        "notes":        body.notes or "",
    }
    if company_name:
        content["company_name"] = company_name
    # The exact supplier email the approver reviews and, once approved, is sent.
    content.update(compose_purchase_order_email(
        product_name=body.product_name, qty=body.qty, notes=content["notes"],
        supplier_email=supplier_email, company_name=company_name,
    ))
    draft_id = await queue.enqueue(
        company_id=company_id,
        action_type="purchase_order",
        content=content,
        created_by=user["sub"],
    )
    return {
        "status":   "queued",
        "draft_id": draft_id,
        "message":  f"PO draft created for {body.product_name} — pending approval",
    }
