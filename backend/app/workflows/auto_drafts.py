"""Turn a stored alert into the draft its automatic workflow promises.

The hourly workflow runner calls this for unread low-stock, overdue-invoice and
dormant-customer alerts. The result is an ordinary pending draft in the approval
queue: nothing is sent, and a person approves, edits or rejects it.

Nothing is invented. A purchase order leaves the quantity and supplier address
for the approver when they are unknown, and a payment reminder states only
amounts read from QuickBooks at that moment.

A run is linked to its draft by ``workflow_runs.awaiting_entity_id``; the
``drafts`` table has no workflow column.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from app.config import get_settings

log = logging.getLogger(__name__)

TRIGGER_TO_WORKFLOW = {
    "low_stock": "low_stock_reorder",
    "dormant_account": "dormant_account_reactivation",
    "overdue_invoice": "overdue_outreach",
}
MAX_DRAFTS_PER_RUN = 5
_MAX_ATTEMPTS = 3
_ALERT_MAX_AGE = timedelta(days=7)
_RUN_HISTORY = timedelta(days=30)

_CHECK_IN = {
    "en": {
        "subject": "Checking in from {company}",
        "body": (
            "Hello {customer},\n\n"
            "We have not received an order from you in a while and wanted to check in. "
            "Is there anything you need, or anything we could do better?\n\n"
            "Just reply to this email and we will be glad to help.\n\n"
            "Thank you,\n{company}"
        ),
    },
    "es": {
        "subject": "Un saludo de {company}",
        "body": (
            "Hola {customer}:\n\n"
            "Hace tiempo que no recibimos un pedido de su parte y queríamos saludarle. "
            "¿Necesita algo, o hay algo que podamos mejorar?\n\n"
            "Responda a este correo y con gusto le ayudaremos.\n\n"
            "Gracias,\n{company}"
        ),
    },
}


class NotYet(Exception):
    """No draft is possible now; try the same alert again on a later run."""


class NoDraftNeeded(Exception):
    """This alert should not produce a draft; record why and do not retry."""


def _rows(result) -> list[dict]:
    data = getattr(result, "data", None)
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _action_data(event: dict) -> dict:
    data = event.get("action_data")
    return data if isinstance(data, dict) else {}


def _content(draft: dict) -> dict:
    content = draft.get("content")
    return content if isinstance(content, dict) else {}


def pending_draft_for_alert(db, company_id: str, alert_id: str) -> Optional[dict]:
    """The pending draft already made from this alert, by a person or a workflow."""
    for draft in _rows(db.table("drafts").select("id,status,content")
                       .eq("company_id", company_id).eq("status", "pending").execute()):
        source = _content(draft).get("lola_source")
        if isinstance(source, dict) and str(source.get("item_id")) == str(alert_id):
            return draft
    return None


class AutoDrafter:
    """Creates workflow drafts for one company during one runner pass."""

    def __init__(self, db, company: dict, adapter_factory):
        self._db = db
        self._company = company
        self._company_id = company["id"]
        self._adapter_factory = adapter_factory
        self._collections: Optional[tuple[dict, str]] = None
        self._collections_failed = False

    async def run(self) -> int:
        """Draft for new alerts. Returns how many drafts were created."""
        created = 0
        for event in self._new_alerts():
            if created >= MAX_DRAFTS_PER_RUN:
                break
            try:
                created += await self._handle(event)
            except Exception as exc:
                log.warning("Automatic draft failed for alert %s: %s", event.get("id"), type(exc).__name__)
        return created

    def _new_alerts(self) -> list[dict]:
        now = datetime.now(timezone.utc)
        alerts = _rows(
            self._db.table("feed_events").select("*")
            .eq("company_id", self._company_id)
            .eq("is_dismissed", False)
            .eq("is_read", False)
            .in_("event_type", sorted(TRIGGER_TO_WORKFLOW))
            .gte("created_at", (now - _ALERT_MAX_AGE).isoformat())
            .order("created_at", desc=True).limit(200).execute()
        )
        if not alerts:
            return []
        attempts: dict[str, int] = {}
        for run in _rows(
            self._db.table("workflow_runs").select("status,trigger_data,started_at")
            .eq("company_id", self._company_id)
            .gte("started_at", (now - _RUN_HISTORY).isoformat())
            .order("started_at", desc=True).limit(1000).execute()
        ):
            data = run.get("trigger_data")
            alert_id = data.get("feed_event_id") if isinstance(data, dict) else None
            if alert_id:
                # A failed attempt is retried a few times; anything else is final.
                attempts[str(alert_id)] = attempts.get(str(alert_id), 0) + (
                    1 if run.get("status") == "failed" else _MAX_ATTEMPTS)
        # A person may already have made, and even reviewed, a draft from an alert.
        for draft in _rows(
            self._db.table("drafts").select("content").eq("company_id", self._company_id)
            .order("created_at", desc=True).limit(1000).execute()
        ):
            source = _content(draft).get("lola_source")
            if isinstance(source, dict) and source.get("item_id"):
                attempts[str(source["item_id"])] = _MAX_ATTEMPTS
        return [a for a in alerts if attempts.get(str(a.get("id")), 0) < _MAX_ATTEMPTS]

    async def _handle(self, event: dict) -> int:
        from app.actions.approval_queue import ApprovalQueue
        from app.workflows.engine import WorkflowEngine

        reason = None
        action_type, content = "", {}
        try:
            action_type, content = await self._build(event)
            if not await self._policy_allows(action_type, event):
                reason = "blocked_by_company_policy"
        except NotYet as exc:
            log.info("No automatic draft yet for alert %s: %s", event["id"], exc)
            return 0
        except NoDraftNeeded as exc:
            reason = str(exc)

        engine = WorkflowEngine(self._db, self._company_id)
        run_id = engine.start(TRIGGER_TO_WORKFLOW[event["event_type"]],
                              trigger_data={**_action_data(event), "feed_event_id": event["id"]})
        if reason:
            engine.advance(run_id, {"draft_created": False, "reason": reason})
            engine.resume_after_approval(run_id, approved=False)
            return 0
        try:
            content = {**content, "lola_source": {
                "item_source": "feed", "item_id": event["id"], "alert_type": event["event_type"]}}
            draft_id = await ApprovalQueue(self._db).enqueue(
                company_id=self._company_id, action_type=action_type, content=content)
        except Exception as exc:
            engine.fail(run_id, f"Draft could not be saved ({type(exc).__name__})")
            raise
        engine.advance(run_id, {"draft_created": True, "draft_id": draft_id},
                       awaiting_entity_id=draft_id)
        from app.utils.audit import write_audit_event
        write_audit_event(
            self._db, company_id=self._company_id, event_type="workflow_draft_created",
            action_class="draft",
            metadata={"draft_id": draft_id, "action_type": action_type, "workflow_run_id": run_id})
        log.info("Workflow run %s created draft %s", run_id, draft_id)
        return 1

    async def _policy_allows(self, action_type: str, event: dict) -> bool:
        from app.domain.contracts import ActionClass, ActionProposal
        from app.domain.policy import PolicyEngine
        try:
            decision = await PolicyEngine(self._company_id, self._db).evaluate(ActionProposal(
                action_type=action_type, action_class=ActionClass.DRAFT,
                description=f"Automatic draft from {event['event_type']} alert",
                company_id=self._company_id, requested_by="system",
                entity_id=event.get("entity_id") or None))
        except Exception as exc:
            raise NotYet("company policy could not be checked") from exc
        return decision.effect != "deny"

    # ── Draft contents ───────────────────────────────────────────────────────

    async def _build(self, event: dict) -> tuple[str, dict]:
        if event["event_type"] == "low_stock":
            return self._purchase_order(event)
        if event["event_type"] == "dormant_account":
            return self._check_in(event)
        return await self._payment_reminder(event)

    @property
    def _language(self) -> str:
        from app.i18n import is_spanish
        return "es" if is_spanish(self._company.get("preferred_language")) else "en"

    def _already_pending(self, action_type: str, key: str, value: str) -> bool:
        for draft in _rows(self._db.table("drafts").select("content")
                           .eq("company_id", self._company_id).eq("status", "pending")
                           .eq("action_type", action_type).execute()):
            content = _content(draft)
            context = content.get("lola_context")
            context = context if isinstance(context, dict) else {}
            if str(content.get(key) or context.get(key) or "") == value:
                return True
        return False

    def _purchase_order(self, event: dict) -> tuple[str, dict]:
        from app.actions.outbound_email import compose_purchase_order_email

        data = _action_data(event)
        item_id, product = str(data.get("item_id") or ""), str(data.get("product_name") or "").strip()
        if not item_id or not product:
            raise NoDraftNeeded("alert_has_no_product")
        if self._already_pending("purchase_order", "item_id", item_id):
            raise NoDraftNeeded("order_already_waiting")
        # The alert does not say how much to order, so the approver decides.
        content = {"item_id": item_id, "product_name": product, "qty": None, "notes": "",
                   "language": self._language}
        company_name = self._company.get("name")
        if company_name:
            content["company_name"] = company_name
        content.update(compose_purchase_order_email(
            product_name=product, qty=None, company_name=company_name, language=self._language))
        return "purchase_order", content

    def _check_in(self, event: dict) -> tuple[str, dict]:
        from app.intelligence.finance._money import clean_text

        data = _action_data(event)
        customer_id = str(data.get("customer_id") or "")
        name = clean_text(data.get("account_name"), 80)
        if not customer_id or not name:
            raise NoDraftNeeded("alert_has_no_customer")
        if self._already_pending("email_reply", "customer_id", customer_id):
            raise NoDraftNeeded("email_already_waiting")
        accounts = _rows(self._db.table("accounts").select("email")
                         .eq("company_id", self._company_id).eq("qb_customer_id", customer_id)
                         .limit(2).execute())
        # No address, or two possible ones: the approver fills it in.
        email = str(accounts[0].get("email") or "").strip() if len(accounts) == 1 else ""
        values = {"customer": name, "company": clean_text(self._company.get("name"), 80) or "our team"}
        template = _CHECK_IN[self._language]
        return "email_reply", {
            "to": email,
            "subject": template["subject"].format(**values),
            "body": template["body"].format(**values),
            "lola_context": {"account_name": name, "customer_id": customer_id,
                             "alert_type": "dormant_account"},
        }

    async def _payment_reminder(self, event: dict) -> tuple[str, dict]:
        from app.intelligence.finance.collection_reminders import draft_reminder, eligible_for_reminder

        if not get_settings().finance_collection_reminder_drafts_enabled:
            raise NotYet("payment reminder drafts are switched off")
        collections, currency = await self._load_collections()
        data = _action_data(event)
        customer_id = str(data.get("customer_id") or "")
        name = str(data.get("account_name") or "")
        matches = [r for r in collections["result"]["priorities"]
                   if (str(r["customer_id"]) == customer_id if customer_id
                       else name and r.get("customer_name") == name)]
        if len(matches) != 1:
            raise NoDraftNeeded("no_longer_overdue_or_customer_unclear")
        row = matches[0]
        eligible, reason = eligible_for_reminder(row)
        if not eligible:
            raise NoDraftNeeded(reason)
        customer_id = str(row["customer_id"])
        # One reminder covers every overdue invoice of that customer.
        if self._already_pending("draft_collection_reminder", "customer_id", customer_id):
            raise NoDraftNeeded("reminder_already_waiting")
        return "draft_collection_reminder", draft_reminder(
            row, language=self._language, currency=currency,
            company_name=self._company.get("name") or "",
            customer_email=collections["emails"].get(customer_id),
            overdue_invoice_count=collections["overdue_counts"].get(customer_id, 0),
            source_system=collections["source_system"], as_of=collections["result"]["as_of"])

    async def _load_collections(self) -> tuple[dict, str]:
        """Current overdue balances, read from QuickBooks at most once per pass."""
        if self._collections is not None:
            return self._collections
        if self._collections_failed:
            raise NotYet("QuickBooks balances are unavailable")
        from app.api.finance_planning import compute_collections, load_settings

        currency = load_settings(self._db, self._company_id).get("currency")
        if not currency:
            raise NotYet("the company currency is not confirmed")
        try:
            # Building the adapter may refresh the QuickBooks sign-in, which runs
            # its own event loop and so must happen outside this one.
            adapter = await asyncio.to_thread(self._adapter_factory, self._company)
            result = await compute_collections(
                adapter, tenant_id=self._company_id,
                currency=currency, today=date.today())
        except Exception as exc:
            self._collections_failed = True
            raise NotYet(f"QuickBooks balances are unavailable ({type(exc).__name__})") from exc
        self._collections = (result, currency)
        return self._collections


def close_reviewed_runs(db, company_id: str) -> int:
    """Finish runs whose draft a person has approved or rejected."""
    from app.workflows.engine import WorkflowEngine

    runs = [r for r in _rows(db.table("workflow_runs").select("id,awaiting_entity_id")
                             .eq("company_id", company_id).eq("status", "awaiting_approval")
                             .limit(200).execute()) if r.get("awaiting_entity_id")]
    if not runs:
        return 0
    drafts = {str(d["id"]): d.get("status") for d in _rows(
        db.table("drafts").select("id,status").eq("company_id", company_id)
        .in_("id", [r["awaiting_entity_id"] for r in runs]).execute())}
    engine = WorkflowEngine(db, company_id)
    closed = 0
    for run in runs:
        status = drafts.get(str(run["awaiting_entity_id"]))
        if status in ("approved", "edited_and_approved"):
            # Approval itself queued the email; its delivery is tracked there.
            engine.complete(run["id"], {"draft_id": run["awaiting_entity_id"], "outcome": "approved"})
        elif status == "rejected":
            engine.resume_after_approval(run["id"], approved=False)
        else:
            continue
        closed += 1
    return closed


def cancel_run_for_draft(db, company_id: str, draft_id: str) -> None:
    """Cancel the workflow waiting on this draft, if there is one."""
    from app.workflows.engine import WorkflowEngine

    for run in _rows(db.table("workflow_runs").select("id").eq("company_id", company_id)
                     .eq("awaiting_entity_id", draft_id).eq("status", "awaiting_approval")
                     .limit(5).execute()):
        WorkflowEngine(db, company_id).resume_after_approval(run["id"], approved=False)
