"""Order entry: review every gathered order against the real catalog.

Order entry staff (enter_orders: owner, manager, back office) review. Sales
reps pick one of their customers and the products, starting from what that
customer bought before; the request then waits here. Only messages from outside
(email, a phone note) are read from free text. One press by order entry puts an approved order
into QuickBooks as an estimate (app/order_entry/enter.py), when that is on.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.accounts import _assignments, _rep_names
from app.api.deps import get_adapter, get_current_user, get_db
from app.connectors.errors import QuickBooksNotConnected
from app.intelligence.sales_ops.common import clean, dec
from app.intelligence.sales_ops.order_match import Catalog, address_text, check_back_message, parse_short_order
from app.order_entry import collect as collecting, enter as entering, store, field_dispatch
from app.order_entry.history import DAYS, past_products
from app.order_entry.sheet import order_sheet
from app.utils.audit import write_audit_event
from app.utils.company_date import company_today

from ._shared import db_rows, is_rep_scoped, perms, rep_owns_account

log = logging.getLogger(__name__)
router = APIRouter()


def _can_enter(user: dict) -> bool:
    return "enter_orders" in perms(user)


def _require_enter(user: dict = Depends(get_current_user)) -> dict:
    if not _can_enter(user):
        raise HTTPException(403, "Only order entry, a manager or the owner can do this")
    return user


def _require_enter_or_rep(user: dict = Depends(get_current_user)) -> dict:
    if not (_can_enter(user) or is_rep_scoped(user)):
        raise HTTPException(403, "Your role cannot use order entry")
    return user


def _audit(db, user: dict, event: str, **facts: Any) -> None:
    write_audit_event(db, company_id=user["company_id"], event_type=event, actor_id=user.get("sub"), metadata=facts)


async def _books(db, user: dict, adapter) -> collecting.Books:
    try:
        return await collecting.Books.load(db, user["company_id"], adapter)
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        log.warning("QuickBooks unavailable for order entry (%s)", type(exc).__name__)
        raise HTTPException(503, "QuickBooks could not be read; nothing was changed. Try again in a minute") from exc


def _order(db, user: dict, order_id: str) -> dict:
    try:
        uuid.UUID(order_id)
    except ValueError:
        raise HTTPException(404, "Order not found") from None
    found = db_rows(lambda: db.table("order_queue").select("*").eq("company_id", user["company_id"]).eq("id", order_id).execute(), "The order")
    if not found:
        raise HTTPException(404, "Order not found")
    return found[0]


@router.get("/products")
async def order_products(response: Response, user: dict = Depends(_require_enter_or_rep), adapter=Depends(get_adapter)):
    """Everything that can go on an order, by QuickBooks id, with or without an item number. No prices."""
    response.headers["Cache-Control"] = "private, no-store"
    found = await _catalog(adapter)
    return {"items": [{"id": i["id"], "name": i["name"], "sku": i["sku"]} for i in sorted(found.values(), key=lambda i: i["name"].casefold())]}


@router.get("/customers/{customer_id}")
async def order_customer(customer_id: str, response: Response, user: dict = Depends(_require_enter_or_rep),
                         adapter=Depends(get_adapter), db=Depends(get_db)):
    """One customer's details and what they bought in the last year, to start an order from. No prices."""
    response.headers["Cache-Control"] = "private, no-store"
    if not _can_enter(user) and not rep_owns_account(db, user, customer_id):
        raise HTTPException(403, "This is not one of your accounts")
    try:
        customers = await adapter.get_customer_addresses()
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        raise HTTPException(503, "QuickBooks could not be read. Try again in a minute") from exc
    found = next((c for c in customers if str(c["id"]) == customer_id), None)
    if not found:
        raise HTTPException(404, "That customer is no longer active in QuickBooks")
    catalog = await _catalog(adapter)
    today = company_today(db, user["company_id"])
    try:
        past = past_products(await adapter.get_customer_invoices(customer_id, today - timedelta(days=DAYS), today), customer_id, catalog)
    except Exception as exc:
        # The order can still be made by searching; say so instead of showing an empty history.
        log.warning("Customer history not read (%s)", type(exc).__name__)
        past = {"products": None, "last_order": None}
    if not _can_enter(user) and not rep_owns_account(db, user, customer_id):
        raise HTTPException(403, "This is not one of your accounts")     # reassigned while QuickBooks was read
    return {"customer": {"id": customer_id, "name": found["name"], "address": address_text(found), "phone": found.get("phone") or "",
                         "email": found.get("email") or ""}, **past}


async def _catalog(adapter) -> dict[str, dict]:
    try:
        return Catalog(await adapter.get_order_catalog()).by_id
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        raise HTTPException(503, "Products could not be read from QuickBooks. Try again in a minute") from exc


@router.get("")
async def order_entry(user: dict = Depends(_require_enter_or_rep), db=Depends(get_db)):
    """The waiting orders and settings. A sales rep sees only their own requests."""
    company_id = user["company_id"]
    enter = _can_enter(user)
    settings = store.DEFAULTS | {}
    try:
        settings = store.read_settings(db, company_id)
        waiting = store.open_orders(db, company_id, rep_id=None if enter else str(user.get("sub")))
    except Exception as exc:
        raise HTTPException(503, "Order entry could not be read") from exc
    if not enter:
        for order in waiting:
            order["match_result"] = _without_prices(order.get("match_result"))
            order["check_result"] = None     # the desk's price and stock check
            order["lines"] = [{k: v for k, v in line.items() if k not in PRICES} for line in order.get("lines") or []]
    companies = db_rows(lambda: db.table("companies").select("id,timezone").eq("id", company_id).execute(), "Company settings")
    out: dict[str, Any] = {
        "orders": waiting, "can_enter": enter, "can_edit_settings": "approve_actions" in perms(user),
        "next_collection": store.next_time(settings, companies[0] if companies else {}, datetime.now(timezone.utc)),
        "last_collected_at": settings["last_collected_at"],
    }
    if enter:
        switches = {}
        for rep in (False, True):
            on, why = entering.writes_allowed(db, company_id, settings, rep=rep)
            switches["rep" if rep else "desk"] = {"on": on, "why": why}
        try:
            entered = store.recently_entered(db, company_id)
        except Exception as exc:
            raise HTTPException(503, "Order entry could not be read") from exc
        try:
            owners = _assignments(db, company_id)
            names = _rep_names(db, company_id) if owners else {}
        except HTTPException:
            owners, names = {}, {}     # the orders still show, without the rep's name
        for order in waiting:
            order["customer_rep"] = names.get(owners.get(str(order.get("account_ref") or ""), ""), "")
        out.update(quickbooks=switches, entered=entered,
                   settings={k: settings[k] for k in ("collect_on", "collect_times", "send_desk_orders", "send_rep_orders", "field_order_route", "field_order_email")}, last_result=settings["last_result"],
                   last_error=settings["last_error"])
    return out


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    collect_on: bool
    collect_times: list[str] = Field(min_length=1, max_length=6)
    send_desk_orders: bool = False
    send_rep_orders: bool = False
    field_order_route: Optional[Literal["queue", "email", "quickbooks"]] = None
    field_order_email: Optional[str] = Field(default=None, max_length=320)


@router.put("/settings")
async def save_settings(body: SettingsIn, user: dict = Depends(_require_enter), db=Depends(get_db)):
    if "approve_actions" not in perms(user):
        raise HTTPException(403, "Only a manager or the owner can change these settings")
    try:
        times = store.clean_times(body.collect_times)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    shown = {**body.model_dump(exclude_none=True), "collect_times": times}
    if body.field_order_route is not None or body.field_order_email is not None:
        try:
            selected = field_dispatch.route({**store.read_settings(db, user["company_id"]), **shown})
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        shown["field_order_route"] = selected["mode"]
        shown["field_order_email"] = selected["recipient"]
    values = {**shown, "updated_by": user.get("sub")}
    try:
        store.save_settings(db, user["company_id"], values)
    except Exception as exc:
        raise HTTPException(503, "Settings could not be saved") from exc
    _audit(db, user, "order_entry_settings", **shown)
    return shown


@router.post("/collect")
async def collect_now(user: dict = Depends(_require_enter)):
    """Start gathering now. It runs in the background; the page shows when it is done."""
    from tasks.order_collection import run
    try:
        run.apply_async(args=[user["company_id"]], expires=600)
    except Exception as exc:
        raise HTTPException(503, "Orders could not be gathered right now. Try again in a minute") from exc
    return {"started": True, "at": store.now_iso()}


class LineChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: Optional[str] = Field(default=None, max_length=40)
    qty: Optional[str] = Field(default=None, max_length=20)
    price: Optional[str] = Field(default=None, max_length=20)
    ok: Optional[bool] = None
    remove: Optional[bool] = None


class PickedLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=40)
    qty: Decimal = Field(gt=0, le=1_000_000, max_digits=12, decimal_places=4)


class Choices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: Optional[str] = Field(default=None, max_length=40)
    customer_ok: Optional[bool] = None
    not_repeat: Optional[bool] = None
    complete_ok: Optional[bool] = None
    lines: dict[str, LineChoice] = Field(default_factory=dict, max_length=200)
    add: Optional[str] = Field(default=None, max_length=300)
    add_item: Optional[PickedLine] = None     # a product chosen from the list


def merge_choices(old: dict, new: Choices, count: int) -> dict:
    merged = {**old, "lines": {k: dict(v) for k, v in (old.get("lines") or {}).items()}}
    if new.customer_id and new.customer_id != merged.get("customer_id"):
        # Prices agreed and "not a repeat" were said about another customer.
        merged.pop("not_repeat", None)
        for line in merged["lines"].values():
            line.pop("price", None)
    for key in ("customer_id", "customer_ok", "not_repeat", "complete_ok"):
        value = getattr(new, key)
        if value is not None:
            merged[key] = value
    for key, choice in new.lines.items():
        if not key.isdigit() or int(key) >= count:
            raise HTTPException(422, "That line is not on this order")
        given = choice.model_dump(exclude_none=True)
        for field, least in (("qty", "0.0001"), ("price", "0")):
            if given.get(field) not in (None, ""):
                number = dec(given[field])
                if number is None or number < dec(least) or number > 1_000_000:
                    raise HTTPException(422, "Enter a number" if field == "price" else "Enter a quantity above zero")
                given[field] = str(number)
        line = merged["lines"].setdefault(str(int(key)), {})
        if given.get("item_id") and given["item_id"] != line.get("item_id"):
            # A price agreed for one product must not follow to another.
            line.pop("price", None)
        line.update(given)
    return merged


def _picked(items: list[PickedLine], books: collecting.Books) -> tuple[list[dict], dict[str, dict]]:
    """Order lines and decisions for products chosen from the list, by their QuickBooks id."""
    lines, chosen = [], {}
    for n, line in enumerate(items):
        item = books.catalog.by_id.get(line.item_id)
        if not item:
            raise HTTPException(422, "One of these products is no longer in QuickBooks. Remove it and try again")
        lines.append({"qty": format(line.qty.normalize(), "f"), "text": item["name"], "sku": item["sku"], "unit": "", "unit_price": None})
        chosen[str(n)] = {"item_id": item["id"]}
    return lines, chosen


@router.post("/{order_id}/review")
async def review(order_id: str, body: Choices, user: dict = Depends(_require_enter), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Save a person's decisions and match the order again."""
    order = _order(db, user, order_id)
    if order.get("entry_state") not in (None, "none", "failed") or order.get("status") not in ("needs_review", "new", "checked", "on_hold"):
        raise HTTPException(409, "This order is already entered, approved or cancelled; reload")
    asked = dict(order.get("asked") or collecting.asked_from_lines(order))
    if body.add:
        added = parse_short_order(body.add)["lines"]
        if not added:
            raise HTTPException(422, "Write a quantity and a product, like: 5 la fuerza 750")
        asked["lines"] = [*(asked.get("lines") or []), *added]
    books = await _books(db, user, adapter)
    if body.add_item:
        lines, picked = _picked([body.add_item], books)
        at = len(asked.get("lines") or [])
        asked["lines"] = [*(asked.get("lines") or []), *lines]
        body.lines[str(at)] = LineChoice(**picked["0"])
    choices = merge_choices(order.get("match_choices") or {}, body, len(asked.get("lines") or []))
    try:
        saved = collecting.rematch(db, user["company_id"], order, books, extra={"match_choices": choices, "asked": asked},
                                   recent=collecting.recent_orders(db, user["company_id"], datetime.now(timezone.utc)))
    except Exception as exc:
        log.warning("Order review not saved (%s)", type(exc).__name__)
        raise HTTPException(409, "The order could not be saved; reload and try again") from exc
    _audit(db, user, "order_entry_review", order_id=order_id, changes=body.model_dump(exclude_none=True, mode="json"))
    return saved


class EnterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total: str = Field(max_length=20)     # the total on the person's screen


@router.post("/{order_id}/enter")
async def enter_in_quickbooks(order_id: str, body: EnterIn, user: dict = Depends(_require_enter), adapter=Depends(get_adapter), db=Depends(get_db)):
    """One press: make the QuickBooks estimate for an order with nothing left open."""
    company_id = user["company_id"]
    order = _order(db, user, order_id)
    dispatch = (order.get("asked") or {}).get("field_dispatch")
    if dispatch and dispatch.get("mode") != "quickbooks":
        raise HTTPException(409, "This field order was not routed to QuickBooks")
    if order.get("entry_state") == "entered":
        return {**order, "already": True}
    if order.get("entry_state") == "by_hand" or order.get("status") not in ("needs_review", "new", "checked", "on_hold"):
        raise HTTPException(409, "This order is already entered, approved or cancelled; reload")
    try:
        settings = store.read_settings(db, company_id)
    except Exception as exc:
        raise HTTPException(503, "Settings could not be read; nothing was entered") from exc
    allowed, why = entering.writes_allowed(db, company_id, settings, rep=store.is_rep_order(order), adapter=adapter)
    if not allowed:
        raise HTTPException(409, why)
    if order.get("entry_state") != "sending":
        # Products and prices may have changed in QuickBooks since the page was opened.
        books = await _books(db, user, adapter)
        try:
            order = collecting.rematch(db, company_id, order, books, recent=collecting.recent_orders(db, company_id, datetime.now(timezone.utc)))
        except Exception as exc:
            raise HTTPException(409, "The order changed; reload and look at it again") from exc
    match = order.get("match_result") or {}
    if not match.get("ready"):
        raise HTTPException(409, "Something on this order still needs an answer; reload and look at it again")
    if match.get("total") != body.total:
        raise HTTPException(409, f"The total is now ${match.get('total')}, not ${body.total}. Look at the order again")
    people = db_rows(lambda: db.table("users").select("id,full_name").eq("company_id", company_id).eq("id", user.get("sub")).execute(), "Your name")
    person = clean(people[0].get("full_name"), 80) if people else ""
    _audit(db, user, "order_entry_requested", order_id=order_id, customer=match["customer"]["name"], total=match["total"])
    try:
        done = await entering.enter(db, company_id, adapter, order, user_id=user.get("sub"), person=person, on=company_today(db, company_id))
    except entering.EntryError as exc:
        _audit(db, user, "order_entry_failed", order_id=order_id, reason=str(exc))
        raise HTTPException(502, str(exc)) from exc
    _audit(db, user, "order_entered_in_quickbooks", order_id=order_id, estimate=done["qb_estimate_number"], customer=match["customer"]["name"],
           total=done["total_entered"])
    return done


@router.post("/{order_id}/by-hand")
async def entered_by_hand(order_id: str, user: dict = Depends(_require_enter), db=Depends(get_db)):
    """A person typed this order into QuickBooks from the sheet; take it off the list."""
    order = _order(db, user, order_id)
    if field_dispatch.order_route(order)["mode"] == "email":
        raise HTTPException(409, "This order is routed by email, not manual QuickBooks entry")
    if not (order.get("match_result") or {}).get("ready"):
        raise HTTPException(409, "Finish the open questions on this order first")
    changes = {"entry_state": "by_hand", "entered_by": user.get("sub"), "entered_at": store.now_iso(), "updated_at": store.now_iso()}
    if order.get("status") == "needs_review":
        changes["status"] = "new"
    try:
        written = store.rows(db.table("order_queue").update(changes).eq("company_id", user["company_id"]).eq("id", order_id)
                             .in_("entry_state", ("none", "failed")).eq("status", order["status"]).execute())
    except Exception as exc:
        raise HTTPException(503, "The order could not be updated") from exc
    if len(written) != 1:
        raise HTTPException(409, "This order changed while you were working; reload")
    _audit(db, user, "order_entry_by_hand", order_id=order_id, customer=order.get("account_name"))
    return written[0]


@router.get("/sheet.xlsx")
async def sheet(user: dict = Depends(_require_enter), db=Depends(get_db)):
    """Every waiting order with catalog names and item numbers."""
    try:
        waiting = [o for o in store.open_orders(db, user["company_id"]) if o.get("match_result")]
    except Exception as exc:
        raise HTTPException(503, "Orders could not be read") from exc
    waiting.sort(key=lambda o: str(o.get("created_at") or ""))
    return Response(order_sheet(waiting), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="orders.xlsx"', "Cache-Control": "no-store"})


class RequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(default="", max_length=4000)
    # Chosen from the lists: the customer, then each product by its QuickBooks id.
    customer_id: Optional[str] = Field(default=None, min_length=1, max_length=40)
    items: list[PickedLine] = Field(default_factory=list, max_length=200)
    note: str = Field(default="", max_length=500)
    source_ref: str = Field(min_length=8, max_length=100)
    source: Literal["rep", "phone"] = "rep"
    requested_date: Optional[date] = None
    choices: Choices = Field(default_factory=Choices)
    send: bool = False


@router.post("/request")
async def request_order(body: RequestIn, user: dict = Depends(_require_enter_or_rep), adapter=Depends(get_adapter), db=Depends(get_db)):
    """Take an order chosen from the lists, or read one pasted as text; ``send`` puts it in order entry."""
    rep = not _can_enter(user)
    if body.items:
        if not body.customer_id or body.text or body.choices.model_dump(exclude_unset=True):
            raise HTTPException(422, "Choose the customer and the products")
        if len({line.item_id for line in body.items}) != len(body.items):
            raise HTTPException(422, "The same product is on this order twice")
        if rep and not rep_owns_account(db, user, body.customer_id):
            raise HTTPException(403, "You can only send orders for your own accounts")
        books = await _books(db, user, adapter)
        customer = next((c for c in books.customers if str(c["id"]) == body.customer_id), None)
        if not customer:
            raise HTTPException(422, "That customer is no longer active in QuickBooks")
        lines, picked = _picked(body.items, books)
        asked = {"customer": customer["name"], "place": "", "email": "", "customer_id": body.customer_id, "lines": lines, "picked": True}
        return _send_request(db, user, body, rep, asked, {"customer_id": body.customer_id, "lines": picked}, books)
    asked = {**parse_short_order(body.text), "email": ""}
    if not asked["lines"]:
        raise HTTPException(422, "Write the customer, then a quantity and product, like: ABC Liquors in Ozone Park 2 la fuerza 1.5")
    if body.choices.add or body.choices.add_item:
        raise HTTPException(422, "Add the product to your message instead")
    choices = merge_choices({}, body.choices, len(asked["lines"]))
    if rep:
        # A rep says what is wanted. Prices are for order entry.
        for line in choices["lines"].values():
            line.pop("price", None)
        choices.pop("not_repeat", None)
    books = await _books(db, user, adapter)
    if rep:
        mine = {str(r["qb_customer_id"]) for r in db_rows(
            lambda: db.table("accounts").select("qb_customer_id").eq("company_id", user["company_id"])
            .eq("assigned_rep_id", user.get("sub")).execute(), "Your accounts") if r.get("qb_customer_id")}
        books.customers = [c for c in books.customers if str(c["id"]) in mine]
        if choices.get("customer_id") and choices["customer_id"] not in mine:
            raise HTTPException(403, "You can only send orders for your own accounts")
    return _send_request(db, user, body, rep, asked, choices, books)


PRICES = ("price", "their_price", "our_price", "price_status", "amount", "unit_price")


def _without_prices(match: dict | None) -> dict | None:
    """A match as a sales rep may have it: products and quantities, no money."""
    if not match:
        return match
    lines = [{**{k: v for k, v in line.items() if k not in PRICES},
              **({"candidates": [{k: v for k, v in c.items() if k not in PRICES} for c in line["candidates"]]} if line.get("candidates") else {}),
              "issues": [i for i in line.get("issues") or [] if "price" not in i.lower()]} for line in match.get("lines") or []]
    return {**{k: v for k, v in match.items() if k != "total"}, "lines": lines,
            "problems": [p for p in match.get("problems") or [] if "price" not in p.lower()]}


def _same_request(saved: dict, record: dict) -> bool:
    return (all((saved.get(k) or "") == (record.get(k) or "") for k in ("asked", "notes", "raw_excerpt"))
            and str(saved.get("requested_date") or "")[:10] == str(record.get("requested_date") or ""))


def _send_request(db, user: dict, body: RequestIn, rep: bool, asked: dict, choices: dict, books: collecting.Books) -> dict:
    match = books.match(asked, choices)
    if rep and match["customer"]["status"] == "unclear" and not match["customer"]["candidates"]:
        match["customer"]["note"] = "This is not one of your accounts"
    shown = _without_prices(match) if rep else match
    if not body.send:
        return {"sent": False, "match": shown, "message": check_back_message(match)}
    # QuickBooks was read meanwhile; the customer may have gone to another rep.
    if rep and not rep_owns_account(db, user, match["customer"]["customer_id"]):
        raise HTTPException(403, "You can only send orders for your own accounts")
    record = {
        "company_id": user["company_id"], "source": "rep" if rep else body.source, "source_ref": clean(body.source_ref, 100),
        "status": "needs_review", "asked": asked, "match_choices": choices, "requested_date": body.requested_date.isoformat() if body.requested_date else None,
        "raw_excerpt": body.text[:2000].replace("\x00", ""), "notes": clean(body.note, 500), "intake_warnings": [], **collecting.match_fields(match),
        "created_by": user.get("sub"), "assigned_rep_id": user.get("sub") if rep else None,
        # The rep saw the customer, address and products on screen and pressed Send.
        "check_back": "confirmed" if rep else "none", "check_back_at": store.now_iso() if rep else None}
    try:
        written = store.rows(db.table("order_queue").upsert(record, on_conflict="company_id,source,source_ref", ignore_duplicates=True).execute())
    except Exception as exc:
        raise HTTPException(503, "The order could not be sent; try again") from exc
    if not written:
        saved = db_rows(lambda: db.table("order_queue").select("asked,notes,raw_excerpt,requested_date").eq("company_id", user["company_id"])
                        .eq("source", record["source"]).eq("source_ref", record["source_ref"]).execute(), "The order")
        if saved and not _same_request(saved[0], record):
            raise HTTPException(409, "An earlier version of this order was already received. Check the waiting orders before sending this one as a new order")
        return {"sent": True, "duplicate": True, "match": shown}
    _audit(db, user, "order_request_sent", source=record["source"], customer=record["account_name"], lines=len(asked["lines"]))
    return {"sent": True, "duplicate": False, "match": shown}


@router.post("/{order_id}/prepare-email")
async def prepare_field_email(order_id: str, user: dict = Depends(_require_enter), db=Depends(get_db)):
    """Recover a pending email draft after an interrupted field request. Never sends inline."""
    order = _order(db, user, order_id)
    if order.get("status") == "cancelled" or order.get("entry_state") in ("entered", "by_hand", "sending"):
        raise HTTPException(409, "This order cannot be routed by email")
    try:
        ref = field_dispatch.prepare_email(db, user["company_id"], user["sub"], order)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception as exc:
        raise HTTPException(503, "Email draft could not be prepared; nothing was sent") from exc
    return {"draft_id": ref, "queued_for_review": True}
