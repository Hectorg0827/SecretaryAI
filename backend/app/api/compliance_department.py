"""Compliance department API: rulebook, excise drafts, filing packets, journey,
trade-practice checks, recalls and one compliance calendar.

Base path: /api/compliance/department (behind the same paid + compliance
module gates as /api/compliance; COMPLIANCE_ENABLED stays off by default).

Safety:
- company_id always comes from the authenticated token, never the client.
- Only rules a person verified with an official https link are used as fact.
- Nothing here files, submits or sends anything to any government system.
  "submitted_externally" only records a filing a person made themselves.
- Every state change writes an append-only history event.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.api.compliance_integrity import observed_rows, source_error
from app.api.deps import get_db
from app.auth.rbac import require_permission
from app.intelligence.compliance.department import excise, market_access, rulebook, workflows
from app.intelligence.compliance.department.rulebook import Rule, RulebookError
from app.intelligence.wholesale_distribution.logistics.lot_traceability import (
    LotStoreUnavailable, SupabaseLotStore,
)

log = logging.getLogger(__name__)
router = APIRouter()

READ = require_permission("manage_compliance")
WRITE = require_permission("manage_compliance")
APPROVE = require_permission("approve_actions")

T_RULES = "compliance_rulebook_rules"
T_EVENTS = "compliance_department_events"
T_DRAFTS = "compliance_excise_drafts"
T_PACKETS = "compliance_filing_packets"
T_JOURNEY = "compliance_journey_items"
T_RECALLS = "compliance_recalls"
T_CALENDAR = "compliance_calendar_entries"
T_JURIS = "compliance_jurisdictions"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _identity(user: dict) -> tuple[str, str]:
    company_id = str(user.get("company_id") or "")
    actor = str(user.get("sub") or "")
    try:
        uuid.UUID(company_id)
        uuid.UUID(actor)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=403, detail="Compliance identity invalid") from exc
    return company_id, actor


def _rows(table: str, query) -> list[dict]:
    try:
        return observed_rows(query.execute())
    except HTTPException:
        raise
    except Exception as exc:
        raise source_error(table, exc) from exc


def _insert(db, table: str, row: dict) -> dict:
    try:
        rows = observed_rows(db.table(table).insert(row).execute())
    except Exception as exc:
        log.error("Compliance department insert failed table=%s error_type=%s", table, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Compliance record was not saved") from exc
    if len(rows) != 1 or str(rows[0].get("company_id")) != str(row.get("company_id")):
        raise HTTPException(status_code=503, detail="Compliance write was not confirmed")
    return rows[0]


def _update(db, table: str, record_id: str, company_id: str, changes: dict) -> dict:
    try:
        rows = observed_rows(db.table(table).update(changes).eq("id", record_id)
                             .eq("company_id", company_id).execute())
    except Exception as exc:
        log.error("Compliance department update failed table=%s error_type=%s", table, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Compliance record was not updated") from exc
    if len(rows) != 1:
        raise HTTPException(status_code=503, detail="Compliance update was not confirmed")
    return rows[0]


def _get_owned(db, table: str, record_id: str, company_id: str) -> dict:
    try:
        uuid.UUID(record_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Record not found") from exc
    rows = _rows(table, db.table(table).select("*").eq("id", record_id).eq("company_id", company_id))
    if len(rows) != 1:
        raise HTTPException(status_code=404, detail="Record not found")
    return rows[0]


def _event(db, *, company_id: str, actor: str, subject_type: str, subject_id: str,
           event_type: str, from_status: Optional[str] = None, to_status: Optional[str] = None,
           source_url: Optional[str] = None, note: str = "", snapshot: Optional[dict] = None) -> None:
    _insert(db, T_EVENTS, {
        "company_id": company_id, "subject_type": subject_type, "subject_id": subject_id,
        "event_type": event_type, "from_status": from_status, "to_status": to_status,
        "actor_id": actor, "source_url": source_url, "note": note[:2000],
        "snapshot": snapshot or {},
    })


def _history(db, company_id: str, subject_type: str, subject_id: str) -> list[dict]:
    rows = _rows(T_EVENTS, db.table(T_EVENTS).select("*").eq("company_id", company_id)
                 .eq("subject_type", subject_type).eq("subject_id", subject_id))
    return sorted(rows, key=lambda r: str(r.get("created_at") or ""))


# ─── Rulebook ────────────────────────────────────────────────────────────────


def _load_rules(db, company_id: str) -> list[Rule]:
    shared = _rows(T_RULES, db.table(T_RULES).select("*").is_("company_id", "null"))
    own = _rows(T_RULES, db.table(T_RULES).select("*").eq("company_id", company_id))
    out: list[Rule] = []
    for row in shared + own:
        if row.get("company_id") not in (None, company_id):
            raise source_error(T_RULES, ValueError("foreign company rule returned"))
        try:
            out.append(Rule.from_row(row))
        except Exception as exc:
            raise source_error(T_RULES, exc) from exc
    return out


def _load_parents(db) -> dict[str, str]:
    rows = _rows(T_JURIS, db.table(T_JURIS).select("code,parent_code"))
    return {r["code"]: r["parent_code"] for r in rows if r.get("parent_code")}


def _resolver(db, company_id: str):
    rules = _load_rules(db, company_id)
    parents = _load_parents(db)
    now = _now()

    def resolve(**kw):
        return rulebook.resolve(rules, company_id=company_id, now=now, parents=parents, **kw)
    return resolve


@router.get("/rulebook/rules")
async def list_rules(
    jurisdiction: Optional[str] = Query(default=None, max_length=60),
    category: Optional[str] = Query(default=None, max_length=20),
    kind: Optional[str] = Query(default=None, max_length=40),
    status: Optional[str] = Query(default=None, max_length=20),
    user: dict = Depends(READ), db=Depends(get_db),
):
    company_id, _ = _identity(user)
    now = _now()
    rules = _load_rules(db, company_id)
    out = []
    for rule in rules:
        if jurisdiction and rule.jurisdiction_code != jurisdiction.upper():
            continue
        if category and rule.product_category != category:
            continue
        if kind and rule.rule_kind != kind:
            continue
        public = rule.to_public(now=now)
        if status and public["effective_status"] != status:
            continue
        out.append(public)
    out.sort(key=lambda r: (r["jurisdiction_code"], r["rule_key"], r["product_category"], r["version"]))
    counts: dict[str, int] = {}
    for r in out:
        counts[r["effective_status"]] = counts.get(r["effective_status"], 0) + 1
    return {"count": len(out), "status_counts": counts, "rules": out,
            "notice": "Only rules marked usable_as_fact were verified by a person with an "
                      "official link. Everything else needs a person to confirm."}


@router.get("/rulebook/resolve")
async def resolve_rule(
    rule_key: str = Query(..., max_length=120),
    jurisdiction: str = Query(..., max_length=60),
    category: str = Query(default="all", max_length=20),
    direction: str = Query(default="any", max_length=10),
    user: dict = Depends(READ), db=Depends(get_db),
):
    company_id, _ = _identity(user)
    try:
        res = _resolver(db, company_id)(rule_key=rule_key, jurisdiction_code=jurisdiction.upper(),
                                        product_category=category, direction=direction)
    except RulebookError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return res.to_public(now=_now())


class RuleProposal(BaseModel):
    rule_key: str = Field(..., max_length=120)
    rule_kind: str = Field(..., max_length=40)
    jurisdiction_code: str = Field(..., max_length=60)
    product_category: str = "all"
    direction: str = "any"
    title: str = Field(..., max_length=200)
    value_decimal: Optional[str] = Field(default=None, max_length=40)
    value_unit: Optional[str] = Field(default=None, max_length=40)
    value_text: Optional[str] = Field(default=None, max_length=2000)
    value_json: dict = Field(default_factory=dict)
    source_url: Optional[str] = Field(default=None, max_length=1000)
    recheck_interval_days: Optional[int] = None
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None
    notes: str = Field(default="", max_length=2000)


@router.post("/rulebook/rules", status_code=201)
async def propose_rule(body: RuleProposal, user: dict = Depends(WRITE), db=Depends(get_db)):
    """A person proposes a rule. It is NOT used until a person verifies it."""
    company_id, actor = _identity(user)
    payload = body.model_dump()
    for key in ("effective_from", "effective_to"):
        payload[key] = payload[key].isoformat() if payload[key] else None
    try:
        clean = rulebook.validate_proposal(payload)
    except RulebookError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = dict(clean, company_id=company_id, status="proposed", created_by=actor, version=1)
    saved = _insert(db, T_RULES, row)
    _event(db, company_id=company_id, actor=actor, subject_type="rule", subject_id=str(saved["id"]),
           event_type="proposed", to_status="proposed", source_url=clean.get("source_url"),
           snapshot={"rule_key": clean["rule_key"], "jurisdiction_code": clean["jurisdiction_code"]})
    return Rule.from_row(saved).to_public(now=_now())


class VerifyBody(BaseModel):
    source_url: str = Field(..., max_length=1000)
    note: str = Field(..., min_length=10, max_length=2000)
    value_decimal: Optional[str] = Field(default=None, max_length=40)
    value_unit: Optional[str] = Field(default=None, max_length=40)
    value_text: Optional[str] = Field(default=None, max_length=2000)
    value_json: Optional[dict] = None
    effective_from: Optional[date] = None
    effective_to: Optional[date] = None


def _find_rule(db, rule_id: str, company_id: str) -> Rule:
    try:
        uuid.UUID(rule_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Rule not found") from exc
    rows = _rows(T_RULES, db.table(T_RULES).select("*").eq("id", rule_id))
    if len(rows) != 1 or rows[0].get("company_id") not in (None, company_id):
        raise HTTPException(status_code=404, detail="Rule not found")
    return Rule.from_row(rows[0])


@router.post("/rulebook/rules/{rule_id}/verify")
async def verify_rule(rule_id: str, body: VerifyBody, user: dict = Depends(APPROVE),
                      db=Depends(get_db)):
    """A person confirms a rule against the official link -> new verified version.

    Shared seeds are never edited; the company gets its own verified copy.
    A previously verified company version is retired so only one is live.
    """
    company_id, actor = _identity(user)
    rule = _find_rule(db, rule_id, company_id)
    overrides: dict[str, Any] = {"notes": body.note}
    for key in ("value_decimal", "value_unit", "value_text", "value_json"):
        value = getattr(body, key)
        if value is not None:
            overrides[key] = value
    for key in ("effective_from", "effective_to"):
        value = getattr(body, key)
        if value is not None:
            overrides[key] = value.isoformat()
    try:
        row = rulebook.build_verified_version(rule, verifier_id=actor, source_url=body.source_url,
                                              now=_now(), company_id=company_id,
                                              overrides=overrides)
    except RulebookError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row["created_by"] = actor
    # Retire live company versions of the same rule identity before inserting.
    live = [r for r in _load_rules(db, company_id)
            if r.company_id == company_id and r.status in ("verified", "proposed")
            and r.rule_key == rule.rule_key and r.jurisdiction_code == rule.jurisdiction_code
            and r.product_category == rule.product_category and r.direction == rule.direction
            and r.value_json.get("abv_min_exclusive") == row["value_json"].get("abv_min_exclusive")
            and r.value_json.get("abv_max_inclusive") == row["value_json"].get("abv_max_inclusive")]
    row["version"] = max([rule.version] + [r.version for r in live]) + 1
    saved = _insert(db, T_RULES, row)
    for old in live:
        _update(db, T_RULES, old.id, company_id, {"status": "retired"})
        _event(db, company_id=company_id, actor=actor, subject_type="rule", subject_id=old.id,
               event_type="superseded", from_status=old.status, to_status="retired",
               note=f"Replaced by verified version {saved['id']}")
    _event(db, company_id=company_id, actor=actor, subject_type="rule", subject_id=str(saved["id"]),
           event_type="verified", from_status=rule.status, to_status="verified",
           source_url=body.source_url, note=body.note,
           snapshot={"supersedes_id": rule.id, "value_decimal": row["value_decimal"],
                     "value_unit": row["value_unit"], "value_text": row["value_text"]})
    return Rule.from_row(saved).to_public(now=_now())


class RetireBody(BaseModel):
    note: str = Field(..., min_length=10, max_length=2000)


@router.post("/rulebook/rules/{rule_id}/retire")
async def retire_rule(rule_id: str, body: RetireBody, user: dict = Depends(APPROVE),
                      db=Depends(get_db)):
    company_id, actor = _identity(user)
    rule = _find_rule(db, rule_id, company_id)
    if rule.company_id != company_id:
        raise HTTPException(status_code=403, detail="Shared seed rules cannot be retired by a company")
    if rule.status == "retired":
        raise HTTPException(status_code=409, detail="Rule already retired")
    saved = _update(db, T_RULES, rule.id, company_id, {"status": "retired"})
    _event(db, company_id=company_id, actor=actor, subject_type="rule", subject_id=rule.id,
           event_type="retired", from_status=rule.status, to_status="retired", note=body.note)
    return Rule.from_row(saved).to_public(now=_now())


@router.get("/rulebook/rules/{rule_id}/history")
async def rule_history(rule_id: str, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    rule = _find_rule(db, rule_id, company_id)
    chain = []
    rules = {r.id: r for r in _load_rules(db, company_id)}
    # Walk superseded versions back to the seed.
    current: Optional[Rule] = rule
    seen = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        chain.append(current.to_public(now=_now()))
        current = rules.get(current.supersedes_id) if current.supersedes_id else None
    return {"rule_id": rule.id, "versions": chain,
            "events": _history(db, company_id, "rule", rule.id)}


# ─── Excise ──────────────────────────────────────────────────────────────────


class CalcLine(BaseModel):
    sku: Optional[str] = Field(default=None, max_length=80)
    description: Optional[str] = Field(default=None, max_length=200)
    product_category: Optional[str] = Field(default=None, max_length=20)
    container_ml: str = Field(..., max_length=20)
    units: Optional[str] = Field(default=None, max_length=20)
    cases: Optional[str] = Field(default=None, max_length=20)
    units_per_case: Optional[str] = Field(default=None, max_length=10)
    abv_pct: str = Field(..., max_length=10)
    line_jurisdiction: Optional[str] = Field(default=None, max_length=2)


@router.get("/excise/containers")
async def container_presets(user: dict = Depends(READ)):
    return {"presets_ml": {k: str(v) for k, v in excise.CONTAINER_PRESETS_ML.items()},
            "ml_per_us_gallon": str(excise.ML_PER_US_GALLON),
            "formulas": {
                "wine_gallons": "total ml / 3785.411784",
                "proof_gallons": "wine gallons x (ABV x 2) / 100",
                "barrels": "wine gallons / 31",
            }}


@router.post("/excise/calculate")
async def calculate(lines: list[CalcLine], user: dict = Depends(READ)):
    if not 1 <= len(lines) <= 500:
        raise HTTPException(status_code=422, detail="Send 1-500 lines")
    out = []
    for line in lines:
        try:
            calc = excise.calculate_line(line.model_dump())
        except (excise.ExciseError, RulebookError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        out.append({"sku": line.sku, "container_ml": calc["container_ml"], "units": calc["units"],
                    "abv_pct": calc["abv_pct"], "wine_gallons": excise.q_gal(calc["wine_gallons"]),
                    "proof_gallons": excise.q_gal(calc["proof_gallons"]),
                    "barrels": excise.q_gal(calc["barrels"])})
    return {"lines": out}


class DraftBody(BaseModel):
    scope: str = Field(..., pattern="^(federal|state)$")
    state_code: Optional[str] = Field(default=None, max_length=2)
    period_start: date
    period_end: date
    source_label: str = Field(default="manual entry", max_length=120)
    lines: list[CalcLine]


def _public_draft(row: dict) -> dict:
    public = {k: v for k, v in row.items() if k != "company_id"}
    if public.get("grand_total_tax_due") is not None:
        public["grand_total_tax_due"] = str(public["grand_total_tax_due"])
    return public


@router.post("/excise/drafts", status_code=201)
async def create_excise_draft(body: DraftBody, user: dict = Depends(WRITE), db=Depends(get_db)):
    """Build a ready-to-review excise draft from sales/removal lines. Never filed."""
    company_id, actor = _identity(user)
    req = excise.DraftRequest(scope=body.scope, state_code=(body.state_code or "").upper() or None,
                              period_start=body.period_start, period_end=body.period_end,
                              lines=[l.model_dump() for l in body.lines],
                              source_label=body.source_label)
    try:
        draft = excise.build_excise_draft(req, _resolver(db, company_id), now=_now())
    except (excise.ExciseError, RulebookError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    saved = _insert(db, T_DRAFTS, {
        "company_id": company_id, "scope": draft["scope"],
        "jurisdiction_code": draft["jurisdiction_code"], "period_start": draft["period_start"],
        "period_end": draft["period_end"], "status": "draft", "source_label": draft["source_label"],
        "lines": draft["lines"], "blockers": draft["blockers"], "totals": draft["totals"],
        "rules_used": draft["rules_used"], "grand_total_tax_due": draft["grand_total_tax_due"],
        "created_by": actor,
    })
    _event(db, company_id=company_id, actor=actor, subject_type="excise_draft",
           subject_id=str(saved["id"]), event_type="created", to_status="draft",
           snapshot={"blockers": len(draft["blockers"]), "lines": len(draft["lines"])})
    result = _public_draft(saved)
    result["notice"] = draft["notice"]
    result["can_mark_ready_for_review"] = draft["can_mark_ready_for_review"]
    return result


@router.get("/excise/drafts")
async def list_excise_drafts(user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    rows = _rows(T_DRAFTS, db.table(T_DRAFTS).select("*").eq("company_id", company_id))
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"drafts": [_public_draft(r) for r in rows]}


@router.get("/excise/drafts/{draft_id}")
async def get_excise_draft(draft_id: str, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    row = _get_owned(db, T_DRAFTS, draft_id, company_id)
    out = _public_draft(row)
    out["history"] = _history(db, company_id, "excise_draft", draft_id)
    return out


@router.get("/excise/drafts/{draft_id}/csv", response_class=PlainTextResponse)
async def excise_draft_csv(draft_id: str, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    row = _get_owned(db, T_DRAFTS, draft_id, company_id)
    draft = dict(row, notice="DRAFT for review only. Not filed.",
                 grand_total_tax_due=(str(row["grand_total_tax_due"])
                                      if row.get("grand_total_tax_due") is not None else None))
    return PlainTextResponse(excise.draft_to_csv(draft), media_type="text/csv",
                             headers={"Content-Disposition":
                                      f'attachment; filename="excise-draft-{draft_id}.csv"'})


class StatusBody(BaseModel):
    status: str = Field(..., max_length=40)
    note: str = Field(default="", max_length=2000)
    external_reference: Optional[str] = Field(default=None, max_length=200)
    certificate_url: Optional[str] = Field(default=None, max_length=1000)


_DRAFT_APPROVAL_STATES = {"approved_for_manual_filing", "filed_externally"}


@router.post("/excise/drafts/{draft_id}/status")
async def excise_draft_status(draft_id: str, body: StatusBody, user: dict = Depends(WRITE),
                              db=Depends(get_db)):
    company_id, actor = _identity(user)
    row = _get_owned(db, T_DRAFTS, draft_id, company_id)
    try:
        workflows.check_transition(workflows.EXCISE_DRAFT_TRANSITIONS, row["status"], body.status)
    except workflows.WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if body.status != "void" and row.get("blockers"):
        raise HTTPException(status_code=409,
                            detail="Draft has blockers (unverified rates). Verify the rates and build a new draft.")
    changes: dict[str, Any] = {"status": body.status}
    if body.status in _DRAFT_APPROVAL_STATES:
        if user.get("role") not in ("owner", "manager"):
            raise HTTPException(status_code=403, detail="Only an owner or manager can approve")
        changes.update({"reviewed_by": actor, "reviewed_at": _now().isoformat()})
    if body.status == "filed_externally":
        if not body.external_reference:
            raise HTTPException(status_code=422,
                                detail="Record the confirmation number from the filing you made yourself")
        changes["external_reference"] = body.external_reference
    saved = _update(db, T_DRAFTS, draft_id, company_id, changes)
    _event(db, company_id=company_id, actor=actor, subject_type="excise_draft", subject_id=draft_id,
           event_type="status_changed", from_status=row["status"], to_status=body.status,
           note=body.note)
    return _public_draft(saved)


# ─── Filing packets (TTB / state prep) ───────────────────────────────────────


class PacketBody(BaseModel):
    packet_type: str = Field(..., max_length=40)
    jurisdiction_code: str = Field(..., max_length=60)
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    excise_draft_id: Optional[str] = None
    operations: dict = Field(default_factory=dict)
    notes: str = Field(default="", max_length=2000)


# Which rulebook deadline belongs to which packet type. Other packet types
# (permit applications/amendments, other) get no rulebook deadline.
PACKET_DEADLINE_RULES = {
    "ttb_excise_return_prep": "excise_return.due_rule",
    "state_excise_return_prep": "excise_return.due_rule",
    "ttb_operations_report_prep": "operations_report.due_rule",
}


@router.post("/filings/packets", status_code=201)
async def create_packet(body: PacketBody, user: dict = Depends(WRITE), db=Depends(get_db)):
    """Assemble a review-and-sign preparation packet. It is never submitted by Lion BI."""
    company_id, actor = _identity(user)
    if body.packet_type not in workflows.PACKET_TYPES:
        raise HTTPException(status_code=422, detail="Unknown packet type")
    try:
        rulebook.jurisdiction_level(body.jurisdiction_code.upper())
    except RulebookError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload: dict[str, Any] = {"operations": body.operations, "notes": body.notes,
                               "notice": "Preparation packet for a person to review, sign and "
                                         "file themselves. Lion BI does not file."}
    if body.excise_draft_id:
        draft = _get_owned(db, T_DRAFTS, body.excise_draft_id, company_id)
        payload["excise"] = {"totals": draft.get("totals"), "rules_used": draft.get("rules_used"),
                             "grand_total_tax_due": (str(draft["grand_total_tax_due"])
                                                     if draft.get("grand_total_tax_due") is not None
                                                     else None),
                             "blockers": draft.get("blockers")}
    due_rule_id = None
    due_on = None
    deadline_key = PACKET_DEADLINE_RULES.get(body.packet_type)
    if deadline_key is None:
        payload["deadline"] = ("No rulebook deadline applies to this packet type. "
                               "A person must confirm any deadline with the official source.")
    else:
        res = _resolver(db, company_id)(rule_key=deadline_key,
                                        jurisdiction_code=body.jurisdiction_code.upper())
        if (res.usable and res.rule and res.rule.value_json.get("day_of_following_month")
                and body.period_end):
            due_rule_id = res.rule.id
            due_on = workflows._period_due(
                body.period_end, int(res.rule.value_json["day_of_following_month"])).isoformat()
        payload["deadline"] = res.to_public(now=_now())["lola_statement"]
    saved = _insert(db, T_PACKETS, {
        "company_id": company_id, "packet_type": body.packet_type,
        "jurisdiction_code": body.jurisdiction_code.upper(),
        "period_start": body.period_start.isoformat() if body.period_start else None,
        "period_end": body.period_end.isoformat() if body.period_end else None,
        "excise_draft_id": body.excise_draft_id, "due_on": due_on, "due_rule_id": due_rule_id,
        "status": "draft", "payload": payload, "created_by": actor,
    })
    _event(db, company_id=company_id, actor=actor, subject_type="filing_packet",
           subject_id=str(saved["id"]), event_type="created", to_status="draft")
    return {k: v for k, v in saved.items() if k != "company_id"}


@router.get("/filings/packets")
async def list_packets(user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    rows = _rows(T_PACKETS, db.table(T_PACKETS).select("*").eq("company_id", company_id))
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"packets": [{k: v for k, v in r.items() if k != "company_id"} for r in rows
                        if not (r.get("payload") or {}).get("market_access")]}


@router.get("/filings/packets/{packet_id}/history")
async def packet_history(packet_id: str, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    _get_owned(db, T_PACKETS, packet_id, company_id)
    return {"events": _history(db, company_id, "filing_packet", packet_id)}


@router.post("/filings/packets/{packet_id}/status")
async def packet_status(packet_id: str, body: StatusBody, user: dict = Depends(WRITE),
                        db=Depends(get_db)):
    company_id, actor = _identity(user)
    row = _get_owned(db, T_PACKETS, packet_id, company_id)
    if (row.get("payload") or {}).get("market_access"):
        raise HTTPException(409, "Use the Market Access workflow for this application")
    try:
        workflows.check_transition(workflows.PACKET_TRANSITIONS, row["status"], body.status)
    except workflows.WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    changes: dict[str, Any] = {"status": body.status}
    if body.status == "signed_off":
        if user.get("role") not in ("owner", "manager"):
            raise HTTPException(status_code=403, detail="Only an owner or manager can sign off")
        excise_part = (row.get("payload") or {}).get("excise") or {}
        if excise_part.get("blockers"):
            raise HTTPException(status_code=409, detail="Linked excise draft has unverified rates")
        changes.update({"signed_by": actor, "signed_at": _now().isoformat()})
    if body.status == "submitted_externally":
        if not body.external_reference:
            raise HTTPException(status_code=422,
                                detail="Record the reference number from the filing you made yourself")
        changes["submitted_reference"] = body.external_reference
    if body.status == "accepted" and body.certificate_url:
        if not rulebook.is_https_url(body.certificate_url):
            raise HTTPException(status_code=422, detail="certificate_url must be https")
        changes["certificate_url"] = body.certificate_url
    saved = _update(db, T_PACKETS, packet_id, company_id, changes)
    _event(db, company_id=company_id, actor=actor, subject_type="filing_packet", subject_id=packet_id,
           event_type="status_changed", from_status=row["status"], to_status=body.status,
           note=body.note, source_url=changes.get("certificate_url"),
           snapshot={"reference": body.external_reference} if body.external_reference else {})
    return {k: v for k, v in saved.items() if k != "company_id"}



# ─── Interstate market access ────────────────────────────────────────────────

class MarketApplicationBody(BaseModel):
    request_id: uuid.UUID
    home_state: str = Field(min_length=2, max_length=2)
    destination_state: str = Field(min_length=2, max_length=2)
    program: str = Field(max_length=60)
    category: str = Field(max_length=20)
    activity: str = Field(min_length=5, max_length=1000)


class MarketStatusBody(BaseModel):
    status: str = Field(max_length=40)
    note: str = Field(default="", max_length=2000)
    source_url: str = Field(default="", max_length=1000)
    checklist: list[str] = Field(default_factory=list, max_length=10)
    external_reference: str = Field(default="", max_length=200)
    certificate_url: str = Field(default="", max_length=1000)
    authorization_number: str = Field(default="", max_length=200)
    issued_on: Optional[date] = None
    expires_on: Optional[date] = None
    no_expiry_attested: bool = False


def _market_ready(db) -> None:
    try:
        result = db.rpc("compliance_market_access_ready").execute()
        if result.data is not True:
            raise ValueError("Market-access migration is not active")
    except Exception as exc:
        raise HTTPException(503, "Market-access audit storage not ready") from exc


def _market_case(db, case_id: str, company_id: str) -> dict:
    row = _get_owned(db, T_PACKETS, case_id, company_id)
    if not (row.get("payload") or {}).get("market_access"):
        raise HTTPException(404, "Application not found")
    return row


@router.get("/market-access/options")
async def market_options(user: dict = Depends(READ)):
    return {"states": market_access.STATES, "programs": market_access.PROGRAMS,
            "categories": market_access.CATEGORIES, "research_sources": market_access.SOURCES,
            "checklist": market_access.CHECKLIST, "agency_directory": market_access.AGENCY_DIRECTORY}


@router.get("/market-access/applications")
async def market_applications(user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    # Explicit pagination rather than treating the database row limit as the total.
    out = []
    for offset in range(0, 100000, 500):
        rows = _rows(T_PACKETS, db.table(T_PACKETS).select("*").eq("company_id", company_id)
                     .not_.is_("payload->market_access", "null").order("id").range(offset, offset + 499))
        if any(r.get("company_id") != company_id or not (r.get("payload") or {}).get("market_access") for r in rows):
            raise HTTPException(503, "Market-access evidence incomplete")
        out.extend(market_access.public_case(r, _now().date()) for r in rows)
        if len(rows) < 500:
            break
    else:
        raise HTTPException(503, "Market-access results exceeded safe read limit")
    return {"applications": sorted(out, key=lambda r: str(r.get("created_at") or ""), reverse=True),
            "summary": market_access.case_summary(out)}


@router.post("/market-access/applications", status_code=201)
async def market_create(body: MarketApplicationBody, user: dict = Depends(WRITE), db=Depends(get_db)):
    company_id, actor = _identity(user)
    try:
        scope = market_access.scope(body.home_state, body.destination_state, body.program, body.category, body.activity)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    _market_ready(db)
    case_id = str(uuid.uuid5(uuid.UUID(company_id), f"market-access:{body.request_id}"))
    existing = _rows(T_PACKETS, db.table(T_PACKETS).select("*").eq("id", case_id).eq("company_id", company_id))
    if existing:
        row = existing[0]
        p = (row.get("payload") or {}).get("market_access") or {}
        if any(p.get(k) != v for k, v in scope.items()):
            raise HTTPException(409, "Request ID already used for a different application")
        return market_access.public_case(row, _now().date())
    payload = dict(scope, request_id=str(body.request_id), last_actor=actor, last_note="Application draft created")
    saved = _insert(db, T_PACKETS, {"id": case_id, "company_id": company_id,
                    "packet_type": "permit_application_prep", "jurisdiction_code": "US-" + scope["destination_state"],
                    "status": "draft", "payload": {"market_access": payload}, "created_by": actor})
    # Database trigger writes the append-only event in the same transaction.
    return market_access.public_case(saved, _now().date())


@router.get("/market-access/applications/{case_id}/history")
async def market_history(case_id: str, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    _market_case(db, case_id, company_id)
    return {"events": _history(db, company_id, "filing_packet", case_id)}


@router.post("/market-access/applications/{case_id}/status")
async def market_status(case_id: str, body: MarketStatusBody, user: dict = Depends(WRITE), db=Depends(get_db)):
    company_id, actor = _identity(user)
    row = _market_case(db, case_id, company_id)
    _market_ready(db)
    current = row["status"]
    try:
        workflows.check_transition(workflows.PACKET_TRANSITIONS, current, body.status)
    except workflows.WorkflowError as exc:
        raise HTTPException(409, str(exc)) from exc
    if body.status in ("signed_off", "accepted", "rejected", "void") and user.get("role") not in ("owner", "manager"):
        raise HTTPException(403, "Owner or manager approval required")
    p = dict(row["payload"]["market_access"], last_actor=actor, last_note=body.note.strip())
    changes: dict[str, Any] = {"status": body.status}
    try:
        if body.status == "ready_for_review":
            p.update(market_access.review(body.source_url, body.checklist, body.note))
        elif body.status == "signed_off":
            if len(body.note.strip()) < 10 or not p.get("source_url") or set(p.get("checklist", [])) != set(market_access.CHECKLIST):
                raise ValueError("Verify the reviewed scope and add a sign-off note")
            changes.update(signed_by=actor, signed_at=_now().isoformat())
            p["signed_off_by"] = actor
        elif body.status == "submitted_externally":
            if not body.external_reference.strip():
                raise ValueError("Record the reference from the actual agency submission")
            changes["submitted_reference"] = body.external_reference.strip()
        elif body.status == "accepted":
            p.update(market_access.acceptance(body.authorization_number, body.certificate_url,
                        body.issued_on, body.expires_on, body.no_expiry_attested, _now().date()))
            changes["certificate_url"] = body.certificate_url
        elif body.status in ("rejected", "void", "draft"):
            if len(body.note.strip()) < 10:
                raise ValueError("Explain the decision or correction")
            if body.status == "draft":
                for key in ("source_url", "checklist", "review_note", "signed_off_by"):
                    p.pop(key, None)
                changes.update(signed_by=None, signed_at=None, submitted_reference=None)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    changes["payload"] = {"market_access": p}
    # Compare-and-set: concurrent review or submission cannot overwrite a newer decision.
    try:
        saved = observed_rows(db.table(T_PACKETS).update(changes).eq("id", case_id)
                              .eq("company_id", company_id).eq("status", current)
                              .eq("updated_at", row["updated_at"]).execute())
    except Exception as exc:
        raise source_error(T_PACKETS, exc) from exc
    if len(saved) != 1 or saved[0].get("company_id") != company_id:
        raise HTTPException(409, "Application changed or update was not confirmed; reload")
    return market_access.public_case(saved[0], _now().date())


# ─── Journey ─────────────────────────────────────────────────────────────────


class JourneyBody(BaseModel):
    item_type: str = Field(..., max_length=60)
    title: str = Field(..., min_length=2, max_length=200)
    jurisdiction_code: Optional[str] = Field(default=None, max_length=60)
    product_category: Optional[str] = Field(default=None, max_length=20)
    direction: str = Field(default="any", pattern="^(domestic|import|export|any)$")
    sku: Optional[str] = Field(default=None, max_length=80)
    brand_name: Optional[str] = Field(default=None, max_length=200)
    reference_number: Optional[str] = Field(default=None, max_length=120)
    issued_on: Optional[date] = None
    expires_on: Optional[date] = None
    due_on: Optional[date] = None
    renewal_reminder_days: Optional[int] = Field(default=None, ge=0, le=730)
    document_url: Optional[str] = Field(default=None, max_length=1000)
    details: dict = Field(default_factory=dict)


def _stage_for(item_type: str) -> str:
    for stage, types in workflows.JOURNEY_STAGES.items():
        if item_type in types:
            return stage
    raise HTTPException(status_code=422, detail="Unknown journey item type")


@router.get("/journey/types")
async def journey_types(user: dict = Depends(READ)):
    return {"stages": {k: list(v) for k, v in workflows.JOURNEY_STAGES.items()},
            "statuses": list(workflows.JOURNEY_STATUSES)}


@router.get("/journey/checklists/{item_type}")
async def journey_checklist(item_type: str, user: dict = Depends(READ)):
    _stage_for(item_type)
    return workflows.checklist_for(item_type)


@router.post("/journey/items", status_code=201)
async def create_journey_item(body: JourneyBody, user: dict = Depends(WRITE), db=Depends(get_db)):
    company_id, actor = _identity(user)
    stage = _stage_for(body.item_type)
    if body.document_url and not rulebook.is_https_url(body.document_url):
        raise HTTPException(status_code=422, detail="document_url must be https")
    if body.jurisdiction_code:
        try:
            rulebook.jurisdiction_level(body.jurisdiction_code.upper())
        except RulebookError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.product_category and body.product_category not in rulebook.PRODUCT_CATEGORIES:
        raise HTTPException(status_code=422, detail="Unknown product category")
    saved = _insert(db, T_JOURNEY, {
        "company_id": company_id, "stage": stage, "item_type": body.item_type, "title": body.title,
        "jurisdiction_code": body.jurisdiction_code.upper() if body.jurisdiction_code else None,
        "product_category": body.product_category, "direction": body.direction,
        "sku": body.sku, "brand_name": body.brand_name, "status": "not_started",
        "reference_number": body.reference_number,
        "issued_on": body.issued_on.isoformat() if body.issued_on else None,
        "expires_on": body.expires_on.isoformat() if body.expires_on else None,
        "due_on": body.due_on.isoformat() if body.due_on else None,
        "renewal_reminder_days": (body.renewal_reminder_days
                                  if body.renewal_reminder_days is not None
                                  else workflows.default_reminder_days(body.item_type)),
        "document_url": body.document_url,
        "checklist": workflows.checklist_for(body.item_type)["items"],
        "details": body.details, "created_by": actor,
    })
    _event(db, company_id=company_id, actor=actor, subject_type="journey_item",
           subject_id=str(saved["id"]), event_type="created", to_status="not_started")
    return {k: v for k, v in saved.items() if k != "company_id"}


@router.get("/journey/items")
async def list_journey_items(sku: Optional[str] = Query(default=None, max_length=80),
                             user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    query = db.table(T_JOURNEY).select("*").eq("company_id", company_id)
    if sku:
        query = query.eq("sku", sku)
    rows = _rows(T_JOURNEY, query)
    today = _now().date()
    items = []
    for r in rows:
        item = {k: v for k, v in r.items() if k != "company_id"}
        item["reminder"] = workflows.journey_reminder(r, today)
        items.append(item)
    items.sort(key=lambda r: (r["stage"], str(r.get("expires_on") or "9999"), r["title"]))
    return {"items": items,
            "reminders": [i["reminder"] for i in items if i["reminder"]]}


class JourneyStatusBody(BaseModel):
    status: str = Field(..., max_length=20)
    note: str = Field(default="", max_length=2000)
    reference_number: Optional[str] = Field(default=None, max_length=120)
    issued_on: Optional[date] = None
    expires_on: Optional[date] = None
    document_url: Optional[str] = Field(default=None, max_length=1000)
    checklist: Optional[list[dict]] = None


@router.post("/journey/items/{item_id}/status")
async def journey_status(item_id: str, body: JourneyStatusBody, user: dict = Depends(WRITE),
                         db=Depends(get_db)):
    company_id, actor = _identity(user)
    row = _get_owned(db, T_JOURNEY, item_id, company_id)
    changes: dict[str, Any] = {}
    if body.status != row["status"]:
        try:
            workflows.check_transition(workflows.JOURNEY_TRANSITIONS, row["status"], body.status)
        except workflows.WorkflowError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        changes["status"] = body.status
    if body.reference_number is not None:
        changes["reference_number"] = body.reference_number
    if body.issued_on:
        changes["issued_on"] = body.issued_on.isoformat()
    if body.expires_on:
        changes["expires_on"] = body.expires_on.isoformat()
    if body.document_url:
        if not rulebook.is_https_url(body.document_url):
            raise HTTPException(status_code=422, detail="document_url must be https")
        changes["document_url"] = body.document_url
    if body.checklist is not None:
        if len(body.checklist) > 50 or not all(
                isinstance(i.get("label"), str) and isinstance(i.get("done"), bool)
                for i in body.checklist):
            raise HTTPException(status_code=422, detail="Invalid checklist")
        changes["checklist"] = [{"label": i["label"][:200], "done": i["done"]} for i in body.checklist]
    if not changes:
        raise HTTPException(status_code=422, detail="Nothing to change")
    saved = _update(db, T_JOURNEY, item_id, company_id, changes)
    _event(db, company_id=company_id, actor=actor, subject_type="journey_item", subject_id=item_id,
           event_type="updated", from_status=row["status"], to_status=saved.get("status"),
           note=body.note, source_url=changes.get("document_url"),
           snapshot={"fields": sorted(changes.keys())})
    return {k: v for k, v in saved.items() if k != "company_id"}


@router.get("/journey/items/{item_id}/history")
async def journey_history(item_id: str, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    _get_owned(db, T_JOURNEY, item_id, company_id)
    return {"events": _history(db, company_id, "journey_item", item_id)}


# ─── Trade practice ──────────────────────────────────────────────────────────


class TradeBody(BaseModel):
    kind: str = Field(..., max_length=20)
    value_usd: str = Field(..., max_length=30)
    jurisdictions: list[str] = Field(..., min_length=1, max_length=20)
    product_category: str = Field(default="all", max_length=20)


@router.post("/trade-practice/check")
async def trade_practice_check(body: TradeBody, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    try:
        return workflows.check_trade_practice(
            kind=body.kind, value_usd=body.value_usd,
            jurisdictions=[j.upper() for j in body.jurisdictions],
            product_category=body.product_category, resolver=_resolver(db, company_id))
    except (workflows.WorkflowError, RulebookError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ─── Recalls ─────────────────────────────────────────────────────────────────

class _RecordedLots:
    """Who received a lot, from the company's own lot records in Logistics.

    None means the records cannot answer (unavailable, or this lot was never
    recorded), so nobody reads silence as "no customers are affected".
    """

    def __init__(self, db):
        self._store = SupabaseLotStore(db)

    def find_distribution(self, company_id: str, sku: str, lot_code: str) -> Optional[list[dict]]:
        try:
            report = self._store.load(company_id).recall(sku, lot_code).to_dict()
        except LotStoreUnavailable:
            return None
        return report["shipments_to_customers"] if report["found"] else None


class RecallStepBody(BaseModel):
    step: int = Field(..., ge=0, le=49)
    done: bool


class RecallBody(BaseModel):
    sku: str = Field(..., min_length=1, max_length=80)
    lot_code: str = Field(..., min_length=1, max_length=80)
    reason: str = Field(..., min_length=5, max_length=2000)
    severity: str = Field(default="undetermined", pattern="^(undetermined|low|medium|high)$")


@router.post("/recalls", status_code=201)
async def open_recall(body: RecallBody, user: dict = Depends(APPROVE), db=Depends(get_db)):
    company_id, actor = _identity(user)
    affected = workflows.recall_affected(_RecordedLots(db), company_id, body.sku, body.lot_code)
    saved = _insert(db, T_RECALLS, {
        "company_id": company_id, "sku": body.sku, "lot_code": body.lot_code, "reason": body.reason,
        "severity": body.severity, "status": "open", "affected": affected,
        "steps": [{"label": s, "done": False} for s in workflows.RECALL_STEPS], "opened_by": actor,
    })
    _event(db, company_id=company_id, actor=actor, subject_type="recall", subject_id=str(saved["id"]),
           event_type="opened", to_status="open",
           snapshot={"sku": body.sku, "lot_code": body.lot_code,
                     "traceability_connected": affected["traceability_connected"]})
    return {k: v for k, v in saved.items() if k != "company_id"}


@router.get("/recalls")
async def list_recalls(sku: Optional[str] = Query(default=None, max_length=80),
                       lot_code: Optional[str] = Query(default=None, max_length=80),
                       user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    query = db.table(T_RECALLS).select("*").eq("company_id", company_id)
    if sku:
        query = query.eq("sku", sku)
    if lot_code:
        query = query.eq("lot_code", lot_code)
    rows = _rows(T_RECALLS, query)
    return {"recalls": [{k: v for k, v in r.items() if k != "company_id"} for r in rows]}


@router.post("/recalls/{recall_id}/status")
async def recall_status(recall_id: str, body: StatusBody, user: dict = Depends(APPROVE),
                        db=Depends(get_db)):
    company_id, actor = _identity(user)
    row = _get_owned(db, T_RECALLS, recall_id, company_id)
    try:
        workflows.check_transition(workflows.RECALL_TRANSITIONS, row["status"], body.status)
    except workflows.WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    changes: dict[str, Any] = {"status": body.status}
    if body.status == "closed":
        if len(body.note.strip()) < 10:
            raise HTTPException(status_code=422, detail="Write a short summary before closing the recall")
        changes["closed_at"] = _now().isoformat()
    saved = _update(db, T_RECALLS, recall_id, company_id, changes)
    _event(db, company_id=company_id, actor=actor, subject_type="recall", subject_id=recall_id,
           event_type="status_changed", from_status=row["status"], to_status=body.status,
           note=body.note)
    return {k: v for k, v in saved.items() if k != "company_id"}


@router.post("/recalls/{recall_id}/steps")
async def recall_step(recall_id: str, body: RecallStepBody, user: dict = Depends(APPROVE),
                      db=Depends(get_db)):
    """Tick or untick one checklist step. It records work done by people; it does none itself."""
    company_id, actor = _identity(user)
    # The database stamps updated_at on every change, so an update that names the
    # version it read cannot undo a step another person ticked in between.
    for _attempt in range(4):
        row = _get_owned(db, T_RECALLS, recall_id, company_id)
        if row["status"] == "closed":
            raise HTTPException(status_code=409, detail="This recall is closed")
        steps = [dict(s) for s in row.get("steps") or []]
        if body.step >= len(steps):
            raise HTTPException(status_code=422, detail="Unknown step")
        steps[body.step]["done"] = body.done
        rows = _rows(T_RECALLS, db.table(T_RECALLS).update({"steps": steps}).eq("id", recall_id)
                     .eq("company_id", company_id).eq("updated_at", row["updated_at"]))
        if rows:
            saved = rows[0]
            break
    else:
        raise HTTPException(status_code=409, detail="Someone else is changing this recall. Try again.")
    _event(db, company_id=company_id, actor=actor, subject_type="recall", subject_id=recall_id,
           event_type="step_done" if body.done else "step_reopened",
           note=str(steps[body.step].get("label") or ""))
    return {k: v for k, v in saved.items() if k != "company_id"}


@router.get("/recalls/{recall_id}/history")
async def recall_history(recall_id: str, user: dict = Depends(READ), db=Depends(get_db)):
    company_id, _ = _identity(user)
    _get_owned(db, T_RECALLS, recall_id, company_id)
    return {"events": _history(db, company_id, "recall", recall_id)}


# ─── Calendar ────────────────────────────────────────────────────────────────


class CalendarEntryBody(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    due_on: date
    kind: str = Field(default="manual", pattern="^[a-z_]{3,40}$")
    jurisdiction_code: Optional[str] = Field(default=None, max_length=60)


@router.post("/calendar/entries", status_code=201)
async def add_calendar_entry(body: CalendarEntryBody, user: dict = Depends(WRITE),
                             db=Depends(get_db)):
    company_id, actor = _identity(user)
    saved = _insert(db, T_CALENDAR, {
        "company_id": company_id, "title": body.title, "due_on": body.due_on.isoformat(),
        "kind": body.kind,
        "jurisdiction_code": body.jurisdiction_code.upper() if body.jurisdiction_code else None,
        "status": "open", "created_by": actor,
    })
    _event(db, company_id=company_id, actor=actor, subject_type="calendar_entry",
           subject_id=str(saved["id"]), event_type="created", to_status="open")
    return {k: v for k, v in saved.items() if k != "company_id"}


@router.get("/calendar")
async def compliance_calendar(days: int = Query(default=90, ge=1, le=730),
                              user: dict = Depends(READ), db=Depends(get_db)):
    """One calendar: renewals, expiries, filing packets, manual entries and
    rulebook deadlines. Only VERIFIED deadline rules produce dates; the rest
    are listed under needs_confirmation with their official links."""
    company_id, _ = _identity(user)
    resolve = _resolver(db, company_id)
    resolutions = [resolve(rule_key="excise_return.due_rule", jurisdiction_code=code)
                   for code in ("US", "US-NY", "US-NJ", "US-FL")]
    resolutions.append(resolve(rule_key="operations_report.due_rule", jurisdiction_code="US"))
    try:
        return workflows.build_calendar(
            today=_now().date(), days=days,
            journey_items=_rows(T_JOURNEY, db.table(T_JOURNEY).select("*").eq("company_id", company_id)),
            packets=_rows(T_PACKETS, db.table(T_PACKETS).select("*").eq("company_id", company_id)),
            drafts=_rows(T_DRAFTS, db.table(T_DRAFTS).select("id,status,jurisdiction_code,period_start,period_end")
                         .eq("company_id", company_id)),
            manual=_rows(T_CALENDAR, db.table(T_CALENDAR).select("*").eq("company_id", company_id)),
            deadline_resolutions=resolutions)
    except (ValueError, TypeError) as exc:
        raise source_error("compliance_calendar", exc) from exc


# Operational oversight: restricted to existing compliance permissions.
@router.get("/controls/coverage")
async def control_coverage(state: str = Query(..., min_length=2, max_length=2),
                           category: str = Query(..., max_length=20),
                           user: dict = Depends(READ), db=Depends(get_db)):
    from app.intelligence.compliance.department.operational_controls import coverage
    company, _ = _identity(user)
    try:
        return coverage(_load_rules(db, company), company, state, category, _now())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/controls/attention")
async def control_attention(user: dict = Depends(READ), db=Depends(get_db)):
    from app.intelligence.compliance.department.operational_controls import attention
    company, _ = _identity(user)
    try:
        return {"items": attention(db, company, _now().date())}
    except Exception as exc:
        raise HTTPException(503, "Operational compliance evidence unavailable") from exc
