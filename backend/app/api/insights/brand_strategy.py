"""Strategy help: which brands, states and channels to grow, keep, fix or drop.

Ranked, explained lists from QuickBooks invoices for the last ``weeks``
against the equal period before. Channels come from the owner's customer
channel assignments (QuickBooks has no channel field); PUT /channels sets
one. Analysis only apart from that explicit setting.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.deps import get_adapter, get_db
from app.api.insights._brand_analyses import strategy_report
from app.api.insights._brand_data import load_brand_dataset
from app.api.insights._common import advisory_response
from app.auth.rbac import require_permission

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/brand-strategy"
TAG = "insights: brand strategy"
EDITORS = {"owner", "manager"}


@router.get("")
async def brand_strategy(
    weeks: int = Query(13, ge=4, le=52),
    min_margin_pct: int = Query(15, ge=0, le=90),
    user: dict = Depends(require_permission("view_financials")),
    adapter=Depends(get_adapter),
    db=Depends(get_db),
):
    ds = await load_brand_dataset(adapter, db, user["company_id"], days=weeks * 14, with_purchases=False)
    return advisory_response(strategy_report(ds, weeks=weeks, min_margin_pct=min_margin_pct),
                             source="connected_data")


class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str = Field(min_length=1, max_length=64)
    channel: Optional[Literal["on_premise", "off_premise", "chain", "distributor", "direct", "other"]] = None

    @field_validator("customer_id")
    @classmethod
    def _customer(cls, value: str) -> str:
        value = value.strip()
        if not value or not value.isprintable():
            raise ValueError("Invalid customer id")
        return value


@router.put("/channels")
async def set_customer_channel(
    body: ChannelUpdate,
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    """Set (or clear) a QuickBooks customer's sales channel. Owner/manager only."""
    if user.get("role") not in EDITORS:
        raise HTTPException(status_code=403, detail="Only an owner or manager can set channels")
    company_id = user["company_id"]
    try:
        written = db.table("customer_channel_assignments").upsert({
            "company_id": company_id, "customer_id": body.customer_id, "channel": body.channel,
            "updated_by": user.get("sub"), "updated_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="company_id,customer_id").execute()
    except Exception:
        log.warning("Customer channel write unavailable")
        raise HTTPException(status_code=503, detail="Channel could not be saved; nothing changed") from None
    rows = getattr(written, "data", None)
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("company_id") != company_id:
        raise HTTPException(status_code=503, detail="Channel save was not confirmed")
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=company_id, event_type="customer_channel_set",
                          actor_id=user.get("sub"), metadata={"customer_id": body.customer_id,
                                                              "channel": body.channel})
    except Exception:
        log.warning("Customer channel audit unavailable")
    return {"customer_id": body.customer_id, "channel": body.channel}
