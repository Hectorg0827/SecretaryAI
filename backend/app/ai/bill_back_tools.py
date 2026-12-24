"""Lola's read-only view of supplier arrangements and bill backs."""
from __future__ import annotations

import json
import logging
from typing import Any, Mapping

log = logging.getLogger(__name__)

ROLES = frozenset({"owner", "manager", "pricing_billbacks", "finance_controller", "ap_specialist"})
TOOL = "inspect_supplier_bill_backs"
TOOL_SCHEMAS: dict[str, dict[str, Any]] = {TOOL: {
    "name": TOOL,
    "description": (
        "Read-only supplier bill backs: how each supplier settles (credit or check), what it pays, the claim deadline, which "
        "promotions are not billed yet, and what each open claim still owes. Unknown details come back as questions to ask the "
        "person; never assume credit or check. Answers are saved on the Bill Backs page, not here."
    ),
    "input_schema": {"type": "object", "properties": {"supplier": {"type": "string", "description": "Optional supplier name."}}},
}}


def authorized(role: str, db: Any) -> list[str]:
    return [TOOL] if role in ROLES and db is not None else []


def execute(params: Mapping[str, Any], *, user: dict, db: Any) -> str:
    from app.bill_backs import core, service

    company_id = str(user.get("company_id") or "")
    if not company_id:
        return "[ACCESS DENIED] No company on this session."
    wanted = core.key(params.get("supplier"))
    try:
        facts, known = service.overview(db, company_id, on=service.today()), service.arrangements(db, company_id)
    except Exception:
        log.warning("Bill back tool source unavailable")
        return "[SOURCE UNAVAILABLE] Bill back records could not be read. Say so and do not invent figures."
    ours = lambda name: not wanted or wanted in core.key(name)  # noqa: E731
    late = {c["id"] for c in facts["late"]}
    return f"[{TOOL}] " + json.dumps({
        "suppliers": [{"supplier": a["supplier_ref"], "settles_by": a.get("settlement_method"),
                       "pays": f"{a['pays_rate']} ({a['pays_basis']})" if a.get("pays_basis") and a.get("pays_rate") else None,
                       "claim_within_days": a.get("claim_deadline_days"), "no_bill_backs": a.get("no_bill_backs"),
                       "ask": [core.QUESTIONS[q] for q in core.missing(a)]} for a in known.values() if ours(a["supplier_ref"])][:25],
        "not_billed_yet": [{"promotion": u["promotion"]["name"], "supplier": u["supplier"] or None, "ended": u["ended"], "claim_by": u["claim_by"]}
                           for u in facts["unclaimed"] if ours(u["supplier"])][:15],
        "open_claims": [{"number": c["claim_number"], "supplier": c["supplier_ref"], "title": c["title"], "status": c["status"],
                         "claimed": str(c["claimed_amount"]), "received": str(c["received_amount"]), "expected_by": c.get("expected_by"), "late": c["id"] in late}
                        for c in facts["claims"] if c["status"] in core.OPEN and ours(c["supplier_ref"])][:15],
        "total_owed": str(facts["owed"]), "currency": "USD", "basis": "Lion BI bill back records; not reconciled to QuickBooks",
    }, default=str, separators=(",", ":"))
