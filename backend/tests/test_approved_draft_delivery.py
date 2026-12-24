"""Approved drafts are sent once by the scheduled worker, safely.

End to end with fake providers only (no Gmail/Outlook/SendGrid call, no
database): approve API -> frozen, queued email -> worker -> fake mailbox ->
status written back + action_log record. The in-memory ledger below mirrors
the secretary_internal SQL functions of migration 20261222200000 (atomic
claim, claim token, bounded retry); the SQL itself is exercised against a
disposable PostgreSQL by scripts/test_approved_draft_delivery_integration.py.
"""
import asyncio
import copy
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api import actions
from app.safety.outbound_watchdog import Allowlist, OutboundWatchdog
from app.workflows import approved_email_worker as worker
from app.workflows.approved_email_worker import EmailNotSent, deliver_due_approved_emails

CO_A = "11111111-1111-1111-1111-111111111111"
CO_B = "22222222-2222-2222-2222-222222222222"
OWNER_A = "aaaaaaaa-0000-0000-0000-000000000001"
OWNER_B = "bbbbbbbb-0000-0000-0000-000000000001"


# ── Fakes ────────────────────────────────────────────────────────────────────

class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload, self._limit = db, table, [], "select", None, None

    def select(self, *_a, **_k):
        self.op = "select"
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def upsert(self, row, **_):
        return self.insert(row)

    def update(self, row):
        self.op, self.payload = "update", row
        return self

    def eq(self, col, val):
        self.filters.append(lambda r: r.get(col) == val)
        return self

    def in_(self, col, vals):
        vals = list(vals)
        self.filters.append(lambda r: r.get(col) in vals)
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, n):
        self._limit = n
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            new = self.payload if isinstance(self.payload, list) else [self.payload]
            rows.extend(copy.deepcopy(new))
            return MagicMock(data=new)
        hit = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in hit:
                r.update(self.payload)
        if self._limit is not None:
            hit = hit[: self._limit]
        return MagicMock(data=copy.deepcopy(hit))


class FakeDB:
    def __init__(self):
        self.tables = {
            "users": [
                {"id": OWNER_A, "company_id": CO_A, "role": "owner", "is_active": True,
                 "email": "owner@company-a.test"},
                {"id": OWNER_B, "company_id": CO_B, "role": "owner", "is_active": True,
                 "email": "owner@company-b.test"},
            ],
            "drafts": [], "feed_events": [], "action_log": [],
        }

    def table(self, name):
        return _Query(self, name)


class FakeLedger:
    """In-memory twin of the secretary_internal approve/claim/finish/retry functions."""

    def __init__(self, db, max_attempts=3):
        self.db, self.max_attempts = db, max_attempts
        self.executions: dict[str, dict] = {}
        self.lock = asyncio.Lock()

    async def approve_and_enqueue(self, company_id, draft_id, actor_id, expected_content,
                                  idempotency_key, edited_content=None, *, action_type=None,
                                  financial_disclosure_approved=False):
        draft = next(d for d in self.db.tables["drafts"]
                     if d["id"] == draft_id and d["company_id"] == company_id)
        assert action_type == draft["action_type"]
        assert draft["content"] == expected_content
        if draft["status"] != "pending":
            ex = next(e for e in self.executions.values() if e["draft_id"] == draft_id)
            return {"queued": False, "already_processed": True, "execution_id": ex["id"],
                    "status": draft["status"]}
        payload = edited_content if edited_content is not None else draft["content"]
        draft.update(status="approved" if edited_content is None else "edited_and_approved",
                     content=payload, reviewed_by=actor_id)
        ex_id = str(uuid.uuid4())
        self.executions[ex_id] = {
            "id": ex_id, "company_id": company_id, "draft_id": draft_id,
            "action_type": action_type, "state": "queued", "attempt": 0, "claim_token": None,
            "recipient": (payload.get("to") or payload.get("to_email")).strip(),
            "subject": payload.get("subject", ""), "body": payload["body"],
            "approved_by": actor_id, "financial_disclosure_approved": financial_disclosure_approved,
            "next_attempt_at": datetime.now(timezone.utc), "last_error_code": None,
            "provider": None, "provider_message_id": None,
        }
        return {"queued": True, "already_processed": False, "execution_id": ex_id,
                "status": draft["status"]}

    paused_companies: set = set()  # automation_controls.paused, as the SQL sees it

    async def list_due_emails(self, limit=25):
        now = datetime.now(timezone.utc)
        due = sorted((e for e in self.executions.values()
                      if e["state"] == "queued" and e["next_attempt_at"] <= now
                      and e["company_id"] not in self.paused_companies),
                     key=lambda e: e["next_attempt_at"])
        return [{"company_id": e["company_id"], "execution_id": e["id"]} for e in due][:limit]

    async def claim_outbound_email(self, company_id, execution_id, worker_id, staging_recipient=None):
        async with self.lock:  # the SQL UPDATE ... WHERE state='queued' is atomic
            e = self.executions.get(execution_id)
            if not e or e["company_id"] != company_id or e["state"] != "queued":
                return {"claimed": False}
            e.update(state="running", attempt=e["attempt"] + 1, claim_token=str(uuid.uuid4()))
            return {"claimed": True, "claim_token": e["claim_token"], "attempt": e["attempt"],
                    "recipient": e["recipient"], "subject": e["subject"], "body": e["body"],
                    "payload_sha256": "0" * 64, "draft_id": e["draft_id"],
                    "action_type": e["action_type"], "approved_by": e["approved_by"],
                    "financial_disclosure_approved": e["financial_disclosure_approved"],
                    "max_attempts": self.max_attempts}

    async def finish_outbound_email(self, company_id, execution_id, claim_token, outcome, *,
                                    error_code=None, reason=None, provider=None,
                                    provider_message_id=None):
        e = self.executions[execution_id]
        if e["company_id"] != company_id or e["state"] != "running" or e["claim_token"] != claim_token:
            return False
        e.update(state=outcome, last_error_code=error_code, provider=provider,
                 provider_message_id=provider_message_id)
        return True

    async def retry_outbound_email_later(self, company_id, execution_id, claim_token, *,
                                         error_code, reason, delay_seconds):
        e = self.executions[execution_id]
        if e["state"] != "running" or e["claim_token"] != claim_token:
            return {"requeued": False, "finalized": False}
        if e["attempt"] >= self.max_attempts:
            await self.finish_outbound_email(company_id, execution_id, claim_token, "failed",
                                             error_code=error_code, reason=reason)
            return {"requeued": False, "finalized": True, "state": "failed"}
        e.update(state="queued", claim_token=None, last_error_code=error_code,
                 next_attempt_at=datetime.now(timezone.utc) + timedelta(seconds=delay_seconds))
        return {"requeued": True, "finalized": False}

    def make_due(self):
        for e in self.executions.values():
            e["next_attempt_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)


class Switch:
    def __init__(self, paused=False, companies=()):
        self.paused, self.companies = paused, set(companies)

    def is_paused(self, company_id):
        return self.paused or company_id in self.companies


class Counter:
    def __init__(self):
        self.n = 0

    def increment(self, key):
        self.n += 1
        return self.n


class Mailbox:
    def __init__(self, error=None):
        self.sent, self.error = [], error

    async def __call__(self, *, company_id, to, subject, body):
        if self.error is not None:
            self.sent.append(("attempt", to))
            raise self.error
        self.sent.append((company_id, to, subject, body))
        return {"provider": "gmail", "message_id": f"fake-{len(self.sent)}"}


def allow(*addresses, domains=()):
    def loader(db, company_id):
        return Allowlist(frozenset(addresses), frozenset(domains), frozenset(), frozenset())
    return loader


def watchdog(db, switch, *addresses, domains=()):
    return OutboundWatchdog(db, kill_switch=switch, allowlist_loader=allow(*addresses, domains=domains),
                            counter=Counter())


DRAFTS = {
    "email_reply": {"to": "buyer@customer.test", "subject": "Re: your order",
                    "body": "Your order ships Tuesday."},
    "purchase_order": None,  # rendered below
    "draft_collection_reminder": {
        "kind": "collection_reminder", "to_email": "ap@customer.test",
        "subject": "Friendly reminder: open balance with Acme",
        "body": "Our records show 2 invoice(s) past due, totaling USD 1,250.00.",
        "external_send_authorized": False,
    },
}


def _po_content(to="orders@supplier.test"):
    from app.actions.outbound_email import compose_purchase_order_email
    content = {"item_id": "SKU-1", "product_name": "Gin 750ml", "qty": 24, "notes": "Rush"}
    content.update(compose_purchase_order_email(product_name="Gin 750ml", qty=24, notes="Rush",
                                                supplier_email=to, company_name="Acme"))
    return content


def add_draft(db, action_type, company_id=CO_A, content=None):
    if content is None:
        content = _po_content() if action_type == "purchase_order" else copy.deepcopy(DRAFTS[action_type])
    draft_id = str(uuid.uuid4())
    db.tables["drafts"].append({"id": draft_id, "company_id": company_id, "action_type": action_type,
                                "content": content, "status": "pending"})
    return draft_id


async def approve(db, ledger, draft_id, *, company_id=CO_A, sub=OWNER_A, body=None, confirm=True):
    body = (body or actions.ApprovalRequest()).model_copy(update={"recipient_approved": confirm})
    with patch.object(actions, "_execution_policy_effect", new=AsyncMock(return_value="allow")), \
         patch.object(actions.PostgresDurableGateway, "from_environment", return_value=ledger), \
         patch.object(actions, "write_audit_event"):
        return await actions.approve_draft(
            draft_id, body,
            user={"company_id": company_id, "sub": sub}, db=db, adapter=MagicMock())


async def run_worker(db, ledger, mailbox, *, switch=None, allowed=(), domains=(), worker_id="w1"):
    switch = switch or Switch()
    return await deliver_due_approved_emails(
        gateway=ledger, db=db, worker_id=worker_id, send_email=mailbox,
        watchdog=watchdog(db, switch, *allowed, domains=domains), kill_switch=switch)


@pytest.fixture(autouse=True)
def _durable_default(monkeypatch):
    monkeypatch.delenv("SECRETARYAI_DURABLE_APPROVAL_ENABLED", raising=False)


# ── End to end per draft type ────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("action_type", ["email_reply", "purchase_order", "draft_collection_reminder"])
async def test_each_draft_type_is_approved_then_sent_exactly_once(action_type):
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    draft_id = add_draft(db, action_type)
    expected = copy.deepcopy(next(d for d in db.tables["drafts"] if d["id"] == draft_id)["content"])

    result = await approve(db, ledger, draft_id)
    assert result["execution_status"] == "queued"
    assert mailbox.sent == []  # approval never sends inline

    summary = await run_worker(db, ledger, mailbox, domains=("customer.test", "supplier.test"))
    assert summary["sent"] == 1
    to = expected.get("to") or expected.get("to_email")
    assert mailbox.sent == [(CO_A, to, expected["subject"], expected["body"])]
    execution = ledger.executions[result["execution_id"]]
    assert execution["state"] == "completed" and execution["provider"] == "gmail"
    sends = [r for r in db.tables["action_log"] if r["action_type"] == "approved_email_send"]
    assert [r["status"] for r in sends] == ["executed"]
    assert sends[0]["approved_by"] == OWNER_A
    assert any(r["actor"] == "outbound_watchdog" and r["status"] == "approved" for r in db.tables["action_log"])

    # Running again (or a duplicate approval) never sends a second time.
    again = await approve(db, ledger, draft_id)
    assert again["already_processed"] is True
    summary = await run_worker(db, ledger, mailbox, domains=("customer.test", "supplier.test"))
    assert summary["sent"] == 0 and len(mailbox.sent) == 1


@pytest.mark.asyncio
async def test_approval_queues_by_default_and_env_kill_switch_refuses(monkeypatch):
    db = FakeDB()
    ledger = FakeLedger(db)
    draft_id = add_draft(db, "email_reply")
    monkeypatch.setenv("SECRETARYAI_DURABLE_APPROVAL_ENABLED", "0")
    with pytest.raises(HTTPException) as err:
        await approve(db, ledger, draft_id)
    assert err.value.status_code == 409 and ledger.executions == {}
    monkeypatch.delenv("SECRETARYAI_DURABLE_APPROVAL_ENABLED")
    assert (await approve(db, ledger, draft_id))["execution_status"] == "queued"


# ── Safety layers ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_company_kill_switch_on_means_not_sent_and_kept_queued():
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    result = await approve(db, ledger, add_draft(db, "email_reply"))
    summary = await run_worker(db, ledger, mailbox, switch=Switch(paused=True), domains=("customer.test",))
    assert summary["paused"] == 1 and mailbox.sent == []
    execution = ledger.executions[result["execution_id"]]
    assert execution["state"] == "queued" and execution["attempt"] == 0
    # Once the owner resumes automation, the approved email goes out once.
    summary = await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert summary["sent"] == 1 and len(mailbox.sent) == 1


@pytest.mark.asyncio
async def test_recipient_not_on_allowlist_is_blocked_recorded_and_approver_told():
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    result = await approve(db, ledger, add_draft(db, "email_reply"))
    summary = await run_worker(db, ledger, mailbox, domains=("someone-else.test",))
    assert summary["failed"] == 1 and mailbox.sent == []
    execution = ledger.executions[result["execution_id"]]
    assert execution["state"] == "failed" and execution["last_error_code"] == "not_allowlisted"
    blocked = [r for r in db.tables["action_log"] if r["actor"] == "outbound_watchdog"]
    assert blocked and blocked[0]["status"] == "blocked"
    assert any(r["action_type"] == "approved_email_send" and r["status"] == "failed"
               for r in db.tables["action_log"])
    assert db.tables["feed_events"][0]["event_type"] == "approved_email_not_sent"


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [
    "You owe $1,250.00.",
    "Please find your invoice attached.",       # keyword only, no amount
    "Your account is past due.",
])
async def test_financial_details_need_consent_at_approval_then_send_once(body):
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    content = {"to": "buyer@customer.test", "subject": "Your account", "body": body}
    draft_id = add_draft(db, "email_reply", content=dict(content))
    with pytest.raises(HTTPException) as err:
        await approve(db, ledger, draft_id)
    assert err.value.status_code == 422
    assert err.value.detail["code"] == "financial_consent_required"
    assert err.value.detail["recipient"] == "buyer@customer.test"
    assert ledger.executions == {}
    assert next(d for d in db.tables["drafts"] if d["id"] == draft_id)["status"] == "pending"

    queued = await approve(db, ledger, draft_id,
                           body=actions.ApprovalRequest(financial_disclosure_approved=True))
    assert queued["execution_status"] == "queued"
    await run_worker(db, ledger, mailbox, domains=("customer.test",))
    await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert ledger.executions[queued["execution_id"]]["state"] == "completed"
    assert mailbox.sent == [(CO_A, "buyer@customer.test", "Your account", body)]


@pytest.mark.asyncio
async def test_financial_details_to_a_team_member_need_no_consent():
    db = FakeDB()
    ledger = FakeLedger(db)
    content = {"to": "owner@company-a.test", "subject": "AR", "body": "Invoice 12 is past due."}
    result = await approve(db, ledger, add_draft(db, "email_reply", content=content))
    assert result["execution_status"] == "queued"


@pytest.mark.asyncio
async def test_worker_still_blocks_financial_details_frozen_without_consent():
    # Defence in depth: an email frozen without consent (for example one
    # approved before this check existed) is still held back by the watchdog.
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    content = {"to": "buyer@customer.test", "subject": "Balance", "body": "Your invoice is attached."}
    draft_id = add_draft(db, "email_reply", content=dict(content))
    queued = await ledger.approve_and_enqueue(CO_A, draft_id, OWNER_A, content, f"approved-draft:{draft_id}",
                                              action_type="email_reply")
    await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert ledger.executions[queued["execution_id"]]["last_error_code"] == "financial_not_approved"
    assert mailbox.sent == []


@pytest.mark.asyncio
async def test_approver_who_lost_permission_before_send_blocks_the_send():
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    result = await approve(db, ledger, add_draft(db, "email_reply"))
    db.tables["users"][0]["role"] = "sales_rep"
    await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert mailbox.sent == []
    assert ledger.executions[result["execution_id"]]["last_error_code"] == "approver_not_authorized"


@pytest.mark.asyncio
async def test_provider_refusal_retries_with_backoff_then_fails_and_tells_approver():
    db = FakeDB()
    mailbox = Mailbox(error=EmailNotSent("provider_rejected"))
    ledger = FakeLedger(db, max_attempts=3)
    result = await approve(db, ledger, add_draft(db, "email_reply"))
    execution = ledger.executions[result["execution_id"]]

    first = await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert first["retrying"] == 1 and execution["state"] == "queued"
    assert execution["next_attempt_at"] > datetime.now(timezone.utc) + timedelta(minutes=4)
    not_yet = await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert not_yet["due"] == 0  # backoff respected

    ledger.make_due()
    await run_worker(db, ledger, mailbox, domains=("customer.test",))
    ledger.make_due()
    last = await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert last["failed"] == 1
    assert execution["state"] == "failed" and execution["last_error_code"] == "provider_rejected"
    assert len(mailbox.sent) == 3  # bounded: exactly max_attempts tries
    assert [e["event_type"] for e in db.tables["feed_events"]] == ["approved_email_not_sent"]
    ledger.make_due()
    assert (await run_worker(db, ledger, mailbox, domains=("customer.test",)))["due"] == 0


def test_worker_approver_roles_match_rbac_and_sql():
    from pathlib import Path
    from app.auth.rbac import ROLE_PERMISSIONS
    assert worker.APPROVER_ROLES == {r for r, p in ROLE_PERMISSIONS.items() if "approve_actions" in p}
    sql = (Path(__file__).resolve().parents[1] / "supabase" / "migrations"
           / "20261222200000_approved_draft_email_delivery.sql").read_text()
    assert "role IN ('owner','manager')" in sql


@pytest.mark.asyncio
@pytest.mark.parametrize("database_knows_pause", [True, False])
async def test_paused_company_cannot_starve_other_companies(database_knows_pause):
    """30 waiting emails of a paused company are due first; another company's still goes out."""
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    ledger.paused_companies = {CO_B} if database_knows_pause else set()
    paused_ids = []
    for _ in range(30):
        content = {"to": "buyer@other.test", "subject": "Hi", "body": "Thanks for the order."}
        draft_id = add_draft(db, "email_reply", company_id=CO_B, content=content)
        paused_ids.append((await approve(db, ledger, draft_id, company_id=CO_B, sub=OWNER_B))["execution_id"])
    ledger.make_due()  # all 30 are older than the active company's email
    active = await approve(db, ledger, add_draft(db, "email_reply"))

    switch = Switch(companies={CO_B})
    summary = await run_worker(db, ledger, mailbox, switch=switch, domains=("customer.test", "other.test"))
    assert ledger.executions[active["execution_id"]]["state"] == "completed"
    assert summary["sent"] == 1 and mailbox.sent[0][1] == "buyer@customer.test"
    assert all(ledger.executions[i]["state"] == "queued" and ledger.executions[i]["attempt"] == 0
               for i in paused_ids)

    # The owner resumes automation: the waiting emails now go out, once each.
    ledger.paused_companies = set()
    for _ in range(2):
        await run_worker(db, ledger, mailbox, domains=("customer.test", "other.test"))
    assert all(ledger.executions[i]["state"] == "completed" for i in paused_ids)
    assert len(mailbox.sent) == 31


def test_retry_backoff_grows_and_is_capped():
    delays = [worker.retry_delay_seconds(n) for n in (1, 2, 3, 4, 10)]
    assert delays[:4] == [300, 900, 2700, 8100] and delays[-1] == 6 * 3600


@pytest.mark.asyncio
async def test_uncertain_provider_outcome_is_never_resent():
    db = FakeDB()
    mailbox = Mailbox(error=TimeoutError("acknowledgement lost"))
    ledger = FakeLedger(db)
    result = await approve(db, ledger, add_draft(db, "email_reply"))
    summary = await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert summary["needs_check"] == 1
    assert ledger.executions[result["execution_id"]]["state"] == "needs_reconciliation"
    ledger.make_due()
    await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert len(mailbox.sent) == 1


@pytest.mark.asyncio
async def test_two_workers_at_once_send_only_once():
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    await approve(db, ledger, add_draft(db, "draft_collection_reminder"))
    switch = Switch()
    runs = await asyncio.gather(*[
        deliver_due_approved_emails(
            gateway=ledger, db=db, worker_id=f"w{i}", send_email=mailbox,
            watchdog=watchdog(db, switch, domains=("customer.test",)), kill_switch=switch)
        for i in range(2)
    ])
    assert sum(r["sent"] for r in runs) == 1 and len(mailbox.sent) == 1


@pytest.mark.asyncio
async def test_other_company_cannot_approve_or_see_a_draft():
    db = FakeDB()
    ledger = FakeLedger(db)
    draft_id = add_draft(db, "email_reply", company_id=CO_A)
    with pytest.raises(HTTPException) as err:
        await approve(db, ledger, draft_id, company_id=CO_B, sub=OWNER_B)
    assert err.value.status_code == 404 and ledger.executions == {}
    await approve(db, ledger, draft_id)
    with patch("app.safety.kill_switch.KillSwitch.is_paused", return_value=False):
        other = await actions.recent_approved_drafts(user={"company_id": CO_B, "sub": OWNER_B}, db=db)
    assert other["items"] == []


# ── Approval-time checks ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_reminder_without_customer_email_asks_for_it_then_sends_edit():
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    content = {**DRAFTS["draft_collection_reminder"], "to_email": None, "recipient_missing": True}
    draft_id = add_draft(db, "draft_collection_reminder", content=content)
    with pytest.raises(HTTPException) as err:
        await approve(db, ledger, draft_id)
    assert err.value.status_code == 422 and err.value.detail["code"] == "recipient_missing"
    edited = {**content, "to": "ap@customer.test"}
    result = await approve(db, ledger, draft_id,
                           body=actions.ApprovalRequest(edited_content=edited))
    assert result["status"] == "edited_and_approved"
    await run_worker(db, ledger, mailbox, domains=("customer.test",))
    assert mailbox.sent[0][1] == "ap@customer.test"


@pytest.mark.asyncio
async def test_editing_a_po_quantity_rerenders_the_supplier_email():
    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    draft_id = add_draft(db, "purchase_order")
    original = next(d for d in db.tables["drafts"] if d["id"] == draft_id)["content"]
    await approve(db, ledger, draft_id,
                  body=actions.ApprovalRequest(edited_content={**original, "qty": 36}))
    await run_worker(db, ledger, mailbox, domains=("supplier.test",))
    _, to, subject, body = mailbox.sent[0]
    assert to == "orders@supplier.test" and "36 x Gin 750ml" in subject and "Quantity: 36" in body


@pytest.mark.asyncio
async def test_po_draft_endpoint_renders_supplier_email_for_review():
    db = FakeDB()
    db.tables["companies"] = [{"id": CO_A, "name": "Acme"}]
    with patch("app.api.actions.ApprovalQueue") as queue:
        queue.return_value.enqueue = AsyncMock(return_value="d1")
        await actions.draft_purchase_order(
            body=actions.DraftPORequest(item_id="SKU-1", product_name="Gin", qty=6,
                                        supplier_email="orders@supplier.test"),
            user={"company_id": CO_A, "sub": OWNER_A}, db=db)
    content = queue.return_value.enqueue.await_args.kwargs["content"]
    assert content["to"] == "orders@supplier.test" and "Quantity: 6" in content["body"]
    assert content["body"].endswith("Acme")
    with pytest.raises(HTTPException):
        await actions.draft_purchase_order(
            body=actions.DraftPORequest(item_id="SKU-1", product_name="Gin", qty=6,
                                        supplier_email="a@b.test, c@d.test"),
            user={"company_id": CO_A, "sub": OWNER_A}, db=db)


# ── Status shown to the approver ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_recent_endpoint_reports_sent_failed_and_retrying():
    db = FakeDB()
    ledger = FakeLedger(db)
    sent = await approve(db, ledger, add_draft(db, "email_reply"))
    await run_worker(db, ledger, Mailbox(), domains=("customer.test",))
    blocked = await approve(db, ledger, add_draft(db, "purchase_order"))
    await run_worker(db, ledger, Mailbox(), domains=("customer.test",))
    queued = await approve(db, ledger, add_draft(db, "draft_collection_reminder"))

    executions = [
        {"id": e["id"], "draft_id": e["draft_id"], "state": e["state"], "attempt": e["attempt"],
         "last_error_code": e["last_error_code"], "company_id": e["company_id"]}
        for e in ledger.executions.values()
    ]
    db.tables["agent_executions"] = executions
    with patch("app.safety.kill_switch.KillSwitch.is_paused", return_value=False):
        out = await actions.recent_approved_drafts(user={"company_id": CO_A, "sub": OWNER_A}, db=db)
    by_status = {i["draft_id"]: i for i in out["items"]}
    ids = {k: ledger.executions[v["execution_id"]]["draft_id"] for k, v in
           {"sent": sent, "blocked": blocked, "queued": queued}.items()}
    assert by_status[ids["sent"]]["delivery_status"] == "sent"
    assert by_status[ids["blocked"]]["delivery_status"] == "failed"
    assert by_status[ids["blocked"]]["reason_code"] == "not_allowlisted"
    assert by_status[ids["queued"]]["delivery_status"] == "queued"
    assert out["automation_paused"] is False


def test_delivery_status_mapping():
    status = actions._delivery_status
    assert status(None, False) == "not_queued"
    assert status({"state": "queued", "attempt": 0}, True) == "paused"
    assert status({"state": "queued", "attempt": 2}, False) == "retrying"
    assert status({"state": "needs_reconciliation"}, False) == "needs_check"


# ── Production wiring ────────────────────────────────────────────────────────

def test_beat_schedule_runs_the_delivery_worker():
    import celery_app
    entry = celery_app.app.conf.beat_schedule["approved-email-delivery"]
    assert entry["task"] == "tasks.approved_email_delivery.deliver_due"
    assert "tasks.approved_email_delivery" in celery_app.app.conf.include
    import tasks.approved_email_delivery as task_module
    assert task_module.deliver_due.name == entry["task"]


@pytest.mark.parametrize("env,expected", [
    ({}, (False, None)),
    ({"SECRETARYAI_DEPLOYMENT_ENV": "production"}, (False, None)),
    ({"SECRETARYAI_DEPLOYMENT_ENV": "production", "SECRETARYAI_EMAIL_DELIVERY_MODE": "live",
      "SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED": "1"}, (True, None)),
    ({"SECRETARYAI_DEPLOYMENT_ENV": "ci", "SECRETARYAI_EMAIL_DELIVERY_MODE": "live",
      "SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED": "1"}, (False, None)),
    ({"SECRETARYAI_DEPLOYMENT_ENV": "staging", "SECRETARYAI_EMAIL_DELIVERY_MODE": "live",
      "SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED": "1"}, (False, None)),
    ({"SECRETARYAI_DEPLOYMENT_ENV": "staging", "SECRETARYAI_EMAIL_DELIVERY_MODE": "live",
      "SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED": "1", "SECRETARYAI_STAGING_EMAIL_PILOT_ENABLED": "1",
      "SECRETARYAI_STAGING_EMAIL_RECIPIENT": "qa@example.test"}, (True, "qa@example.test")),
])
def test_worker_only_sends_where_the_server_is_set_up_for_it(monkeypatch, env, expected):
    from tasks.approved_email_delivery import delivery_target
    for key in ("SECRETARYAI_DEPLOYMENT_ENV", "SECRETARYAI_EMAIL_DELIVERY_MODE",
                "SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED", "SECRETARYAI_STAGING_EMAIL_PILOT_ENABLED",
                "SECRETARYAI_STAGING_EMAIL_RECIPIENT"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert delivery_target()[:2] == expected


def test_disabled_server_never_touches_the_ledger(monkeypatch):
    import tasks.approved_email_delivery as task_module
    monkeypatch.delenv("SECRETARYAI_EMAIL_DELIVERY_MODE", raising=False)
    with patch("app.workflows.execution_gateway.PostgresDurableGateway.from_environment") as gw, \
         patch("tasks.base.task_lock") as lock:
        lock.return_value.__enter__.return_value = True
        out = task_module.deliver_due.run()
    assert out["skipped"] is True
    gw.assert_not_called()


class _Adapter:
    def __init__(self, provider, error=None):
        self.provider, self.error, self.calls = provider, error, 0

    def email_provider(self):
        return self.provider

    async def send_email_reply(self, *, to, subject, body):
        self.calls += 1
        if self.error:
            raise self.error
        return {"status": "sent", "message_id": "m1"}


class _HTTPError(Exception):
    def __init__(self, status):
        self.response = MagicMock(status_code=status)


@pytest.mark.asyncio
async def test_company_mailbox_sender_classifies_provider_answers(monkeypatch):
    monkeypatch.setenv("SECRETARYAI_EMAIL_DELIVERY_MODE", "live")
    monkeypatch.setenv("SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED", "1")
    db = FakeDB()
    db.tables["companies"] = [{"id": CO_A}]

    def send_with(adapter):
        return worker.company_mailbox_sender(db, lambda company: adapter)

    ok = await send_with(_Adapter("outlook"))(company_id=CO_A, to="a@b.test", subject="s", body="b")
    assert ok == {"provider": "outlook", "message_id": "m1"}
    with pytest.raises(EmailNotSent) as none:
        await send_with(_Adapter(None))(company_id=CO_A, to="a@b.test", subject="s", body="b")
    assert none.value.code == "no_mailbox"
    with pytest.raises(EmailNotSent) as refused:
        await send_with(_Adapter("gmail", _HTTPError(429)))(company_id=CO_A, to="a@b.test", subject="s", body="b")
    assert refused.value.code == "provider_rejected"
    with pytest.raises(_HTTPError):  # a 5xx may have been accepted: not "not sent"
        await send_with(_Adapter("gmail", _HTTPError(502)))(company_id=CO_A, to="a@b.test", subject="s", body="b")
    with pytest.raises(EmailNotSent) as other_company:
        await send_with(_Adapter("gmail"))(company_id=CO_B, to="a@b.test", subject="s", body="b")
    assert other_company.value.code == "mailbox_unavailable"


def test_migration_is_additive_tenant_scoped_and_least_privilege():
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[1] / "supabase" / "migrations"
           / "20261222200000_approved_draft_email_delivery.sql").read_text()
    code = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    import re
    assert "ENABLE ROW LEVEL SECURITY" in code and re.search(r"company_id\s+UUID NOT NULL", code)
    assert "USING (company_id = ((auth.jwt() ->> 'company_id'))::uuid)" in code
    assert "FROM PUBLIC, anon, authenticated, service_role, secretary_executor" in code
    assert "GRANT SELECT ON TABLE public.agent_execution_deliveries TO authenticated, service_role;" in code
    for forbidden in ("TRUNCATE", "DROP TABLE", "DELETE FROM", "GRANT ALL", "BYPASSRLS"):
        assert forbidden not in code.upper(), forbidden
    assert "TO secretary_executor;" in code
    assert "FROM PUBLIC, anon, authenticated, service_role;" in code
    assert code.count("SECURITY DEFINER") == code.count("SET search_path=pg_catalog,public,pg_temp") - 1


@pytest.mark.asyncio
async def test_first_email_to_an_address_is_confirmed_once_then_remembered():
    from app.safety.outbound_watchdog import load_allowlist

    db, mailbox = FakeDB(), Mailbox()
    ledger = FakeLedger(db)
    first = add_draft(db, "email_reply")
    with pytest.raises(HTTPException) as error:
        await approve(db, ledger, first, confirm=False)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "recipient_confirmation_required"
    assert error.value.detail["recipient"] == "buyer@customer.test"
    assert not db.tables.get("outbound_recipient_allowlist") and not ledger.executions

    await approve(db, ledger, first)
    assert load_allowlist(db, CO_A).addresses == {"buyer@customer.test"}
    # The real allowlist, not a stand-in, now lets the email out.
    second = add_draft(db, "email_reply")
    await approve(db, ledger, second, confirm=False)
    assert len(db.tables["outbound_recipient_allowlist"]) == 1
    # Another company still has to confirm for itself.
    assert load_allowlist(db, "someone-else").addresses == frozenset()


@pytest.mark.asyncio
async def test_a_draft_past_its_date_cannot_be_approved():
    db = FakeDB()
    draft_id = add_draft(db, "draft_collection_reminder")
    db.tables["drafts"][-1]["expires_at"] = "2026-01-01T00:00:00+00:00"
    with pytest.raises(HTTPException) as error:
        await approve(db, FakeLedger(db), draft_id)
    assert error.value.status_code == 409 and "too old" in error.value.detail
