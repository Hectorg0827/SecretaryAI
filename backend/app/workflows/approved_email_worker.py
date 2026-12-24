"""Approved-email worker: send each approved draft exactly once.

Two entry points:

* ``deliver_due_approved_emails`` — the scheduled worker (Celery beat task
  ``tasks.approved_email_delivery.deliver_due``). For every queued approved
  email that is due it: skips paused companies (kill switch), atomically
  claims the frozen email (a second worker can never claim it), re-checks
  that the approver may still approve, runs the outbound watchdog
  (allowlist, sensitive data, financial data, hourly rate limit), sends
  through the company's own connected Gmail/Outlook mailbox, and writes the
  outcome back to the ledger and the hash-chained action_log.
* ``simulate_approved_email`` — the V15 synthetic-delivery certification used
  by disposable-database CI only.

Retry rule: only an explicit refusal (the provider answered "no", or no
mailbox is connected) is retried, with backoff, a bounded number of times.
A timeout or an unclear answer may mean the email went out, so it is never
retried automatically; it is marked for a person to check instead.
"""
import logging
import os
from typing import Any, Awaitable, Callable, Optional

from app.safety.kill_switch import AutomationPausedError, ensure_automation_allowed
from app.safety.outbound_watchdog import OutboundBlocked, OutboundMessage

from app.workflows.approved_execution import (
    ExecutionReceipt, ExecutionReconciliationRequired,
)
from app.workflows.execution_gateway import (
    ExecutionDatabaseUnavailable, PostgresDurableGateway,
)

log = logging.getLogger(__name__)


class EmailWorkerDisabled(RuntimeError):
    pass


async def simulate_approved_email(
    *,
    gateway: PostgresDurableGateway,
    company_id: str,
    execution_id: str,
    worker_id: str,
    synthetic_delivery: Callable[[str, str, str], Awaitable[None]],
    watchdog: Any = None,
    automation_guard: Optional[Callable[[str, str], None]] = None,
) -> ExecutionReceipt:
    """Test-only worker: claim immutable payload, simulate send, then finalize.

    The kill switch and the outbound watchdog both run on the immutable
    claimed snapshot immediately before delivery.
    """
    if (os.getenv("SECRETARYAI_EMAIL_WORKER_MODE") != "simulate"
            or os.getenv("SECRETARYAI_TEST_DATABASE_ONLY") != "1"):
        raise EmailWorkerDisabled("Email worker only available in disposable CI simulation")

    claim = await gateway.claim_email(company_id, execution_id, worker_id)
    if not claim["claimed"]:
        return ExecutionReceipt(execution_id, "not_claimed", False)
    token = claim["claim_token"]

    if watchdog is None:
        from app.api.deps import get_db
        from app.safety.outbound_watchdog import OutboundWatchdog
        watchdog = OutboundWatchdog(get_db())
    guard = automation_guard or ensure_automation_allowed
    try:
        guard(company_id, "approved_email")
        watchdog.enforce(OutboundMessage(
            company_id=company_id, channel="email",
            recipients=(str(claim["recipient"]),),
            subject=str(claim["subject"]), body=str(claim["body"]),
            approval_id=execution_id, action_ref=execution_id,
            actor="approved_email_worker",
        ))
    except (AutomationPausedError, OutboundBlocked):
        await gateway.finish(company_id, execution_id, token, "failed")
        raise

    try:
        await synthetic_delivery(
            claim["recipient"], claim["subject"], claim["body"]
        )
    except Exception as exc:
        try:
            await gateway.finish(
                company_id, execution_id, token, "needs_reconciliation"
            )
        except Exception:
            pass
        raise ExecutionReconciliationRequired(
            "Synthetic delivery outcome uncertain"
        ) from exc

    try:
        persisted = await gateway.finish(
            company_id, execution_id, token, "completed"
        )
    except Exception as exc:
        raise ExecutionReconciliationRequired(
            "Synthetic delivery completed but the ledger is unavailable"
        ) from exc
    if not persisted:
        raise ExecutionReconciliationRequired(
            "Synthetic delivery completed but claim finalization was rejected"
        )
    return ExecutionReceipt(execution_id, "completed", True)


# ── Scheduled delivery of approved drafts ────────────────────────────────────

# Bounds on one run's look-ahead past emails that must keep waiting.
MAX_LISTING_ROUNDS = 4
MAX_LISTING_WINDOW = 200  # the SQL function's own cap

RETRY_BASE_SECONDS = 300          # 5 min, then 15 min, 45 min, 2 h 15 min ...
RETRY_MAX_SECONDS = 6 * 3600

# Plain-language reasons, stored with the failure so the approver can be told.
# The web app shows its own English/Spanish wording for each code.
REASONS = {
    "kill_switch": "Automation is paused for your company.",
    "not_allowlisted": "You have not confirmed this address yet. Create the email again and confirm the address when you approve it.",
    "financial_not_approved": "The message includes money amounts, and sharing them with an "
                              "outside recipient was not approved.",
    "sensitive_data": "The message contains sensitive personal data and was blocked.",
    "rate_limited": "Your company's hourly email limit was reached.",
    "safety_check_unavailable": "The safety check could not run.",
    "blocked": "The outbound safety check blocked this message.",
    "no_mailbox": "No Gmail or Outlook mailbox is connected for your company.",
    "mailbox_unavailable": "Your company's mailbox could not be opened.",
    "provider_rejected": "Your email provider refused the message.",
    "delivery_disabled": "Sending email is switched off on this server.",
    "approver_not_authorized": "The person who approved it is no longer allowed to approve messages.",
    "approver_check_unavailable": "The approver's permission could not be checked.",
    "uncertain": "We could not confirm whether the email was sent. Check your Sent folder "
                 "before sending it again.",
}

# Watchdog rules that will never pass on a retry of the same frozen email.
_PERMANENT_RULES = {
    "W2_channel": "blocked", "W3_approval": "blocked", "W4_recipients": "not_allowlisted",
    "W5_financial": "financial_not_approved", "W6_pii": "sensitive_data",
    "W7_attachments": "blocked",
}


class EmailNotSent(RuntimeError):
    """The email certainly did not leave (explicit refusal); safe to retry."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code if code in REASONS else "provider_rejected"
        super().__init__(detail or REASONS[self.code])


def retry_delay_seconds(attempt: int) -> int:
    attempt = max(int(attempt or 1), 1)
    return min(RETRY_BASE_SECONDS * 3 ** (attempt - 1), RETRY_MAX_SECONDS)


# Roles that may approve outbound actions. Must match the roles holding
# "approve_actions" in app/auth/rbac.py and the check inside
# secretary_internal.approve_and_queue_outbound_email (a test pins both).
APPROVER_ROLES = frozenset({"owner", "manager"})


def _approver_still_allowed(db: Any, company_id: str, approved_by: Optional[str],
                            draft_id: Optional[str]) -> bool:
    """The approver must still be an active member allowed to approve (raises if unreadable)."""
    if not approved_by and draft_id:
        rows = (db.table("drafts").select("reviewed_by").eq("id", draft_id)
                .eq("company_id", company_id).limit(1).execute()).data
        approved_by = rows[0].get("reviewed_by") if isinstance(rows, list) and rows else None
    if not approved_by:
        return False
    rows = (db.table("users").select("role,is_active").eq("id", str(approved_by))
            .eq("company_id", company_id).limit(1).execute()).data
    if not isinstance(rows, list):
        raise RuntimeError("approver unreadable")
    return bool(rows) and rows[0].get("is_active") is not False \
        and rows[0].get("role") in APPROVER_ROLES


def _watchdog_failure(verdict: Any) -> tuple[str, bool]:
    """(reason code, retryable) for a blocked watchdog verdict."""
    rule = getattr(verdict, "rule", None) or ""
    reasons = " ".join(getattr(verdict, "reasons", None) or []).lower()
    if rule == "W1_kill_switch":
        return "kill_switch", True
    if rule == "W8_rate_limit":
        return "rate_limited", True
    if rule == "W0_audit" or "unreadable" in reasons or "unavailable" in reasons:
        return "safety_check_unavailable", True
    return _PERMANENT_RULES.get(rule, "blocked"), False


def _audit(db: Any, company_id: str, *, status: str, approved_by: Optional[str],
           payload: dict, reason: str) -> None:
    """Hash-chained action_log record of the send outcome (never raises)."""
    try:
        from app.actions.audit import log_action_sync
        log_action_sync(
            db, company_id=company_id, actor="approved_email_worker",
            action_type="approved_email_send", autonomy_level="draft_and_wait",
            payload=payload, status=status,
            approved_by=str(approved_by) if approved_by else None, reason=reason,
        )
    except Exception:
        log.error("Approved email outcome could not be written to action_log")


def _tell_approver(db: Any, company_id: str, draft_id: Optional[str], code: str) -> None:
    """In-app notice in the company feed that an approved email did not go out."""
    try:
        db.table("feed_events").insert({
            "company_id": company_id,
            "event_type": "approved_email_not_sent",
            "title": "An approved email was not sent",
            "body": REASONS.get(code, REASONS["blocked"]),
            "priority": "high",
            "entity_id": str(draft_id or "")[:200] or None,
        }).execute()
    except Exception:
        log.warning("Approved email failure notice could not be written")


async def _deliver_one(*, gateway: Any, db: Any, item: dict, worker_id: str,
                       send_email: Callable[..., Awaitable[dict]], watchdog: Any,
                       kill_switch: Any, staging_recipient: Optional[str]) -> str:
    company_id, execution_id = item["company_id"], item["execution_id"]

    # Kill switch first: a paused company's emails stay queued, unclaimed.
    try:
        if kill_switch.is_paused(company_id):
            return "paused"
    except Exception:
        return "paused"  # unreadable state fails closed

    try:
        claim = await gateway.claim_outbound_email(
            company_id, execution_id, worker_id, staging_recipient)
    except ExecutionDatabaseUnavailable:
        # e.g. staging allowlist mismatch: refused before the claim.
        return "skipped"
    if not claim.get("claimed"):
        return "not_claimed"
    token = str(claim["claim_token"])
    draft_id = claim.get("draft_id")
    approved_by = claim.get("approved_by")
    action_type = str(claim.get("action_type"))
    recipient = str(claim["recipient"])
    audit_payload = {
        "execution_id": execution_id, "draft_id": str(draft_id or ""),
        "action_type": action_type, "attempt": claim.get("attempt"),
        "recipient_domain": recipient.rsplit("@", 1)[-1].lower(),
        "payload_sha256": claim.get("payload_sha256"),
    }

    async def fail(code: str, *, notify: bool = True) -> str:
        await gateway.finish_outbound_email(
            company_id, execution_id, token, "failed",
            error_code=code, reason=REASONS[code])
        _audit(db, company_id, status="failed", approved_by=approved_by,
               payload={**audit_payload, "error_code": code}, reason=REASONS[code])
        if notify:
            _tell_approver(db, company_id, draft_id, code)
        return "failed"

    async def retry(code: str) -> str:
        result = await gateway.retry_outbound_email_later(
            company_id, execution_id, token, error_code=code,
            reason=REASONS[code], delay_seconds=retry_delay_seconds(claim.get("attempt") or 1))
        if result.get("requeued"):
            return "retrying"
        # Attempts used up: the ledger finalized it as failed.
        _audit(db, company_id, status="failed", approved_by=approved_by,
               payload={**audit_payload, "error_code": code}, reason=REASONS[code])
        _tell_approver(db, company_id, draft_id, code)
        return "failed"

    # The approver's permission is re-checked at send time.
    try:
        allowed = _approver_still_allowed(db, company_id, approved_by, draft_id)
    except Exception:
        return await retry("approver_check_unavailable")
    if not allowed:
        return await fail("approver_not_authorized")

    # Independent outbound watchdog on the frozen email, right before sending.
    try:
        verdict = watchdog.check(OutboundMessage(
            company_id=company_id, channel="email", recipients=(recipient,),
            subject=str(claim["subject"]), body=str(claim["body"]),
            approval_id=f"approved-draft:{draft_id or execution_id}",
            financial_disclosure_approved=claim.get("financial_disclosure_approved") is True,
            action_ref=execution_id, actor="approved_email_worker",
        ))
    except Exception:
        return await retry("safety_check_unavailable")
    if not verdict.allowed:
        code, retryable = _watchdog_failure(verdict)
        return await (retry(code) if retryable else fail(code))

    try:
        receipt = await send_email(
            company_id=company_id, to=recipient,
            subject=str(claim["subject"]), body=str(claim["body"]),
        )
    except EmailNotSent as exc:
        return await retry(exc.code)
    except Exception:
        # The provider may have accepted it: never resend automatically.
        try:
            await gateway.finish_outbound_email(
                company_id, execution_id, token, "needs_reconciliation",
                error_code="uncertain", reason=REASONS["uncertain"])
        finally:
            _audit(db, company_id, status="pending", approved_by=approved_by,
                   payload={**audit_payload, "error_code": "uncertain"},
                   reason=REASONS["uncertain"])
            _tell_approver(db, company_id, draft_id, "uncertain")
        return "needs_check"

    provider = receipt.get("provider") if isinstance(receipt, dict) else None
    message_id = receipt.get("message_id") if isinstance(receipt, dict) else None
    try:
        finalized = await gateway.finish_outbound_email(
            company_id, execution_id, token, "completed",
            provider=provider if provider in ("gmail", "outlook", "simulated") else None,
            provider_message_id=str(message_id)[:300] if message_id else None)
    except Exception:
        finalized = False
    _audit(db, company_id, status="executed", approved_by=approved_by,
           payload={**audit_payload, "provider": provider,
                    "ledger_finalized": finalized},
           reason="Approved email accepted by the company's mailbox provider")
    if not finalized:
        log.error("Approved email %s sent but the ledger was not finalized", execution_id)
    return "sent"


async def deliver_due_approved_emails(
    *,
    gateway: Any,
    db: Any,
    worker_id: str,
    send_email: Callable[..., Awaitable[dict]],
    watchdog: Any = None,
    kill_switch: Any = None,
    staging_recipient: Optional[str] = None,
    limit: int = 25,
) -> dict:
    """Send every due approved email once. Returns counts per outcome."""
    if watchdog is None:
        from app.safety.outbound_watchdog import OutboundWatchdog
        watchdog = OutboundWatchdog(db)
    if kill_switch is None:
        from app.safety.kill_switch import KillSwitch
        kill_switch = KillSwitch(db)
    summary = {"due": 0, "sent": 0, "retrying": 0, "failed": 0, "needs_check": 0,
               "paused": 0, "not_claimed": 0, "skipped": 0, "errors": 0}
    # The database already leaves out paused companies. If the kill switch
    # here still says "paused" (platform stop, or a just-paused company), those
    # emails stay queued and unclaimed; fetch a larger window (bounded) so they
    # cannot hide other companies' due emails in the same run.
    seen: set[str] = set()
    window = max(int(limit or 25), 1)
    for _ in range(MAX_LISTING_ROUNDS):
        due = await gateway.list_due_emails(window)
        fresh = [item for item in due if item["execution_id"] not in seen]
        if not fresh:
            break
        summary["due"] += len(fresh)
        left_waiting = 0
        for item in fresh:
            seen.add(item["execution_id"])
            try:
                outcome = await _deliver_one(
                    gateway=gateway, db=db, item=item, worker_id=worker_id,
                    send_email=send_email, watchdog=watchdog, kill_switch=kill_switch,
                    staging_recipient=staging_recipient)
            except Exception:
                # A ledger write failed mid-way. The claim stays 'running' so no
                # other worker can send it again; it needs a person to check.
                log.error("Approved email %s could not be processed", item.get("execution_id"))
                outcome = "errors"
            summary[outcome] = summary.get(outcome, 0) + 1
            if outcome in ("paused", "skipped"):
                left_waiting += 1
        # Only look further when the window was full of emails left waiting.
        if len(due) < window or left_waiting == 0 or window >= MAX_LISTING_WINDOW:
            break
        window = min(window * 2 + left_waiting, MAX_LISTING_WINDOW)
    return summary


def _http_status(exc: BaseException) -> Optional[int]:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "resp", None), "status", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def company_mailbox_sender(db: Any, adapter_factory: Callable[[dict], Any]):
    """Production sender: the company's own connected Gmail or Outlook mailbox."""
    from app.workflows.email_provider_adapter import (
        LiveEmailDeliveryDisabled, send_approved_email_via_provider,
    )

    async def send(*, company_id: str, to: str, subject: str, body: str) -> dict:
        try:
            rows = (db.table("companies").select("*").eq("id", company_id)
                    .limit(1).execute()).data
            if not isinstance(rows, list) or not rows:
                raise RuntimeError("company not found")
            adapter = adapter_factory(rows[0])
            provider = adapter.email_provider()
        except Exception:
            raise EmailNotSent("mailbox_unavailable") from None
        if provider not in ("gmail", "outlook"):
            raise EmailNotSent("no_mailbox")
        try:
            receipt = await send_approved_email_via_provider(
                adapter, to=to, subject=subject, body=body)
        except LiveEmailDeliveryDisabled:
            raise EmailNotSent("delivery_disabled") from None
        except Exception as exc:
            status = _http_status(exc)
            # An HTTP 4xx answer is an explicit refusal: nothing was sent.
            if status is not None and 400 <= status < 500:
                raise EmailNotSent("provider_rejected", f"Provider refused (HTTP {status})") from None
            raise
        return {"provider": provider, "message_id": receipt.get("provider_message_id")}

    return send
