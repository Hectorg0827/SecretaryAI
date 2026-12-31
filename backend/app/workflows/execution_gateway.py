"""Internal PostgreSQL transport for SecretaryAI's V11 execution ledger.

Used by the approval route (approve + freeze + queue in one transaction) and
by the scheduled approved-email worker (claim, finish, retry). Requires a
*separate*, server-only database credential for a role explicitly allowed to
execute only the secretary_internal functions. Never use a browser Supabase key.
"""
import json
import logging
import os
from typing import Any

import asyncpg


log = logging.getLogger(__name__)


class ExecutionDatabaseUnavailable(RuntimeError):
    """Privileged execution transport is unavailable; stop before delivery."""


class PostgresDurableGateway:
    """One short transaction per state transition; no direct table mutation."""

    _ENQUEUE = (
        "SELECT secretary_internal.enqueue_agent_execution($1::text::uuid,$2::text::uuid,$3::text)"
    )
    _CLAIM = (
        "SELECT secretary_internal.claim_agent_execution($1::text::uuid,$2::text::uuid,$3::text)"
    )
    _FINISH = (
        "SELECT secretary_internal.finish_agent_execution("
        "$1::text::uuid,$2::text::uuid,$3::text::uuid,$4::text)"
    )

    _APPROVE = (
        "SELECT secretary_internal.approve_and_queue_email("
        "$1::text::uuid,$2::text::uuid,$3::text::uuid,"
        "$4::text::jsonb,$5::text,$6::text::jsonb)"
    )

    _CLAIM_EMAIL = (
        "SELECT secretary_internal.claim_approved_email("
        "$1::text::uuid,$2::text::uuid,$3::text)"
    )

    _CLAIM_STAGING_EMAIL = (
        "SELECT secretary_internal.claim_staging_email("
        "$1::text::uuid,$2::text::uuid,$3::text,$4::text)"
    )

    # Lion BI approved-draft email delivery (migration 20261222200000).
    _APPROVE_OUTBOUND = (
        "SELECT secretary_internal.approve_and_queue_outbound_email("
        "$1::text::uuid,$2::text::uuid,$3::text::uuid,"
        "$4::text::jsonb,$5::text,$6::text::jsonb,$7::text::boolean)"
    )
    _LIST_DUE_EMAILS = (
        "SELECT secretary_internal.list_due_outbound_emails($1::text::integer)"
    )
    _CLAIM_OUTBOUND = (
        "SELECT secretary_internal.claim_outbound_email("
        "$1::text::uuid,$2::text::uuid,$3::text,$4::text)"
    )
    _FINISH_OUTBOUND = (
        "SELECT secretary_internal.finish_outbound_email("
        "$1::text::uuid,$2::text::uuid,$3::text::uuid,$4::text,"
        "$5::text,$6::text,$7::text,$8::text)"
    )
    _RETRY_OUTBOUND = (
        "SELECT secretary_internal.retry_outbound_email_later("
        "$1::text::uuid,$2::text::uuid,$3::text::uuid,$4::text,$5::text,"
        "$6::text::integer)"
    )

    def __init__(self, dsn: str, *, required_role: str = "secretary_executor"):
        if not dsn or not required_role:
            raise ExecutionDatabaseUnavailable("Execution database is not configured")
        self._dsn = dsn
        self._required_role = required_role

    @classmethod
    def from_environment(cls) -> "PostgresDurableGateway":
        dsn = os.getenv("SECRETARYAI_EXECUTION_DATABASE_URL", "")
        if not dsn:
            raise ExecutionDatabaseUnavailable(
                "Dedicated execution database credential is required"
            )
        return cls(dsn)

    async def _call(self, sql: str, *args: str | None) -> dict[str, Any]:
        conn = None
        try:
            conn = await asyncpg.connect(self._dsn, timeout=5, command_timeout=5)
            # Fail closed if someone accidentally configures the broad app DB
            # account or an unauthenticated/user-facing database credential.
            role = await conn.fetchval("SELECT current_user")
            if role != self._required_role:
                raise ExecutionDatabaseUnavailable(
                    "Execution database role is not the restricted worker role"
                )
            result = await conn.fetchval(sql, *args)
            if isinstance(result, str):
                result = json.loads(result)
            if not isinstance(result, dict):
                raise ExecutionDatabaseUnavailable("Invalid execution RPC response")
            return result
        except ExecutionDatabaseUnavailable:
            raise
        except Exception as exc:
            # Do not include exception text; it may contain DSN/user information.
            # The error's type alone says what to fix: InvalidPasswordError (password),
            # gaierror (host name), ClientConfigurationError or ValueError (address format).
            log.error("Execution database request failed (%s)", type(exc).__name__)
            raise ExecutionDatabaseUnavailable("Execution database request failed") from exc
        finally:
            if conn is not None:
                await conn.close()

    async def approve_and_enqueue(
        self, company_id: str, draft_id: str, actor_id: str,
        expected_content: dict, idempotency_key: str,
        edited_content: dict | None = None,
        *, action_type: str | None = None,
        financial_disclosure_approved: bool = False,
    ) -> dict[str, Any]:
        """Atomically approve and queue; this does not execute the action.

        With ``action_type`` (the live approval route) the V20261222 function
        freezes the exact email for a customer reply, supplier purchase order
        or payment reminder and records who approved it. Without it, the
        original V15 email-only function is used (legacy callers/CI).
        """
        edited = json.dumps(edited_content) if edited_content is not None else None
        if action_type is None:
            data = await self._call(
                self._APPROVE, company_id, draft_id, actor_id,
                json.dumps(expected_content), idempotency_key, edited,
            )
        else:
            data = await self._call(
                self._APPROVE_OUTBOUND, company_id, draft_id, actor_id,
                json.dumps(expected_content), idempotency_key, edited,
                "true" if financial_disclosure_approved is True else "false",
            )
        if not data.get("execution_id") or type(data.get("queued")) is not bool:
            raise ExecutionDatabaseUnavailable("Invalid durable approval response")
        if data["queued"] is False and data.get("already_processed") is not True:
            raise ExecutionDatabaseUnavailable(
                "Durable approval did not enqueue or establish prior processing"
            )
        return data

    async def enqueue(self, company_id: str, draft_id: str, key: str) -> str:
        data = await self._call(self._ENQUEUE, company_id, draft_id, key)
        execution_id = data.get("execution_id")
        if not execution_id:
            raise ExecutionDatabaseUnavailable("Enqueue result lacks execution identity")
        return str(execution_id)

    async def claim(self, company_id: str, execution_id: str,
                    worker_id: str) -> str | None:
        data = await self._call(self._CLAIM, company_id, execution_id, worker_id)
        if data.get("claimed") is False:
            return None
        token = data.get("claim_token")
        if data.get("claimed") is not True or not token:
            raise ExecutionDatabaseUnavailable("Claim returned invalid worker token")
        return str(token)

    async def claim_email(
        self, company_id: str, execution_id: str, worker_id: str,
    ) -> dict[str, Any]:
        """Claim an immutable email snapshot, never read a mutable draft."""
        data = await self._call(
            self._CLAIM_EMAIL, company_id, execution_id, worker_id,
        )
        if data.get("claimed") is False:
            return {"claimed": False}
        fields = ("claim_token", "recipient", "subject", "body", "payload_sha256")
        if data.get("claimed") is not True or any(
            data.get(key) is None for key in fields
        ):
            raise ExecutionDatabaseUnavailable("Incomplete approved email claim")
        return data

    async def claim_staging_email(
        self, company_id: str, execution_id: str,
        worker_id: str, allowed_recipient: str,
    ) -> dict[str, Any]:
        """DB enforces recipient allowlist before acquiring the claim."""
        data = await self._call(
            self._CLAIM_STAGING_EMAIL,
            company_id, execution_id, worker_id, allowed_recipient,
        )
        if data.get("claimed") is False:
            return {"claimed": False}
        fields = ("claim_token", "recipient", "subject", "body")
        if data.get("claimed") is not True or any(
            data.get(name) is None for name in fields
        ):
            raise ExecutionDatabaseUnavailable("Invalid staging email claim")
        return data

    async def finish(self, company_id: str, execution_id: str,
                     claim_token: str, outcome: str) -> bool:
        data = await self._call(
            self._FINISH, company_id, execution_id, claim_token, outcome
        )
        if type(data.get("finalized")) is not bool:
            raise ExecutionDatabaseUnavailable("Invalid finalization response")
        return data["finalized"]

    # ── Approved-draft email delivery (scheduled worker) ────────────────────

    async def list_due_emails(self, limit: int = 25) -> list[dict[str, str]]:
        """Identities of queued approved emails that are due, all companies."""
        data = await self._call(self._LIST_DUE_EMAILS, str(int(limit)))
        items = data.get("items")
        if not isinstance(items, list):
            raise ExecutionDatabaseUnavailable("Invalid due-email listing")
        out = []
        for item in items:
            if (not isinstance(item, dict) or not item.get("company_id")
                    or not item.get("execution_id")):
                raise ExecutionDatabaseUnavailable("Invalid due-email identity")
            out.append({"company_id": str(item["company_id"]),
                        "execution_id": str(item["execution_id"])})
        return out

    async def claim_outbound_email(
        self, company_id: str, execution_id: str, worker_id: str,
        staging_recipient: str | None = None,
    ) -> dict[str, Any]:
        """Atomic claim of the frozen email; at most one worker ever wins."""
        data = await self._call(
            self._CLAIM_OUTBOUND, company_id, execution_id, worker_id,
            staging_recipient,
        )
        if data.get("claimed") is False:
            return {"claimed": False}
        fields = ("claim_token", "recipient", "subject", "body", "action_type")
        if data.get("claimed") is not True or any(
            data.get(key) is None for key in fields
        ):
            raise ExecutionDatabaseUnavailable("Incomplete approved email claim")
        return data

    async def finish_outbound_email(
        self, company_id: str, execution_id: str, claim_token: str,
        outcome: str, *, error_code: str | None = None,
        reason: str | None = None, provider: str | None = None,
        provider_message_id: str | None = None,
    ) -> bool:
        data = await self._call(
            self._FINISH_OUTBOUND, company_id, execution_id, claim_token,
            outcome, error_code, reason, provider, provider_message_id,
        )
        if type(data.get("finalized")) is not bool:
            raise ExecutionDatabaseUnavailable("Invalid finalization response")
        return data["finalized"]

    async def retry_outbound_email_later(
        self, company_id: str, execution_id: str, claim_token: str,
        *, error_code: str, reason: str, delay_seconds: int,
    ) -> dict[str, Any]:
        """Release a claim whose provider refused the message (nothing sent).

        Returns ``requeued`` True, or ``finalized`` True with state 'failed'
        once the bounded number of attempts is used up.
        """
        data = await self._call(
            self._RETRY_OUTBOUND, company_id, execution_id, claim_token,
            error_code, reason, str(int(delay_seconds)),
        )
        if type(data.get("requeued")) is not bool:
            raise ExecutionDatabaseUnavailable("Invalid retry response")
        return data
