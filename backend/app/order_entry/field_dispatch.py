"""Route rep orders without bypassing the existing durable email approval flow."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Mapping

from app.actions.outbound_email import valid_address

_NAMESPACE = uuid.UUID("e92d096a-d5a4-499c-8848-a8ddd1545a88")


def route(settings: Mapping) -> dict:
    mode = settings.get("field_order_route") or "queue"
    recipient = str(settings.get("field_order_email") or "").strip()
    if mode not in ("queue", "email", "quickbooks"):
        raise ValueError("Unknown field order route")
    if mode == "email" and not valid_address(recipient):
        raise ValueError("Configure one valid order email address in Sales Desk settings")
    return {"mode": mode, "recipient": recipient if mode == "email" else ""}


def order_route(order: Mapping) -> dict:
    return (order.get("asked") or {}).get("field_dispatch") or {"mode": "queue", "recipient": ""}


def draft_id(company: str, source_ref: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"{company}:{source_ref}"))


def _one_line(value, max_length=200):
    return " ".join(str(value or "").split())[:max_length]


def email_content(order: Mapping) -> dict:
    """Exact original requested lines, including shortages, not purchase promises."""
    dispatch = order_route(order)
    if dispatch["mode"] != "email" or not valid_address(dispatch.get("recipient")):
        raise ValueError("This order does not have an approved email routing destination")
    asked = order.get("asked") or {}
    customer = _one_line(asked.get("customer") or order.get("account_name"))
    lines = ["New sales order request", "", f"Customer: {customer}",
             f"Account: {_one_line(asked.get('customer_id') or order.get('account_ref'))}",
             f"Ship-to: {_one_line(asked.get('field_customer_address')) or 'Confirm' }",
             f"Sales rep: {_one_line(asked.get('field_rep_name')) or 'Assigned representative'}",
             f"Order reference: {_one_line(order.get('source_ref'), 100)}",
             f"Requested delivery: {_one_line(order.get('requested_date')) or 'Next available; confirm'}",
             "", "Requested cases:"]
    for item in asked.get("lines") or []:
        lines.append(f"- {_one_line(item.get('sku'))} | {_one_line(item.get('text'))}: {_one_line(item.get('qty'))} cases")
    for short in asked.get("field_stock_snapshot") or []:
        if short.get("potential_backorder") not in ("0", None):
            lines.append(f"Potential backorder for item {_one_line(short.get('item_id'))}: {_one_line(short.get('potential_backorder'))} cases")
        elif short.get("on_hand") is None:
            lines.append(f"Availability unknown for item {_one_line(short.get('item_id'))}")
    lines.extend(["", "Please confirm prices, availability and delivery. This request includes any unfilled demand; no stock is reserved."])
    return {"to": dispatch["recipient"], "subject": f"Lion BI order request — {customer}"[:300],
            "body": "\n".join(lines), "source": "lionbi_field_order",
            "field_source_ref": order["source_ref"]}


def prepare_email(db, company: str, actor: str, order: Mapping) -> str:
    """Idempotently save one original order email for the normal human approval queue."""
    content = email_content(order)
    ref = draft_id(company, order["source_ref"])
    now = datetime.now(timezone.utc)
    result = db.table("drafts").upsert({
        "id": ref, "company_id": company, "created_by": actor, "action_type": "email_reply",
        "content": content, "status": "pending", "created_at": now.isoformat(),
        "expires_at": (now + timedelta(days=7)).isoformat(),
    }, on_conflict="id", ignore_duplicates=True).execute()
    if not getattr(result, "data", None):
        rows = db.table("drafts").select("id,content").eq("company_id", company).eq("id", ref).execute().data or []
        if not rows or rows[0].get("content") != content:
            raise RuntimeError("Could not confirm the original order email draft")
    return ref
