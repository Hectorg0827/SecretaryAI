"""Rate Changes: the monthly law, tax and tariff review and what each
department has done about every change found."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api._desk_access import LEADERS, VIEWERS, desk_user
from app.api.deps import get_db
from app.api.pricing_desk import guard
from app.intelligence.pricing.rate_library import BY_KEY
from app.pricing_desk import review, store, workflow

router = APIRouter()
REPORTERS = LEADERS | {"compliance", "pricing_billbacks"}
_DEPARTMENT_OF = {"compliance": "compliance", "pricing_billbacks": "pricing", "finance_controller": "finance"}


@router.get("")
def list_changes(user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    company_id = user["company_id"]
    try:
        changes = (db.table(workflow.T_CHANGES).select("*").eq("company_id", company_id).order("created_at", desc=True).limit(100).execute().data) or []
        steps = (db.table(workflow.T_STEPS).select("*").eq("company_id", company_id).order("due_on").limit(1000).execute().data) or []
        prices = (db.table(workflow.T_PROPOSALS).select("id,company_id,rate_change_id,status,posting_state").eq("company_id", company_id)
                  .order("created_at", desc=True).limit(2000).execute().data) or []
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Rate changes are unavailable") from exc
    today = workflow.today().isoformat()
    mine = _DEPARTMENT_OF.get(user["role"])
    out = []
    for change in changes:
        own_steps = [{k: s.get(k) for k in ("department", "step_key", "instruction", "due_on", "status", "done_at", "note")} |
                     {"overdue": s["status"] == "open" and str(s["due_on"])[:10] < today,
                      "can_finish": s["status"] == "open" and s["step_key"] in ("check_source", "review_cash")
                      and (user["role"] in LEADERS or s["department"] == mine)}
                     for s in steps if s["rate_change_id"] == change["id"]]
        own = [p for p in prices if p.get("rate_change_id") == change["id"]]
        out.append({k: v for k, v in change.items() if k != "company_id"} | {
            "steps": own_steps, "prices": {"proposed": sum(p["status"] == "proposed" for p in own), "approved": sum(p["status"] == "approved" for p in own),
                                           "to_post": sum(p["posting_state"] in ("to_post", "mismatch") for p in own),
                                           "posted": sum(p["posting_state"] == "posted" for p in own)}})
    return {"changes": out, "can_confirm": user["role"] in LEADERS, "can_report": user["role"] in REPORTERS}


class ReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rate_key: Annotated[str, Field(max_length=200)]
    new_value: Annotated[str, Field(pattern=r"^[0-9]{1,6}(?:\.[0-9]{1,6})?$")]
    effective_on: date
    source_url: Annotated[str, Field(pattern=r"^https://\S+$", max_length=1000)]
    note: str = Field("", max_length=1000)


@router.post("", status_code=201)
def report_change(body: ReportInput, user: dict = Depends(desk_user(REPORTERS)), db=Depends(get_db)):
    """A person saw a change first (for example a new tariff on the news)."""
    rate = BY_KEY.get(body.rate_key)
    if rate is None:
        raise HTTPException(status_code=422, detail="Choose a rate from the list")
    if not review.official(body.source_url):
        raise HTTPException(status_code=422, detail="Use the link to the official government page (it ends in .gov)")
    result = guard(workflow.create_change, db, user["company_id"], actor=user["sub"], found_by="person", rule_key=rate.rule_key,
                   jurisdiction=rate.jurisdiction, category=rate.category, title=rate.title, new_value=Decimal(body.new_value), unit=rate.unit,
                   value_json=rate.json, effective_on=body.effective_on, source_url=body.source_url, evidence=body.note)
    return {"id": result["change"]["id"], **{k: v for k, v in result.items() if k != "change"}}


class ConfirmInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checked_official_link: Literal[True]
    effective_on: Optional[date] = None
    new_value: Optional[Annotated[str, Field(pattern=r"^[0-9]{1,6}(?:\.[0-9]{1,6})?$")]] = None


@router.post("/{change_id}/confirm")
def confirm(change_id: UUID, body: ConfirmInput, user: dict = Depends(desk_user(LEADERS)), db=Depends(get_db)):
    result = guard(workflow.confirm_change, db, user["company_id"], str(change_id), user["sub"], effective_on=body.effective_on,
                   new_value=Decimal(body.new_value) if body.new_value else None)
    return {k: v for k, v in result.items() if k != "change"}


class DismissInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/{change_id}/dismiss")
def dismiss(change_id: UUID, body: DismissInput, user: dict = Depends(desk_user(LEADERS)), db=Depends(get_db)):
    guard(workflow.dismiss_change, db, user["company_id"], str(change_id), user["sub"], body.reason)
    return {"dismissed": True}


class StepInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    department: Literal["compliance", "pricing", "finance", "leadership"]
    step_key: str = Field(pattern=r"^[a-z_]{3,40}$")
    note: str = Field("", max_length=1000)


@router.post("/{change_id}/steps/done")
def step_done(change_id: UUID, body: StepInput, user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    if user["role"] not in LEADERS and _DEPARTMENT_OF.get(user["role"]) != body.department:
        raise HTTPException(status_code=403, detail="This step belongs to another department")
    guard(workflow.complete_step, db, user["company_id"], str(change_id), body.department, body.step_key, user["sub"], body.note)
    return {"done": True}


@router.get("/reviews")
def list_reviews(user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    try:
        rows = (db.table(review.T_REVIEWS).select("id,company_id,review_month,results,summary,started_by,updated_at").eq("company_id", user["company_id"])
                .order("review_month", desc=True).limit(12).execute().data) or []
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Reviews are unavailable") from exc
    return {"reviews": [{k: v for k, v in r.items() if k != "company_id"} for r in rows], "can_run": user["role"] in REPORTERS}


@router.post("/reviews/run")
def run_review_now(user: dict = Depends(desk_user(REPORTERS)), db=Depends(get_db)):
    """Run this month's review now instead of waiting for the 1st."""
    return guard(review.run_review, db, user["company_id"], started_by="person", actor=user["sub"])["summary"]
