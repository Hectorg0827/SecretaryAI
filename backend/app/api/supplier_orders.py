"""New orders to our suppliers: write, check, approve and send, follow up on the proforma.

Costs are shown here, so only the owner and managers have access. Nothing
reaches QuickBooks or a supplier until one of them presses "Approve and send".
"""
from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Annotated, Any, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api._desk_access import LEADERS, desk_user
from app.api.deps import get_adapter, get_db
from app.bill_backs.requests import now_iso, rows
from app.connectors.errors import QuickBooksNotConnected
from app.intelligence.sales_ops.common import clean, dec
from app.intelligence.sales_ops.order_match import Catalog
from app.supplier_orders import build, send
from app.utils.company_date import company_today

log = logging.getLogger(__name__)
router = APIRouter()
leader = desk_user(LEADERS)
Email = Annotated[str, Field(min_length=5, max_length=254, pattern=r"^[^@,;<>\s]{1,64}@[^@,;<>\s]+\.[^@,;<>\s]+$")]
OPEN = ("review", "sending", "failed", "sent")


def _audit(db, user: dict, event: str, **facts: Any) -> None:
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=user["company_id"], event_type=event, actor_id=user.get("sub"), capability="supplier_orders",
                          path_used="api", metadata=facts)
    except Exception:
        log.warning("Supplier order audit event unavailable")


def _read(call, detail: str = "Supplier orders could not be read. Try again in a minute"):
    try:
        return call()
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Supplier order storage failed (%s)", type(exc).__name__)
        raise HTTPException(503, detail) from exc


def _order(db, user: dict, order_id: str) -> dict:
    try:
        uuid.UUID(order_id)
    except ValueError:
        raise HTTPException(404, "Order not found") from None
    found = _read(lambda: rows(db.table("supplier_orders").select("*").eq("company_id", user["company_id"]).eq("id", order_id).execute()))
    if not found:
        raise HTTPException(404, "Order not found")
    return found[0]


def _public(order: Mapping[str, Any]) -> dict:
    keep = ("id", "typed_text", "result", "status", "supplier", "sent_to", "qb_po_number", "qb_note", "sent_on", "expected_by", "received_on",
            "reminded_at", "reminders", "created_at")
    approved = order.get("approved") or {}
    content = approved or order.get("result")
    return {**{k: order.get(k) for k in keep}, "number": order.get("qb_po_number") or build.number_of(order["id"]), "total": approved.get("total"),
            "version": build.version(content) if content else ""}


class Books:
    def __init__(self, items: list[dict], suppliers: list[dict], sources: dict, emails: dict, ship_to: str = ""):
        self.catalog, self.suppliers, self.sources, self.emails, self.ship_to = Catalog(items), suppliers, sources, emails, ship_to


async def _books(db, user: dict, adapter) -> Books:
    try:
        suppliers = await adapter.get_suppliers()
        earlier = rows(
            db.table("supplier_orders").select("vendor_id,sent_to,sent_on,approved").eq("company_id", user["company_id"]).in_("status", ("sent", "received"))
            .order("sent_on", desc=True).limit(500).execute())
        used = {str(o["vendor_id"]): o["sent_to"] for o in reversed(earlier)}
        ship_to = next((a for o in earlier if (a := (o.get("approved") or {}).get("ship_to"))), "")
        emails = {**{s["id"]: s["email"] for s in suppliers if s.get("email")}, **used}
        return Books(await adapter.get_order_catalog(), suppliers, await adapter.get_item_suppliers(), emails, ship_to)
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        log.warning("QuickBooks unavailable for supplier orders (%s)", type(exc).__name__)
        raise HTTPException(503, "QuickBooks could not be read; nothing was changed. Try again in a minute") from exc


def _check(db, user: dict, asked: Mapping[str, Any], choices: Mapping[str, Any], books: Books) -> dict:
    return build.build(asked, catalog=books.catalog, suppliers=books.suppliers, sources=books.sources, emails=books.emails, choices=choices,
                       on=company_today(db, user["company_id"]), ship_to=books.ship_to)


def _refresh(db, user: dict, order: Mapping[str, Any], books: Books, *, asked: Mapping[str, Any] | None = None,
             choices: Mapping[str, Any] | None = None) -> dict:
    """Check the order again and save it, only if nobody changed it meanwhile."""
    asked, choices = asked or order["asked"], order.get("choices") or {} if choices is None else choices
    result = _check(db, user, asked, choices, books)
    saved = _read(lambda: rows(db.table("supplier_orders").update({"asked": asked, "choices": choices, "result": result, "updated_at": now_iso()})
                               .eq("company_id", user["company_id"]).eq("id", order["id"]).eq("status", "review").eq("updated_at", order["updated_at"]).execute()),
                  "The order could not be saved")
    if len(saved) != 1:
        raise HTTPException(409, "The order changed meanwhile. Refresh the page")
    return saved[0]


@router.get("")
def list_orders(user: dict = Depends(leader), db=Depends(get_db)):
    def load():
        company_id, settings = user["company_id"], send.read_settings(db, user["company_id"])
        ok, why = send.allowed(db, company_id, settings)
        table = lambda: db.table("supplier_orders").select("*").eq("company_id", company_id)  # noqa: E731
        return {"orders": [_public(o) for o in rows(table().in_("status", OPEN).order("created_at", desc=True).limit(200).execute())],
                "done": [_public(o) for o in rows(table().eq("status", "received").order("received_on", desc=True).limit(20).execute())],
                "settings": settings, "sending": {"on": ok, "why": why}, "today": company_today(db, company_id).isoformat()}
    return _read(load)


@router.get("/suppliers")
async def suppliers(user: dict = Depends(leader), adapter=Depends(get_adapter)):
    try:
        found = await adapter.get_suppliers()
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        raise HTTPException(503, "The suppliers could not be read from QuickBooks") from exc
    return {"suppliers": sorted(({"id": s["id"], "name": s["name"]} for s in found), key=lambda s: s["name"].casefold())}


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    send_on: bool
    proforma_days: int = Field(ge=1, le=60)


@router.put("/settings")
def save_settings(body: SettingsIn, user: dict = Depends(leader), db=Depends(get_db)):
    _read(lambda: rows(db.table("supplier_order_settings").upsert({**body.model_dump(), "company_id": user["company_id"], "updated_by": user["sub"],
                                                                   "updated_at": now_iso()}, on_conflict="company_id").execute()), "Settings could not be saved")
    _audit(db, user, "supplier_order_settings", **body.model_dump())
    return body.model_dump()


class TypedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=3, max_length=6000)
    source_ref: str = Field(min_length=8, max_length=100)


@router.post("")
async def write_order(body: TypedIn, user: dict = Depends(leader), adapter=Depends(get_adapter), db=Depends(get_db)):
    asked = build.read(body.text)
    books = await _books(db, user, adapter)
    # Kept on this order, so a later order to another address does not change it.
    choices = {"ship_to": books.ship_to} if books.ship_to else {}
    result = _check(db, user, asked, choices, books)
    created = _read(lambda: rows(db.table("supplier_orders").upsert({
        "company_id": user["company_id"], "source_ref": body.source_ref, "typed_text": body.text.replace("\x00", ""), "asked": asked, "result": result,
        "choices": choices, "status": "review", "created_by": user["sub"], "updated_at": now_iso()}, on_conflict="company_id,source_ref", ignore_duplicates=True).execute()),
        "The order could not be saved")
    if not created:
        raise HTTPException(409, "This order was already added")
    _audit(db, user, "supplier_order_written", order_id=created[0]["id"])
    return _public(created[0])


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: Optional[str] = Field(None, max_length=40)
    qty: Optional[str] = Field(None, max_length=20)
    cost: Optional[str] = Field(None, max_length=20)
    ok: Optional[bool] = None
    remove: Optional[bool] = None


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier_id: Optional[str] = Field(None, max_length=40)
    supplier_ok: Optional[bool] = None
    lines: dict[str, LineIn] = Field(default_factory=dict, max_length=build.MAX_LINES)
    add: Optional[str] = Field(None, min_length=2, max_length=2000)
    wanted_by: Optional[str] = Field(None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    note: Optional[str] = Field(None, max_length=500)
    ship_to: Optional[str] = Field(None, max_length=300)


def _number(value: str, places: int, problem: str) -> str:
    number = dec(value.replace("$", "").replace(",", "").strip())
    if number is None or not 0 < number <= 1_000_000 or number != round(number, places):
        raise HTTPException(422, problem)
    return format(number, "f")


@router.post("/{order_id}/review")
async def review(order_id: str, body: ReviewIn, user: dict = Depends(leader), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Save a person's answers and check the order again."""
    order = _order(db, user, order_id)
    if order["status"] != "review":
        raise HTTPException(409, "This order can no longer be changed. Refresh the page")
    asked, choices = dict(order["asked"]), dict(order.get("choices") or {})
    if body.add:
        more = build.read(body.add)["lines"]
        if not more:
            raise HTTPException(422, "Write it like: 60 santo faro blanco 750")
        asked["lines"] = [*(asked.get("lines") or []), *more]
        if len(asked["lines"]) > build.MAX_LINES:
            raise HTTPException(422, "This order has too many products")
    if body.supplier_id is not None:
        choices["supplier_id"] = body.supplier_id
    for field in ("supplier_ok", "wanted_by", "note", "ship_to"):
        if getattr(body, field) is not None:
            choices[field] = getattr(body, field)
    if body.wanted_by:
        try:
            date.fromisoformat(body.wanted_by)
        except ValueError:
            raise HTTPException(422, "Enter a real date") from None
    lines = {k: dict(v) for k, v in (choices.get("lines") or {}).items()}
    for n, line in body.lines.items():
        if not n.isdigit() or int(n) >= len(asked.get("lines") or []):
            raise HTTPException(422, "That line is not on this order")
        given, kept = line.model_dump(exclude_none=True), lines.setdefault(str(int(n)), {})
        if "qty" in given:
            given["qty"] = _number(given["qty"], 2, "Enter the number of cases, like 120")
        if "cost" in given:
            given["cost"] = _number(given["cost"], 4, "Enter a cost like 62.50")
        if "item_id" in given:
            # Another product: an earlier yes or cost was about the old one.
            kept.pop("ok", None)
            kept.pop("cost", None)
        if "cost" in given:
            given["cost_in"] = ((order.get("result") or {}).get("supplier") or {}).get("currency") or build.HOME
        kept.update(given)
    choices["lines"] = lines
    saved = _refresh(db, user, order, await _books(db, user, adapter), asked=asked, choices=choices)
    _audit(db, user, "supplier_order_reviewed", order_id=order_id, changes=body.model_dump(exclude_none=True, mode="json"))
    return _public(saved)


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=64, max_length=64)      # what is on the person's screen
    send_to: Email


@router.post("/{order_id}/approve")
async def approve(order_id: str, body: ApproveIn, user: dict = Depends(leader), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Enter the purchase order in QuickBooks and email it, or continue one that stopped."""
    company_id, order = user["company_id"], _order(db, user, order_id)
    if order["status"] == "review":
        ok, why = _read(lambda: send.allowed(db, company_id, send.read_settings(db, company_id), adapter))
        if not ok:
            raise HTTPException(409, why)
        # Products, costs and suppliers may have changed since the page was opened.
        order = _refresh(db, user, order, await _books(db, user, adapter))
        if not order["result"]["ready"]:
            raise HTTPException(409, "Something on this order still needs an answer. Refresh and look at it again")
    elif order["status"] not in ("failed", "sending"):
        raise HTTPException(409, "This order was already sent or cancelled. Refresh the page")
    if _public(order)["version"] != body.version:
        raise HTTPException(409, "Something on this order changed. Look at it again before you approve")
    _audit(db, user, "supplier_order_approved", order_id=order_id, to=body.send_to, version=body.version)
    try:
        done = await send.approve_and_send(db, company_id, adapter, order, actor=user["sub"], to=body.send_to, on=company_today(db, company_id))
    except send.SendError as exc:
        _audit(db, user, "supplier_order_stopped", order_id=order_id, reason=str(exc))
        raise HTTPException(409, str(exc)) from None
    except Exception as exc:
        log.warning("Supplier order not started (%s)", type(exc).__name__)
        raise HTTPException(503, "The order could not be sent. Refresh the page and look at it again") from exc
    _audit(db, user, "supplier_order_sent", order_id=order_id, purchase_order=done["qb_po_number"], to=body.send_to)
    return {"sent": True, "number": done["qb_po_number"], "to": body.send_to}


@router.post("/{order_id}/follow-up")
async def follow_up(order_id: str, user: dict = Depends(leader), db=Depends(get_db)):
    """Write a follow-up email. It waits in Pending Approvals."""
    order = _order(db, user, order_id)
    if order["status"] != "sent":
        raise HTTPException(409, "This order is not waiting for a proforma")
    try:
        company = rows(db.table("companies").select("id,name").eq("id", user["company_id"]).execute())[0]["name"] or ""
        await send.draft_follow_up(db, user["company_id"], user["sub"], order, company)
    except Exception as exc:
        log.warning("Supplier order follow-up not saved (%s)", type(exc).__name__)
        raise HTTPException(503, "The follow-up could not be saved. If automation is paused, turn it on first") from exc
    _audit(db, user, "supplier_order_follow_up_written", order_id=order_id)
    return {"saved": True}


@router.post("/{order_id}/received")
def received(order_id: str, user: dict = Depends(leader), db=Depends(get_db)):
    """The supplier sent its proforma, so nobody follows up any more."""
    return _finish(db, user, order_id, ("sent",), {"status": "received", "received_on": company_today(db, user["company_id"]).isoformat()}, "supplier_order_proforma_received")


@router.post("/{order_id}/cancel")
def cancel(order_id: str, user: dict = Depends(leader), db=Depends(get_db)):
    """Stop here. A purchase order already in QuickBooks stays there; the page says so."""
    return _finish(db, user, order_id, ("review", "failed", "sent"), {"status": "cancelled"}, "supplier_order_cancelled")


def _finish(db, user: dict, order_id: str, before: tuple[str, ...], values: dict, event: str) -> dict:
    order = _order(db, user, order_id)
    saved = _read(lambda: rows(db.table("supplier_orders").update({**values, "updated_at": now_iso()}).eq("company_id", user["company_id"]).eq("id", order_id)
                               .in_("status", before).execute()), "It could not be saved")
    if len(saved) != 1:
        raise HTTPException(409, "This order changed meanwhile. Refresh the page")
    _audit(db, user, event, order_id=order_id)
    return {"status": values["status"], "in_quickbooks": order["status"] in ("failed", "sent"), "number": _public(order)["number"]}
