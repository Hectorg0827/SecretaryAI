"""Application-level guard: a company with logistics history is never hard-deleted.

Issue #206. The database enforces this with ``ON DELETE RESTRICT`` on every
history ledger that references ``companies`` (migrations 20261221070000 and
20261221071000). This module is the matching FastAPI/worker-side check, so any
future "delete company" code path fails early with a plain explanation instead
of a raw foreign-key error, and so no code path ever *assumes* deletion is safe.

It has no DELETE capability. It never authorizes lawful erasure: that stays in
the separate review-only ``company_erasure`` preflight and an independently
approved executor (see ``preflight.py``). Every unknown answer fails closed.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

log = logging.getLogger(__name__)

# Append-only history ledgers that must survive company deletion. Every table
# here references companies with ON DELETE RESTRICT.
LOGISTICS_HISTORY_TABLES: tuple[str, ...] = (
    "logistics_events",
    "inventory_lot_movements",
)


class CompanyHistoryRetainedError(RuntimeError):
    """Raised when a hard delete is attempted while history must be kept."""


@dataclass(frozen=True)
class CompanyDeletionAssessment:
    company_id: str
    status: Literal["BLOCKED_HISTORY_RETAINED", "BLOCKED_UNVERIFIED", "NO_LOGISTICS_HISTORY"]
    tables_with_history: tuple[str, ...]
    unverified_tables: tuple[str, ...]
    explanation: str

    @property
    def permits_hard_delete(self) -> bool:
        """True only when every ledger was read and none holds history.

        Even then, this is not an erasure approval: it only means the
        logistics ledgers will not block the database delete.
        """
        return self.status == "NO_LOGISTICS_HISTORY"

    def to_dict(self) -> dict:
        return {
            "company_id": self.company_id,
            "status": self.status,
            "permits_hard_delete": self.permits_hard_delete,
            "tables_with_history": list(self.tables_with_history),
            "unverified_tables": list(self.unverified_tables),
            "explanation": self.explanation,
        }


def _valid_company_id(company_id: Any) -> bool:
    if not isinstance(company_id, str):
        return False
    try:
        return UUID(company_id).int != 0
    except (ValueError, AttributeError, TypeError):
        return False


def _has_rows(db: Any, table: str, company_id: str) -> bool:
    """One row is enough. Any malformed or foreign-tenant answer raises."""
    response = (
        db.table(table).select("company_id").eq("company_id", company_id).limit(1).execute()
    )
    rows = getattr(response, "data", None)
    if not isinstance(rows, list):
        raise ValueError("malformed response")
    for row in rows:
        if not isinstance(row, dict) or str(row.get("company_id")) != company_id:
            raise ValueError("inconsistent tenant in response")
    return bool(rows)


def assess_company_deletion(db: Any, company_id: str) -> CompanyDeletionAssessment:
    if not _valid_company_id(company_id):
        return CompanyDeletionAssessment(
            str(company_id), "BLOCKED_UNVERIFIED", (), LOGISTICS_HISTORY_TABLES,
            "The company id is not valid, so nothing can be checked.",
        )
    with_history: list[str] = []
    unverified: list[str] = []
    for table in LOGISTICS_HISTORY_TABLES:
        try:
            if _has_rows(db, table, company_id):
                with_history.append(table)
        except Exception as exc:  # noqa: BLE001 — unknown must never read as "empty"
            log.warning("Company deletion guard could not read %s (%s)", table, type(exc).__name__)
            unverified.append(table)
    if with_history:
        return CompanyDeletionAssessment(
            company_id, "BLOCKED_HISTORY_RETAINED", tuple(with_history), tuple(unverified),
            "This company has shipment and stock history that must be kept. It cannot be "
            "deleted. Lawful erasure is a separate process that needs legal and security "
            "approval.",
        )
    if unverified:
        return CompanyDeletionAssessment(
            company_id, "BLOCKED_UNVERIFIED", (), tuple(unverified),
            "History could not be checked, so deletion is blocked.",
        )
    return CompanyDeletionAssessment(
        company_id, "NO_LOGISTICS_HISTORY", (), (),
        "No logistics history found. This is not an erasure approval.",
    )


def ensure_company_hard_delete_allowed(db: Any, company_id: str) -> CompanyDeletionAssessment:
    """Call before any company hard delete. Raises unless provably safe."""
    assessment = assess_company_deletion(db, company_id)
    if not assessment.permits_hard_delete:
        raise CompanyHistoryRetainedError(assessment.explanation)
    return assessment
