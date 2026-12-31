"""Put one approved order into QuickBooks as an estimate.

An estimate bills nobody and moves no stock. It is written only when a person
presses the button, and only when all of these are true: the server allows it,
the company switched it on for this kind of order (desk or rep), automation is
not paused, nothing on the order is open, and the order still looks the way the
person saw it. An order can never become two estimates: only one press can
claim it, and after an interrupted try QuickBooks is searched before writing.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Mapping, Optional

import httpx

from app.intelligence.sales_ops.common import clean, dec, money
from app.order_entry import store

log = logging.getLogger(__name__)
_NAMESPACE = uuid.UUID("0c4b8f43-41b7-4c39-9f0e-6f4f0b0b8a5d")
STUCK_AFTER = timedelta(minutes=5)


class EntryError(RuntimeError):
    """The order was not entered; the message is safe to show."""


def writes_allowed(db, company_id: str, settings: Mapping[str, Any], *, rep: bool, adapter: Any = None) -> tuple[bool, str]:
    from app.config import get_settings
    from app.safety.kill_switch import KillSwitch

    if get_settings().quickbooks_order_entry_enabled is not True:
        return False, "Entering orders in QuickBooks is switched off on the server"
    if not settings.get("send_rep_orders" if rep else "send_desk_orders"):
        return False, f"Entering {'sales rep' if rep else 'order entry'} orders in QuickBooks is switched off"
    if KillSwitch(db).is_paused(company_id):
        return False, "Automation is paused"
    if adapter is not None and not adapter.can_create_estimates():
        return False, "This works with QuickBooks Online only"
    return True, ""


def marker(order_id: str) -> str:
    return f"Lion BI order {order_id}"


def estimate_values(order: Mapping[str, Any], on: date, person: str) -> dict:
    match = order["match_result"]
    lines = []
    for line in match["lines"]:
        if line.get("removed"):
            continue
        lines.append({"item_id": line["item_id"], "qty": str(dec(line["qty"])), "price": line["price"], "amount": line["amount"]})
    notes = [marker(order["id"]), f"Approved by {person}" if person else ""]
    if order.get("requested_date"):
        notes.append(f"Wanted by {order['requested_date']}")
    return {"customer_id": match["customer"]["customer_id"], "date": on.isoformat(), "lines": lines, "private_note": " | ".join(n for n in notes if n),
            "customer_note": f"PO {clean(order['po_number'], 40)}" if order.get("po_number") else ""}


def differences(values: Mapping[str, Any], saved: Mapping[str, Any]) -> bool:
    """Whether QuickBooks holds anything other than what was approved."""
    want = [(x["item_id"], Decimal(x["qty"]), Decimal(x["amount"])) for x in values["lines"]]
    return (saved["customer_id"] != values["customer_id"] or sorted(want) != sorted(saved["lines"])
            or saved["total"] != sum((x[2] for x in want), Decimal("0")))


def _explain(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500:
        try:
            errors = exc.response.json()["Fault"]["Error"]
            text = clean(errors[0].get("Detail") or errors[0].get("Message"), 180)
        except Exception:
            text = ""
        return f"QuickBooks did not accept it{': ' + text if text else ''}"[:290]
    return "QuickBooks did not answer. Press the button again: it checks first, so it cannot be entered twice"


def _set(db, company_id: str, order_id: str, expected: str, changes: Mapping[str, Any]) -> Optional[dict]:
    written = store.rows(db.table("order_queue").update({**changes, "updated_at": store.now_iso()}).eq("company_id", company_id)
                         .eq("id", order_id).eq("entry_state", expected).execute())
    return written[0] if len(written) == 1 else None


def _claim(db, company_id: str, order: Mapping[str, Any], user_id: Optional[str]) -> bool:
    """Only one press can move the order to "sending"."""
    now = datetime.now(timezone.utc)
    state = order.get("entry_state") or "none"
    query = (db.table("order_queue").update({"entry_state": "sending", "entry_started_at": now.isoformat(), "entered_by": user_id, "entry_note": "",
                                             "status": "new" if order["status"] == "needs_review" else order["status"], "updated_at": now.isoformat()})
             .eq("company_id", company_id).eq("id", order["id"]).eq("entry_state", state).eq("status", order["status"]))
    if state == "sending":
        started = order.get("entry_started_at")
        if started and now - datetime.fromisoformat(str(started).replace("Z", "+00:00")) < STUCK_AFTER:
            return False
        query = query.eq("entry_started_at", started)
    return len(store.rows(query.execute())) == 1


async def enter(db, company_id: str, adapter: Any, order: Mapping[str, Any], *, user_id: Optional[str], person: str, on: date) -> dict:
    """Create the estimate and save its number. Raises EntryError when it was not entered."""
    values = estimate_values(order, on, person)
    earlier = order.get("entry_started_at")
    if not _claim(db, company_id, order, user_id):
        raise EntryError("This order is already being entered. Reload in a minute")
    try:
        saved = None
        if earlier:
            since = datetime.fromisoformat(str(earlier).replace("Z", "+00:00")).date() - timedelta(days=2)
            saved = await adapter.find_estimate(marker(order["id"]), since)
        if saved is None:
            content = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
            saved = await adapter.create_estimate(values, request_id=str(uuid.uuid5(_NAMESPACE, f"{company_id}:{order['id']}:{content}")))
    except Exception as exc:
        log.warning("Order entry write failed (%s)", type(exc).__name__)
        note = _explain(exc)
        _set(db, company_id, order["id"], "sending", {"entry_state": "failed", "entry_note": note})
        raise EntryError(note) from exc
    number = saved["number"] or saved["id"]
    changes = {"entry_state": "entered", "qb_estimate_id": saved["id"], "qb_estimate_number": number, "entered_at": store.now_iso(),
               "entry_note": "QuickBooks saved something different from what you approved. Open the estimate and check it"
               if differences(values, saved) else ""}
    try:
        written = _set(db, company_id, order["id"], "sending", changes)
    except Exception:
        written = None
    if written is None:
        # The estimate exists; the next press finds it by its marker.
        raise EntryError(f"Estimate {number} was made in QuickBooks but could not be noted here. Press the button again in a few minutes")
    if written.get("status") == "cancelled":
        # Somebody cancelled it while QuickBooks was answering. Their choice stands.
        note = f"This order was cancelled while it was being entered. Delete estimate {number} in QuickBooks"
        written = _set(db, company_id, order["id"], "entered", {"entry_note": note}) or {**written, "entry_note": note}
    return {**written, "total_entered": money(saved["total"])}
