"""Enter one approved order in QuickBooks and have QuickBooks email it.

Runs only when the owner or a manager presses "Approve and send". A second try
first looks for the purchase order the first one may have made, so there is
never a second one.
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

from app.bill_backs.requests import now_iso, rows
from app.intelligence.sales_ops.common import clean
from app.supplier_orders import build

log = logging.getLogger(__name__)
_NAMESPACE = uuid.UUID("0f0d5b0e-6c0a-4a57-8a5e-1d1c8f3b7a42")
STUCK_AFTER = timedelta(minutes=10)
SETTINGS = {"send_on": False, "proforma_days": 5}


class SendError(RuntimeError):
    """It did not finish; the message is safe to show."""


def read_settings(db, company_id: str) -> dict:
    found = rows(db.table("supplier_order_settings").select("*").eq("company_id", company_id).execute())
    return {**SETTINGS, **{k: v for k, v in (found[0] if found else {}).items() if k in SETTINGS and v is not None}}


def allowed(db, company_id: str, settings: Mapping[str, Any], adapter: Any = None) -> tuple[bool, str]:
    from app.config import get_settings
    from app.safety.kill_switch import KillSwitch

    if get_settings().quickbooks_supplier_orders_enabled is not True:
        return False, "Sending supplier orders through QuickBooks is switched off on the server"
    if not settings.get("send_on"):
        return False, "Sending supplier orders through QuickBooks is switched off. Turn it on in Settings below"
    if KillSwitch(db).is_paused(company_id):
        return False, "Automation is paused"
    if adapter is not None and adapter.supplier_invoices() is None:
        return False, "This works with QuickBooks Online only"
    return True, ""


def _set(db, company_id: str, order_id: str, values: Mapping[str, Any]) -> dict:
    saved = rows(db.table("supplier_orders").update({**values, "updated_at": now_iso()}).eq("company_id", company_id).eq("id", order_id)
                 .eq("status", "sending").execute())
    if len(saved) != 1:
        raise RuntimeError("The order changed meanwhile")
    return saved[0]


def _claim(db, company_id: str, order: Mapping[str, Any], values: Mapping[str, Any], actor: str, to: str) -> bool:
    """Only one press can move the order to "sending"."""
    now, state = datetime.now(timezone.utc), order["status"]
    # updated_at ties the approval to exactly the version that was checked.
    query = (db.table("supplier_orders").update({
        "status": "sending", "started_at": now.isoformat(), "qb_note": "", "approved": values, "approved_by": actor, "sent_to": to,
        "vendor_id": values["vendor_id"], "supplier": values["supplier"][:200], "updated_at": now.isoformat()})
        .eq("company_id", company_id).eq("id", order["id"]).eq("status", state).eq("updated_at", order["updated_at"]))
    if state == "sending" and now - datetime.fromisoformat(str(order["started_at"]).replace("Z", "+00:00")) < STUCK_AFTER:
        return False
    return len(rows(query.execute())) == 1


def _refusal(exc: Exception) -> Optional[str]:
    """QuickBooks' own reason when it certainly made nothing; None when we cannot know."""
    if not (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (400, 403, 422)):
        return None
    try:
        errors = exc.response.json()["Fault"]["Error"]
        return clean(errors[0].get("Detail") or errors[0].get("Message"), 200)
    except Exception:
        return ""


def differs(values: Mapping[str, Any], saved: Mapping[str, Any]) -> bool:
    want = sorted((x["item_id"], Decimal(x["qty"]), Decimal(x["amount"])) for x in values["lines"])
    return saved["vendor_id"] != values["vendor_id"] or want != sorted(saved["lines"]) or saved["total"] != Decimal(values["total"])


async def approve_and_send(db, company_id: str, adapter: Any, order: Mapping[str, Any], *, actor: str, to: str, on: date) -> dict:
    """Returns the order as sent. Raises SendError when it stopped; pressing again continues."""
    settings = read_settings(db, company_id)
    ok, why = allowed(db, company_id, settings, adapter)
    if not ok:
        raise SendError(why)
    again = order["status"] in ("failed", "sending")
    if not again and order["status"] != "review":
        raise SendError("This order was already sent or cancelled. Refresh the page")
    values = order["approved"] if again else build.order_values(order, on)
    if not _claim(db, company_id, order, values, actor, to):
        raise SendError("This order is already being sent, or it just changed. Refresh in a minute")
    qb, order_id, saved = adapter.supplier_invoices(), str(order["id"]), None
    try:
        if again:
            saved = (await qb.read_supplier_order(order["qb_po_id"]) if order.get("qb_po_id")
                     else await qb.find_supplier_order(values["number"], date.fromisoformat(values["date"]) - timedelta(days=2)))
        if saved is None:
            try:
                # The same content always has the same id, so QuickBooks itself refuses a second one.
                content = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
                saved = await qb.create_supplier_order({**values, "email": to}, request_id=str(uuid.uuid5(_NAMESPACE, f"{company_id}:{order_id}:{content}")))
            except Exception as exc:
                reason = _refusal(exc)
                if reason is None:
                    raise
                # Nothing was made, so the order opens again and can be corrected.
                note = f"QuickBooks did not accept it{': ' + reason if reason else ''}"[:290]
                _set(db, company_id, order_id, {"status": "review", "approved": None, "qb_note": note})
                raise SendError(note) from exc
        if order.get("qb_po_id") != saved["id"]:
            _set(db, company_id, order_id, {"qb_po_id": saved["id"], "qb_po_number": saved["number"][:40]})
        if differs(values, saved):
            raise SendError(f"Purchase order {saved['number']} in QuickBooks is not what you approved, so it was not emailed. Check it in QuickBooks")
        # Already emailed counts only for this address; a person may have corrected it since.
        reached = (saved.get("sent_to") or order.get("sent_to") or "").casefold() if saved["emailed"] else ""
        if reached != to.casefold():
            await qb.email_document("purchaseorder", saved["id"], to)
        return _set(db, company_id, order_id, {"status": "sent", "sent_on": on.isoformat(),
                                               "expected_by": (on + timedelta(days=int(settings["proforma_days"]))).isoformat()})
    except Exception as exc:
        if isinstance(exc, SendError):
            note = str(exc)
        elif saved:
            note = f"Purchase order {saved['number']} is in QuickBooks, but the email to the supplier was not confirmed. Press the button again"
        else:
            note = "QuickBooks did not answer. Press the button again: it checks first, so it cannot be entered twice"
        log.warning("Supplier order not sent (%s)", type(exc.__cause__ or exc).__name__)
        try:
            _set(db, company_id, order_id, {"status": "failed", "qb_note": note})
        except Exception:
            log.warning("Supplier order state not saved")      # or it already went back to review
        raise SendError(note) from exc


async def draft_follow_up(db, company_id: str, actor: str, order: Mapping[str, Any], company: str) -> None:
    """Put a follow-up in Pending Approvals and remember that we did."""
    from app.actions.engine import ActionEngine
    saved = await ActionEngine(db).process("email_reply", {**build.follow_up(order, company), "source": "supplier_order_follow_up", "requested_by": actor}, company_id, actor)
    if not saved.get("draft_id"):
        raise SendError("The follow-up could not be saved")
    rows(db.table("supplier_orders").update({"reminded_at": now_iso(), "reminders": min(100, int(order.get("reminders") or 0) + 1)})
         .eq("company_id", company_id).eq("id", order["id"]).execute())
