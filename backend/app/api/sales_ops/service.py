"""Returns analytics, customer issue alerts with drafted replies, and
"Where is my order?" answers."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_current_user, get_db
from app.api.insights._common import advisory_response
from app.intelligence.sales_ops import service as engine
from app.intelligence.sales_ops.common import ZERO, dec

from app.utils.company_date import company_today

from ._shared import (
    db_rows, enqueue_customer_draft, full_view, is_rep_scoped, load_sales_lines, perms,
    rep_owns_account, rows,
)

router = APIRouter()


def _desk(user: dict) -> None:
    if "view_orders" not in perms(user):
        raise HTTPException(403, "Only the order desk or managers can do this")


class ReturnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    return_ref: str = Field(min_length=1, max_length=150)
    account_ref: str = Field(min_length=1, max_length=150)
    account_name: str = Field(default="", max_length=150)
    sku: str = Field(min_length=1, max_length=120)
    lot_code: str = Field(default="", max_length=120)
    cases: str = Field(min_length=1, max_length=20)
    credit_amount: Optional[str] = Field(default=None, max_length=20)
    reason: str = Field(default="", max_length=1500)
    return_date: date


@router.post("/returns")
async def log_return(body: ReturnIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Record a return for analysis. Does not post stock or issue credit."""
    _desk(user)
    cases, credit = dec(body.cases), dec(body.credit_amount) if body.credit_amount else None
    if cases is None or cases <= 0:
        raise HTTPException(422, "cases must be positive")
    if credit is not None and credit < 0:
        raise HTTPException(422, "credit_amount cannot be negative")
    if body.return_date > date.today():
        raise HTTPException(422, "return_date cannot be in the future")
    record = {**body.model_dump(mode="json"), "cases": str(cases),
              "credit_amount": str(credit) if credit is not None else None,
              "reason_code": engine.classify_reason(body.reason),
              "company_id": user["company_id"], "created_by": user.get("sub")}
    try:
        written = rows(db.table("sales_return_records").upsert(
            record, on_conflict="company_id,return_ref").execute())
    except Exception as exc:
        raise HTTPException(503, "Return could not be saved") from exc
    if len(written) != 1:
        raise HTTPException(503, "Return save was not confirmed")
    return {**written[0], "inventory_posted": False, "credit_issued": False}


@router.get("/returns/analytics")
async def returns_analytics(days: int = Query(180, ge=7, le=366), user: dict = Depends(get_current_user),
                            adapter=Depends(get_adapter), db=Depends(get_db)):
    _desk(user)
    today = company_today(db, user["company_id"])
    since = today - timedelta(days=days - 1)
    returns = db_rows(lambda: db.table("sales_return_records").select("*").eq("company_id", user["company_id"])
                      .gte("return_date", since.isoformat()).execute(), "Returns")
    sold_sku: dict[str, Decimal] = {}
    sold_acct: dict[str, Decimal] = {}
    volume = "quickbooks_invoices"
    if full_view(user):
        try:
            lines, _ = await load_sales_lines(adapter, db, user, since, today)
            items = await adapter.get_inventory_merged()
            sku_of = {str(i.get("qb_id")): str(i.get("sku") or "") for i in items}
            for line in lines:
                if line.day < since or line.qty is None:
                    continue
                sku = sku_of.get(line.item_id) or line.item_id
                sold_sku[sku] = sold_sku.get(sku, ZERO) + line.qty
                sold_acct[line.account_id] = sold_acct.get(line.account_id, ZERO) + line.qty
        except Exception:
            volume = "unavailable"
    else:
        volume = "not_in_role"
    result = engine.returns_analytics(returns, sold_sku, sold_acct)
    return advisory_response({**result, "days": days, "sales_volume_source": volume}, source="connected_data")


class IssueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_ref: str = Field(min_length=1, max_length=150)
    account_name: str = Field(default="", max_length=150)
    to_email: str = Field(min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    issue_type: Literal["return", "quality", "late_delivery", "billing", "other"]
    details: str = Field(default="", max_length=1000)


@router.post("/issues")
async def customer_issue(body: IssueIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Log a customer issue and draft a reply. The reply waits for approval."""
    if "view_orders" not in perms(user):
        if not (is_rep_scoped(user) and rep_owns_account(db, user, body.account_ref)):
            raise HTTPException(403, "You can only raise issues for your own accounts")
    draft = engine.draft_issue_reply(account_name=body.account_name, issue_type=body.issue_type,
                                     details=body.details)
    queued = await enqueue_customer_draft(db, user, to=body.to_email, subject=draft["subject"],
                                          body=draft["body"],
                                          context={"kind": "customer_issue", "account_ref": body.account_ref,
                                                   "issue_type": body.issue_type})
    return {"alert": {"account_ref": body.account_ref, "issue_type": body.issue_type,
                      "details": body.details}, "draft": draft, **queued, "sent": False}


@router.get("/where-is-my-order")
async def where_is_my_order(q: str = Query(..., min_length=1, max_length=150),
                            user: dict = Depends(get_current_user), db=Depends(get_db)):
    if not ("view_orders" in perms(user) or is_rep_scoped(user)):
        raise HTTPException(403, "Your role cannot look up orders")

    def call():
        query = db.table("order_queue").select(
            "id,source_ref,account_name,account_ref,notes,lines,status,hold_reason,delivery_date,"
            "requested_date,updated_at,created_at,assigned_rep_id").eq("company_id", user["company_id"])
        if "view_orders" not in perms(user):
            query = query.eq("assigned_rep_id", user.get("sub"))
        return query.order("created_at", desc=True).limit(500).execute()
    return engine.where_is_my_order(db_rows(call, "Order queue"), q)
