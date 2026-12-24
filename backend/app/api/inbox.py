"""
Unified Inbox API
─────────────────
Aggregates emails, inventory alerts, pending approvals, and account health
events into a single prioritised feed — the "single pane of glass" data layer.

GET  /api/inbox              → unified feed (sorted: unread → priority → type)
PATCH /api/inbox/{id}/read   → mark an item as read
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.rbac import get_current_user
from app.config import get_settings

log = logging.getLogger(__name__)
router = APIRouter(tags=["inbox"])

# ── Types ─────────────────────────────────────────────────────────────────────

ItemType = Literal["email", "alert", "approval", "health_event"]
Priority = Literal["high", "medium", "low"]

_PRIORITY_WEIGHT = {"high": 0, "medium": 1, "low": 2}
_TYPE_WEIGHT     = {"approval": 0, "alert": 1, "email": 2, "health_event": 3}


class InboxItem(BaseModel):
    id:       str
    type:     ItemType
    priority: Priority
    title:    str
    subtitle: str
    timestamp: str
    is_read:  bool
    payload:  dict


class InboxFeed(BaseModel):
    items:        list[InboxItem]
    unread_count: int
    total_count:  int


def _sort_key(item: InboxItem) -> tuple:
    return (
        0 if not item.is_read else 1,
        _PRIORITY_WEIGHT[item.priority],
        _TYPE_WEIGHT[item.type],
    )


# ── GET /api/inbox ─────────────────────────────────────────────────────────────

def _draft_total(content: dict):
    """The total saved on an order draft; None when it is not known yet."""
    from decimal import Decimal, InvalidOperation
    try:
        total = Decimal(str(content.get("subtotal")))
    except InvalidOperation:
        return None
    return total if total.is_finite() else None


@router.get("", response_model=InboxFeed)
async def get_inbox_feed(
    filter_type: Optional[str] = Query(None, alias="filter"),
    limit: int = Query(50, le=200),
    user: dict = Depends(get_current_user),
):
    """Return unified inbox sorted by urgency."""
    company_id: str = user["company_id"]
    role: str = user.get("role", "viewer")

    from supabase import create_client
    settings = get_settings()
    db = create_client(settings.supabase_url, settings.supabase_service_role_key)

    items: list[InboxItem] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    # ── 1. Pending approvals (owner / manager) ─────────────────────────────
    if role in ("owner", "manager"):
        try:
            res = (
                db.table("drafts")
                .select("id, action_type, content, created_at, expires_at")
                .eq("company_id", company_id)
                .eq("status", "pending")
                .order("created_at", desc=True)
                .limit(20)
                .execute()
            )
            for d in res.data or []:
                if is_expired(d):
                    continue
                atype   = d.get("action_type", "")
                content = d.get("content") or {}
                if "email" in atype:
                    title    = f"Email draft — {content.get('to', 'unknown recipient')}"
                    subtitle = content.get("subject", "No subject")
                elif "purchase_order" in atype:
                    vendor   = content.get("vendor_name") or content.get("product_name") or "Unknown vendor"
                    total    = _draft_total(content)
                    title    = f"PO draft — {vendor}"
                    subtitle = f"${total:,.2f} awaiting approval" if total is not None else "Review required"
                else:
                    title    = atype.replace("_", " ").title()
                    subtitle = "Awaiting your approval"

                items.append(InboxItem(
                    id=f"approval:{d['id']}",
                    type="approval",
                    priority="high",
                    title=title,
                    subtitle=subtitle,
                    timestamp=d["created_at"],
                    is_read=False,
                    payload={"draft_id": d["id"], "action_type": atype, "content": content},
                ))
        except Exception as exc:
            log.warning("inbox: approvals load failed (%s)", type(exc).__name__)

    # ── 2. Inventory alerts ────────────────────────────────────────────────
    if role in ("owner", "manager", "back_office", "sales_rep"):
        try:
            res = (
                db.table("inventory")
                .select("id, qb_item_id, product_name, stock_status, total_qty, weeks_remaining")
                .eq("company_id", company_id)
                .in_("stock_status", ["out_of_stock", "critical", "low"])
                .order("weeks_remaining", desc=False)
                .limit(15)
                .execute()
            )
            for item in res.data or []:
                status = item.get("stock_status", "low")
                weeks  = item.get("weeks_remaining")
                priority: Priority = (
                    "high"   if status == "out_of_stock" else
                    "medium" if status == "critical"     else
                    "low"
                )
                weeks_txt = f"{weeks:.1f}w remaining" if weeks is not None else "qty unknown"
                source_item_id = str(item.get("qb_item_id") or item["id"])
                items.append(InboxItem(
                    id=f"alert:inv:{source_item_id}",
                    type="alert",
                    priority=priority,
                    title=item.get("product_name", "Unknown product"),
                    subtitle=f"{status.replace('_', ' ').title()} — {weeks_txt}",
                    timestamp=now_iso,
                    is_read=(status == "low"),
                    payload={
                        "item_id":       source_item_id,
                        "product_name":  item.get("product_name"),
                        "stock_status":  status,
                        "qty_on_hand":   item.get("total_qty"),
                        "weeks_remaining": weeks,
                    },
                ))
        except Exception as exc:
            log.warning("inbox: inventory load failed (%s)", type(exc).__name__)

    # ── 3. Priority emails (high + medium only) ────────────────────────────
    if role in ("owner", "manager"):
        try:
            # Mail already sorted by the Email page (email_triage).
            res = (
                db.table("email_triage")
                .select("id, from_name, from_email, subject, snippet, priority, category, suggested_action, created_at, reviewed_at")
                .eq("company_id", company_id)
                .eq("status", "open")
                .in_("priority", ["high", "medium"])
                .order("created_at", desc=True)
                .limit(20)
                .execute()
            )
            for email in res.data or []:
                items.append(InboxItem(
                    id=f"email:{email['id']}",
                    type="email",
                    priority=email["priority"],
                    title=email.get("from_name") or email.get("from_email") or "Unknown sender",
                    subtitle=email.get("subject") or "(no subject)",
                    timestamp=email.get("created_at") or now_iso,
                    is_read=email.get("reviewed_at") is not None,
                    payload=email,
                ))
        except Exception as exc:
            log.warning("inbox: emails load failed (%s)", type(exc).__name__)

    # ── 4. Account health events (at_risk / dormant) ───────────────────────
    if role in ("owner", "manager"):
        try:
            res = (
                db.table("accounts")
                .select("id, name, health_status, health_score, last_order_date")
                .eq("company_id", company_id)
                .in_("health_status", ["at_risk", "dormant"])
                .order("health_score")
                .limit(10)
                .execute()
            )
            for acc in res.data or []:
                status     = acc.get("health_status", "at_risk")
                last_order = (acc.get("last_order_date") or "")[:10]
                subtitle   = f"Last order: {last_order}" if last_order else "No recent orders"
                items.append(InboxItem(
                    id=f"health:{acc['id']}",
                    type="health_event",
                    priority="high" if status == "dormant" else "medium",
                    title=acc.get("name", "Unknown account"),
                    subtitle=f"{status.replace('_', ' ').title()} — {subtitle}",
                    timestamp=last_order or now_iso,
                    is_read=False,
                    payload={
                        "account_id":     acc["id"],
                        "account_name":   acc.get("name"),
                        "health_status":  status,
                        "health_score":   acc.get("health_score"),
                        "last_order_date": acc.get("last_order_date"),
                    },
                ))
        except Exception as exc:
            log.warning("inbox: health events load failed (%s)", type(exc).__name__)

    # ── Hide items this user snoozed ("Remind me later") until the time set ─
    from app.api.alert_actions import active_snoozes
    snoozed = active_snoozes(db, company_id, str(user.get("sub") or ""), datetime.now(timezone.utc))
    if snoozed:
        items = [i for i in items if ("inbox", i.id) not in snoozed]

    # ── Filter + sort + paginate ───────────────────────────────────────────
    if filter_type and filter_type != "all":
        items = [i for i in items if i.type == filter_type]

    items.sort(key=_sort_key)
    items = items[:limit]

    return InboxFeed(
        items=items,
        unread_count=sum(1 for i in items if not i.is_read),
        total_count=len(items),
    )


# ── PATCH /api/inbox/{id}/read ─────────────────────────────────────────────────

@router.patch("/{item_id}/read")
async def mark_inbox_item_read(
    item_id: str,
    user: dict = Depends(get_current_user),
):
    """Mark an inbox item as read. Handles email, approval, and health_event types."""
    from app.utils.log_safety import sanitize_log_value

    role = user.get("role", "viewer")
    if role == "viewer":
        raise HTTPException(status_code=403, detail="Viewers cannot modify inbox state")
    company_id: str = user["company_id"]

    if not item_id or ":" not in item_id:
        return {"ok": True}

    item_type = item_id.split(":")[0]
    if item_type == "email" and role not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Insufficient permissions to modify priority email state")

    from supabase import create_client
    settings = get_settings()
    db = create_client(settings.supabase_url, settings.supabase_service_role_key)

    try:
        if item_type == "email":
            email_id = item_id.split(":", 1)[1]
            db.table("email_triage").update({
                "reviewed_at": datetime.now(timezone.utc).isoformat(), "reviewed_by": user["sub"],
            }).eq("id", email_id).eq("company_id", company_id).is_("reviewed_at", "null").execute()
        # health, alerts, and approvals don't have a persisted "read" column in v1 — they clear when resolved
    except Exception as exc:
        log.warning("inbox: mark_read failed for %s (%s)", sanitize_log_value(item_id), type(exc).__name__)

    return {"ok": True}
