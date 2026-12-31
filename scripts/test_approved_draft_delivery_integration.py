"""Approved-draft email delivery against a disposable PostgreSQL (migration 20261222200000).

NO email provider, Supabase project, staging or production service is
contacted: the mailbox is a fake that only counts calls. Must only run against
a disposable localhost 'sai' database that already has the V10-V15 execution
ledger and migration 20261222200000 applied, with secretary_executor given a
throwaway LOGIN password (see .github/workflows/ci.yml).
"""
import asyncio
import json
import os

import asyncpg

from app.safety.outbound_watchdog import WatchdogVerdict
from app.workflows.approved_email_worker import EmailNotSent, deliver_due_approved_emails
from app.workflows.execution_gateway import ExecutionDatabaseUnavailable, PostgresDurableGateway


class _Rows:
    def __init__(self, data):
        self.data = data


class _OwnerOnlyDB:
    """Stand-in for the Supabase client: the approver is an active owner."""

    def __init__(self):
        self.inserted = []

    def table(self, name):
        db = self

        class Q:
            def select(self, *a, **k):
                return self

            def eq(self, *a, **k):
                return self

            def limit(self, *a, **k):
                return self

            def insert(self, row):
                db.inserted.append((name, row))
                return self

            def execute(self):
                return _Rows([{"role": "owner", "is_active": True}] if name == "users" else [])
        return Q()


class _Allow:
    def check(self, message):
        return WatchdogVerdict(True)


class _Running:
    def is_paused(self, company_id):
        return False


async def _expect_error(coro, label):
    try:
        await coro
    except (ExecutionDatabaseUnavailable, asyncpg.PostgresError):
        return
    raise AssertionError(f"{label} was not refused")


async def main() -> None:
    if (os.environ.get("SECRETARYAI_TEST_DATABASE_ONLY") != "1"
            or os.environ.get("PGHOST") not in ("localhost", "127.0.0.1")
            or os.environ.get("PGDATABASE") != "sai"):
        raise RuntimeError("Refusing non-disposable execution test database")

    admin = await asyncpg.connect(
        host=os.environ["PGHOST"], port=int(os.environ.get("PGPORT", "5432")),
        user=os.environ["PGUSER"], password=os.environ.get("PGPASSWORD"),
        database=os.environ["PGDATABASE"],
    )
    try:
        # Privileges: only secretary_executor may call the new functions, and
        # no client role can write or truncate the delivery table.
        for role in ("anon", "authenticated", "service_role"):
            for fn in ("approve_and_queue_outbound_email(uuid,uuid,uuid,jsonb,text,jsonb,boolean)",
                       "list_due_outbound_emails(integer)",
                       "claim_outbound_email(uuid,uuid,text,text)",
                       "finish_outbound_email(uuid,uuid,uuid,text,text,text,text,text)",
                       "retry_outbound_email_later(uuid,uuid,uuid,text,text,integer)"):
                assert not await admin.fetchval(
                    "SELECT has_function_privilege($1, $2, 'EXECUTE')",
                    role, f"secretary_internal.{fn}"), f"{role} can execute {fn}"
            for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not await admin.fetchval(
                    "SELECT has_table_privilege($1, 'public.agent_execution_deliveries', $2)",
                    role, priv), f"{role} has {priv} on agent_execution_deliveries"
        assert await admin.fetchval(
            "SELECT relrowsecurity FROM pg_class WHERE oid='public.agent_execution_deliveries'::regclass")

        company_a = await admin.fetchval("INSERT INTO companies(name) VALUES('Delivery Tenant A') RETURNING id")
        company_b = await admin.fetchval("INSERT INTO companies(name) VALUES('Delivery Tenant B') RETURNING id")
        owner_a = await admin.fetchval(
            "INSERT INTO users(company_id,email,hashed_password,role) VALUES($1,$2,'test-only','owner') RETURNING id",
            company_a, f"owner-a-{company_a}@example.test")
        owner_b = await admin.fetchval(
            "INSERT INTO users(company_id,email,hashed_password,role) VALUES($1,$2,'test-only','owner') RETURNING id",
            company_b, f"owner-b-{company_b}@example.test")
        contents = {
            "email_reply": {"to": "buyer@customer.test", "subject": "Re: order", "body": "Ships Tuesday."},
            "purchase_order": {"item_id": "SKU-1", "product_name": "Gin", "qty": 24,
                               "to": "orders@supplier.test", "subject": "Purchase order: 24 x Gin",
                               "body": "Please accept this purchase order."},
            "draft_collection_reminder": {"to_email": "ap@customer.test", "subject": "Reminder",
                                          "body": "2 invoices past due."},
        }
        drafts = {}
        for action_type, content in contents.items():
            drafts[action_type] = await admin.fetchval(
                "INSERT INTO drafts(company_id,created_by,action_type,content,status) "
                "VALUES($1,'ai',$2,$3::jsonb,'pending') RETURNING id",
                company_a, action_type, json.dumps(content))

        gateway = PostgresDurableGateway.from_environment()

        # Another company's owner cannot approve company A's draft.
        await _expect_error(gateway.approve_and_enqueue(
            str(company_a), str(drafts["email_reply"]), str(owner_b),
            contents["email_reply"], "x-company", action_type="email_reply"), "cross-company approval")
        await _expect_error(gateway.approve_and_enqueue(
            str(company_b), str(drafts["email_reply"]), str(owner_b),
            contents["email_reply"], "x-company-2", action_type="email_reply"), "foreign draft id")

        executions = {}
        for action_type, draft_id in drafts.items():
            out = await gateway.approve_and_enqueue(
                str(company_a), str(draft_id), str(owner_a), contents[action_type],
                f"approved-draft:{draft_id}", action_type=action_type,
                financial_disclosure_approved=action_type == "draft_collection_reminder")
            assert out["queued"] is True, out
            executions[action_type] = out["execution_id"]
        again = await gateway.approve_and_enqueue(
            str(company_a), str(drafts["email_reply"]), str(owner_a),
            contents["email_reply"], f"approved-draft:{drafts['email_reply']}", action_type="email_reply")
        assert again["queued"] is False and again["already_processed"] is True

        # The frozen payload cannot be changed after approval.
        try:
            await admin.execute("UPDATE agent_execution_email_payloads SET body='changed' WHERE execution_id=$1",
                                executions["email_reply"])
        except asyncpg.PostgresError:
            pass
        else:
            raise AssertionError("approved payload was rewritten")

        due = await gateway.list_due_emails(10)
        assert {d["execution_id"] for d in due} >= set(map(str, executions.values()))

        # Atomic claim: a second worker never wins the same email.
        reminder = str(executions["draft_collection_reminder"])
        first = await gateway.claim_outbound_email(str(company_a), reminder, "worker-1")
        second = await gateway.claim_outbound_email(str(company_a), reminder, "worker-2")
        await _expect_error(gateway.claim_outbound_email(
            str(company_b), str(executions["email_reply"]), "w"), "cross-company claim")
        assert first["claimed"] and not second["claimed"]
        assert first["recipient"] == "ap@customer.test" and first["financial_disclosure_approved"] is True
        assert first["action_type"] == "draft_collection_reminder" and first["approved_by"] == str(owner_a)

        # A requeue that keeps the claim is refused by the guard trigger.
        try:
            await admin.execute("UPDATE agent_executions SET state='queued' WHERE id=$1", reminder)
        except asyncpg.PostgresError:
            pass
        else:
            raise AssertionError("requeue without releasing the claim was allowed")

        # Bounded retry: refused twice with max_attempts=2 -> failed.
        await admin.execute("UPDATE agent_execution_deliveries SET max_attempts=2 WHERE execution_id=$1", reminder)
        retry = await gateway.retry_outbound_email_later(
            str(company_a), reminder, str(first["claim_token"]), error_code="provider_rejected",
            reason="Refused", delay_seconds=300)
        assert retry["requeued"] is True
        assert reminder not in {d["execution_id"] for d in await gateway.list_due_emails(10)}
        await admin.execute("UPDATE agent_execution_deliveries SET next_attempt_at=now()-interval '1 second' "
                            "WHERE execution_id=$1", reminder)
        again_claim = await gateway.claim_outbound_email(str(company_a), reminder, "worker-1")
        assert again_claim["claimed"] and again_claim["attempt"] == 2
        final = await gateway.retry_outbound_email_later(
            str(company_a), reminder, str(again_claim["claim_token"]), error_code="provider_rejected",
            reason="Refused", delay_seconds=300)
        assert final["requeued"] is False and final["finalized"] is True
        row = await admin.fetchrow(
            "SELECT e.state, d.last_error_code FROM agent_executions e JOIN agent_execution_deliveries d "
            "ON d.execution_id=e.id WHERE e.id=$1", reminder)
        assert row["state"] == "failed" and row["last_error_code"] == "provider_rejected"

        # The scheduled worker sends the other two once each, then nothing.
        sent = []

        async def mailbox(*, company_id, to, subject, body):
            sent.append(to)
            return {"provider": "gmail", "message_id": f"fake-{len(sent)}"}

        db = _OwnerOnlyDB()
        for _ in range(2):
            await deliver_due_approved_emails(
                gateway=gateway, db=db, worker_id="integration", send_email=mailbox,
                watchdog=_Allow(), kill_switch=_Running())
        assert sorted(sent) == ["buyer@customer.test", "orders@supplier.test"], sent
        rows = await admin.fetch(
            "SELECT e.state, d.provider, d.sent_at FROM agent_executions e JOIN agent_execution_deliveries d "
            "ON d.execution_id=e.id WHERE e.id = ANY($1::uuid[])",
            [executions["email_reply"], executions["purchase_order"]])
        assert all(r["state"] == "completed" and r["provider"] == "gmail" and r["sent_at"] for r in rows)

        # A paused company's waiting emails are not listed (so they cannot
        # starve other companies) and are listed again once it resumes.
        paused_draft = await admin.fetchval(
            "INSERT INTO drafts(company_id,created_by,action_type,content,status) "
            "VALUES($1,'ai','email_reply',$2::jsonb,'pending') RETURNING id",
            company_b, json.dumps(contents["email_reply"]))
        paused = await gateway.approve_and_enqueue(
            str(company_b), str(paused_draft), str(owner_b), contents["email_reply"],
            f"approved-draft:{paused_draft}", action_type="email_reply")
        await admin.execute(
            "INSERT INTO automation_controls(company_id,paused) VALUES($1,TRUE) "
            "ON CONFLICT (company_id) DO UPDATE SET paused=TRUE", company_b)
        listed = {d["execution_id"] for d in await gateway.list_due_emails(200)}
        assert str(paused["execution_id"]) not in listed
        await admin.execute("UPDATE automation_controls SET paused=FALSE WHERE company_id=$1", company_b)
        listed = {d["execution_id"] for d in await gateway.list_due_emails(200)}
        assert str(paused["execution_id"]) in listed

        # An explicit provider refusal through the real worker is requeued.
        draft = await admin.fetchval(
            "INSERT INTO drafts(company_id,created_by,action_type,content,status) "
            "VALUES($1,'ai','email_reply',$2::jsonb,'pending') RETURNING id",
            company_a, json.dumps(contents["email_reply"]))
        queued = await gateway.approve_and_enqueue(
            str(company_a), str(draft), str(owner_a), contents["email_reply"],
            f"approved-draft:{draft}", action_type="email_reply")

        async def refusing(**kwargs):
            raise EmailNotSent("provider_rejected")

        summary = await deliver_due_approved_emails(
            gateway=gateway, db=db, worker_id="integration", send_email=refusing,
            watchdog=_Allow(), kill_switch=_Running())
        assert summary["retrying"] == 2, summary  # this one and the resumed company's
        state = await admin.fetchval("SELECT state FROM agent_executions WHERE id=$1", queued["execution_id"])
        assert state == "queued"
        print("Approved-draft email delivery disposable PostgreSQL acceptance passed")
    finally:
        await admin.close()


if __name__ == "__main__":
    asyncio.run(main())
