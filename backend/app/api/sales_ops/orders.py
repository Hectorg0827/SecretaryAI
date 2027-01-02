"""Smart order queue and the order check before ship.

Order desk staff (view_orders: owner, manager, back_office) see every order.
A sales rep can add orders for their own accounts and see only orders assigned
to them; a rep's order always waits in ``needs_review`` until order entry accepts
it. Emailed orders are gathered by app/order_entry (see order_entry.py).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal, Optional, get_args

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_adapter, get_current_user, get_db
from app.intelligence.sales_ops import order_check, order_queue as oq
from app.intelligence.sales_ops.common import dec

from app.utils.company_date import company_today

from ._shared import db_rows, first_row, is_rep_scoped, perms, rep_owns_account, rows

log = logging.getLogger(__name__)
router = APIRouter()
ORDER_FIELDS = "*"
# Market / channel values; must match oq.CHANNELS and the database CHECK.
Channel = Literal["on_premise", "off_premise", "retail_chain", "ecommerce", "export", "other"]
if set(get_args(Channel)) != set(oq.CHANNELS):  # import-time drift guard
    raise RuntimeError("order channel values are out of step with order_queue.CHANNELS")
SUMMARY_PAGE = 1000
SUMMARY_MAX_PAGES = 50


def _desk(user: dict) -> bool:
    return "view_orders" in perms(user)


def _require_desk_or_rep(user: dict) -> None:
    if not (_desk(user) or is_rep_scoped(user)):
        raise HTTPException(403, "Your role cannot use the order queue")


def _require_desk(user: dict) -> None:
    if not _desk(user):
        raise HTTPException(403, "Only the order desk can do this")


def load_order(db, user: dict, order_id: str) -> dict:
    try:
        row = first_row(db.table("order_queue").select(ORDER_FIELDS).eq("company_id", user["company_id"])
                        .eq("id", order_id).execute())
    except Exception as exc:
        raise HTTPException(503, "Order could not be read") from exc
    if not row:
        raise HTTPException(404, "Order not found")
    if not _desk(user) and str(row.get("assigned_rep_id") or "") != str(user.get("sub")):
        raise HTTPException(404, "Order not found")
    return row


def _insert(db, user: dict, order: oq.QueueOrder, rep_id: Optional[str]) -> dict:
    record = {**order.as_row(), "company_id": user["company_id"], "created_by": user.get("sub"),
              "assigned_rep_id": rep_id}
    try:
        written = rows(db.table("order_queue").upsert(
            record, on_conflict="company_id,source,source_ref", ignore_duplicates=True).execute())
    except Exception as exc:
        raise HTTPException(503, "Order could not be saved") from exc
    return written[0] if written else {"duplicate": True, "source": order.source, "source_ref": order.source_ref}


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=120)
    qty: str = Field(min_length=1, max_length=20)
    unit_price: Optional[str] = Field(default=None, max_length=20)
    description: str = Field(default="", max_length=200)


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["phone", "rep", "manual"]
    source_ref: str = Field(min_length=1, max_length=150)
    account_ref: str = Field(default="", max_length=150)
    account_name: str = Field(default="", max_length=150)
    ship_state: str = Field(default="", max_length=2)
    requested_date: Optional[date] = None
    lines: list[LineIn] = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=1000)
    channel: Optional[Channel] = None


@router.post("")
async def add_order(body: OrderIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _require_desk_or_rep(user)
    rep_id = None
    if not _desk(user):
        if not rep_owns_account(db, user, body.account_ref):
            raise HTTPException(403, "You can only enter orders for your own accounts")
        rep_id = user.get("sub")
    try:
        order = oq.structured_order(body.source, body.source_ref, body.model_dump(mode="json"))
    except oq.OrderQueueError as exc:
        raise HTTPException(422, str(exc)) from None
    if rep_id:
        # A rep asks for an order; only order entry can accept it.
        order.status = "needs_review"
    return _insert(db, user, order, rep_id)


@router.post("/import/shopify")
async def import_shopify_orders(days: int = Query(7, ge=1, le=30), user: dict = Depends(get_current_user),
                                adapter=Depends(get_adapter), db=Depends(get_db)):
    _require_desk(user)
    try:
        orders = await adapter.get_shopify_orders_for_queue(days=days)
    except Exception as exc:
        raise HTTPException(503, "Shopify is not connected or unavailable; nothing imported") from exc
    created, errors = [], 0
    for raw in orders:
        try:
            created.append(_insert(db, user, oq.shopify_order(raw), None))
        except oq.OrderQueueError:
            errors += 1
    return {"imported": [c for c in created if not c.get("duplicate")],
            "duplicates": sum(1 for c in created if c.get("duplicate")), "rejected": errors}


@router.get("")
async def list_orders(status: Optional[str] = Query(None), limit: int = Query(100, ge=1, le=500),
                      user: dict = Depends(get_current_user), db=Depends(get_db)):
    _require_desk_or_rep(user)
    if status and status not in oq.STATUSES:
        raise HTTPException(422, "Unknown status")

    def call():
        q = db.table("order_queue").select(ORDER_FIELDS).eq("company_id", user["company_id"])
        if status:
            q = q.eq("status", status)
        if not _desk(user):
            q = q.eq("assigned_rep_id", user.get("sub"))
        return q.order("created_at", desc=True).limit(limit).execute()
    found = db_rows(call, "Order queue")
    counts: dict[str, int] = {}
    for o in found:
        counts[o.get("status", "")] = counts.get(o.get("status", ""), 0) + 1
    return {"orders": found, "counts": counts}


@router.get("/by-channel")
async def sales_by_channel(
    start: Optional[date] = Query(None), end: Optional[date] = Query(None),
    user: dict = Depends(get_current_user), db=Depends(get_db),
):
    """Order value per market/channel for the caller's company only.

    The order desk sees every order; a sales rep sees only orders assigned to
    them. Dates filter on when the order entered the queue (UTC days).
    """
    _require_desk_or_rep(user)
    if start and end and end < start:
        raise HTTPException(422, "Period end is before its start")

    def page(offset: int):
        q = (db.table("order_queue").select("id,channel,status,lines,created_at")
             .eq("company_id", user["company_id"]))
        if not _desk(user):
            q = q.eq("assigned_rep_id", user.get("sub"))
        if start:
            q = q.gte("created_at", start.isoformat())
        if end:
            q = q.lt("created_at", (end + timedelta(days=1)).isoformat())
        return q.order("created_at", desc=True).order("id").range(offset, offset + SUMMARY_PAGE - 1).execute()

    found: list[dict] = []
    complete = False
    for n in range(SUMMARY_MAX_PAGES):
        batch = db_rows(lambda o=n * SUMMARY_PAGE: page(o), "Order queue")
        found.extend(batch)
        if len(batch) < SUMMARY_PAGE:
            complete = True
            break
    if not complete:
        raise HTTPException(422, "Too many orders for one summary; choose a shorter period")
    result = oq.channel_summary(found)
    return {**result, "scope": "all_orders" if _desk(user) else "own_orders",
            "period": {"start": start.isoformat() if start else None, "end": end.isoformat() if end else None},
            "source_system": "order_queue", "as_of": datetime.now(timezone.utc).isoformat()}


@router.get("/{order_id}")
async def get_order(order_id: str, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _require_desk_or_rep(user)
    return load_order(db, user, order_id)


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_ref: str = Field(min_length=1, max_length=150)
    account_name: str = Field(default="", max_length=150)
    ship_state: str = Field(min_length=2, max_length=2)
    requested_date: Optional[date] = None
    lines: list[LineIn] = Field(min_length=1, max_length=200)
    channel: Optional[Channel] = None


@router.post("/{order_id}/confirm")
async def confirm_order(order_id: str, body: ConfirmIn, user: dict = Depends(get_current_user),
                        db=Depends(get_db)):
    """A person confirms an email/Shopify order's details; it moves to ``new``."""
    _require_desk(user)
    row = load_order(db, user, order_id)
    if row.get("status") != "needs_review":
        raise HTTPException(409, "Only orders waiting for review can be confirmed")
    try:
        confirmed = oq.structured_order("manual", row["source_ref"], body.model_dump(mode="json"))
    except oq.OrderQueueError as exc:
        raise HTTPException(422, str(exc)) from None
    changes = {
        "account_ref": confirmed.account_ref, "account_name": confirmed.account_name,
        "ship_state": confirmed.ship_state, "requested_date": confirmed.requested_date,
        "lines": [line.as_dict() for line in confirmed.lines], "status": "new", "check_result": None,
    }
    if confirmed.channel is not None:
        changes["channel"] = confirmed.channel
    return _update(db, user, order_id, "needs_review", changes)


class ChannelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Optional[Channel]


@router.post("/{order_id}/channel")
async def set_channel(order_id: str, body: ChannelIn, user: dict = Depends(get_current_user),
                      db=Depends(get_db)):
    """Set or clear (null = unassigned) an order's market/channel. Status is unchanged."""
    _require_desk_or_rep(user)
    row = load_order(db, user, order_id)
    return _update(db, user, order_id, row.get("status", ""), {"channel": body.channel})


def _update(db, user: dict, order_id: str, expected_status: str, changes: dict) -> dict:
    changes = {**changes, "updated_at": datetime.now(timezone.utc).isoformat()}
    try:
        written = rows(db.table("order_queue").update(changes).eq("company_id", user["company_id"])
                       .eq("id", order_id).eq("status", expected_status).execute())
    except Exception as exc:
        raise HTTPException(503, "Order could not be updated") from exc
    if len(written) != 1:
        raise HTTPException(409, "Order changed while you were working; reload")
    return written[0]


def _load_registry(db, company_id: str):
    """Stored compliance records, read even while the compliance switch is off."""
    try:
        from app.api.compliance import _load_registry_from_db
        from app.intelligence.compliance import ComplianceModule
        module = ComplianceModule(company_id=company_id)
        _load_registry_from_db(module, company_id, db)
        return module._registry
    except Exception:
        log.warning("Compliance registry unavailable for order check")
        return None


async def run_check(row: dict, user: dict, adapter, db) -> dict:
    company_id = user["company_id"]
    available: dict[str, Optional[Decimal]] = {}
    stock_source = "quickbooks"
    try:
        for item in await adapter.get_inventory_merged():
            sku = str(item.get("sku") or "").strip().upper()
            qty = dec(item.get("total_qty"))
            if sku and qty is not None:
                available[sku] = available.get(sku, Decimal("0")) + qty
    except Exception:
        log.warning("Inventory unavailable for order check")
        stock_source = "unavailable"
    try:
        price_entries = rows(db.table("pricing_price_book").select(
            "sku,customer_ref,list_price_per_case,effective_from,effective_to,revision,status,currency,"
            "market_code,channel,package_label")
            .eq("company_id", company_id).eq("status", "approved").execute())
    except Exception:
        log.warning("Price book unavailable for order check")
        price_entries = []
    try:
        licenses = rows(db.table("customer_licenses").select("*").eq("company_id", company_id)
                        .eq("account_ref", row.get("account_ref") or "").execute())
    except Exception:
        log.warning("Customer licences unavailable for order check")
        licenses = []
    registry = _load_registry(db, company_id)
    confirmed_rule = None
    try:
        from app.intelligence.compliance.department import confirmed
        confirmed_rule = confirmed.lookup(confirmed.read_own_rules(db, company_id), company_id)
    except Exception:
        # Without the rulebook nothing can be called allowed.
        log.warning("Rulebook unavailable for order check")
        registry = None
    result = order_check.check_order(row, available=available, price_entries=price_entries,
                                     customer_licenses=licenses, registry=registry, confirmed_rule=confirmed_rule,
                                     today=company_today(db, company_id))
    # Recall evidence is required at both initial check and approval, not only dispatch.
    from app.intelligence.compliance.department.operational_controls import open_recalls, recall_hit
    try:
        recalls = open_recalls(db, company_id)
    except Exception:
        recalls = None
    recall_statuses = []
    for line in result["lines"]:
        status = "unknown" if recalls is None else "problem" if recall_hit(recalls, line["sku"]) else "ok"
        line["checks"]["recall"] = {"status": status, "label": status,
            "message": "Recall evidence unavailable" if status == "unknown" else
                       "Active recall on this SKU: hold until lot-level review" if status == "problem" else
                       "No active recall on record for this SKU"}
        recall_statuses.append(status)
    if "problem" in recall_statuses:
        result.update(verdict="problem", verdict_label="Problem — do not ship")
    elif "unknown" in recall_statuses and result["verdict"] != "problem":
        result.update(verdict="unknown", verdict_label="unknown — verify")
    result["sources"] = {"recalls": "compliance_recalls", "stock": stock_source, "price_book": "pricing_price_book (approved rows)",
                         "customer_license": "customer_licenses",
                         "brand_registration": "compliance registry records"}
    return result


@router.post("/{order_id}/check")
async def check_order(order_id: str, user: dict = Depends(get_current_user),
                      adapter=Depends(get_adapter), db=Depends(get_db)):
    _require_desk(user)
    row = load_order(db, user, order_id)
    if row.get("status") not in ("new", "checked", "on_hold"):
        raise HTTPException(409, "Only new, checked or held orders can be checked")
    result = await run_check(row, user, adapter, db)
    status = "checked" if result["verdict"] == "ok" else "on_hold"
    changes = {"check_result": result, "checked_at": datetime.now(timezone.utc).isoformat(), "status": status,
               "hold_reason": "" if status == "checked" else result["verdict_label"]}
    if row["status"] != status and not oq.can_transition(row["status"], status):
        changes.pop("status")
    return _update(db, user, order_id, row["status"], changes)


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    hold_reason: str = Field(default="", max_length=300)
    delivery_date: Optional[date] = None
    delivery_zone: str = Field(default="", max_length=60)
    delivery_address: str = Field(default="", max_length=300)
    lat: Optional[str] = Field(default=None, max_length=20)
    lng: Optional[str] = Field(default=None, max_length=20)


@router.post("/{order_id}/status")
async def set_status(order_id: str, body: StatusIn, user: dict = Depends(get_current_user),
                     db=Depends(get_db), adapter=Depends(get_adapter)):
    _require_desk(user)
    row = load_order(db, user, order_id)
    current = row.get("status", "")
    if not oq.can_transition(current, body.status):
        raise HTTPException(409, f"An order cannot go from {current} to {body.status}")
    if body.status == "approved":
        check = row.get("check_result") or {}
        if current != "checked" or check.get("verdict") != "ok":
            raise HTTPException(409, "Only orders whose check is fully OK can be approved")
        if "approve_actions" not in perms(user):
            raise HTTPException(403, "Only a manager or owner can approve an order to ship")
    changes: dict = {"status": body.status}
    if body.status == "on_hold":
        changes["hold_reason"] = body.hold_reason or "Put on hold"
    if body.status == "new":
        changes["check_result"] = None
    for key in ("delivery_zone", "delivery_address"):
        if getattr(body, key):
            changes[key] = getattr(body, key)
    if body.delivery_date:
        changes["delivery_date"] = body.delivery_date.isoformat()
    for key in ("lat", "lng"):
        value = getattr(body, key)
        if value is not None:
            parsed = dec(value)
            limit = 90 if key == "lat" else 180
            if parsed is None or abs(parsed) > limit:
                raise HTTPException(422, f"Invalid {key}")
            changes[key] = str(parsed)
    if body.status == "approved":
        # A cached OK is not a release decision. Re-read stock, price, license,
        # registry and rulebook just before approval, for the actual delivery date.
        candidate = {**row, **changes}
        if candidate.get("delivery_date"):
            candidate["requested_date"] = candidate["delivery_date"]
        fresh = await run_check(candidate, user, adapter, db)
        if fresh.get("verdict") != "ok":
            _update(db, user, order_id, current, {"status": "on_hold", "check_result": fresh,
                    "checked_at": datetime.now(timezone.utc).isoformat(), "hold_reason": fresh["verdict_label"]})
            raise HTTPException(409, "Current compliance or order evidence changed; order placed on hold")
        changes.update(check_result=fresh, checked_at=datetime.now(timezone.utc).isoformat())
    if body.status == "shipped":
        from app.intelligence.compliance.department.operational_controls import eligibility
        today = company_today(db, user["company_id"])
        fresh = eligibility(db, user["company_id"], row.get("account_ref"), row.get("ship_state"),
                            row.get("lines") or [], today, _load_registry)
        if fresh["verdict"] != "ok":
            _update(db, user, order_id, current, {"status": "on_hold", "hold_reason":
                    "Dispatch compliance check requires review", "checked_at": datetime.now(timezone.utc).isoformat()})
            raise HTTPException(409, "Dispatch held: recheck licenses, brand registration and active recalls")
    updated = _update(db, user, order_id, current, changes)
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=user["company_id"], event_type="order_queue_status",
                          actor_id=user.get("sub"), metadata={"order_id": order_id, "from": current,
                                                               "to": body.status})
    except Exception:
        log.warning("Order status audit unavailable")
    return updated


class LicenseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_ref: str = Field(min_length=1, max_length=150)
    state_code: str = Field(min_length=2, max_length=2, pattern=r"^[A-Za-z]{2}$")
    license_number: str = Field(min_length=1, max_length=60)
    license_type: str = Field(default="", max_length=60)
    expiration_date: Optional[date] = None
    status: Literal["active", "expired", "suspended", "revoked"] = "active"


@router.post("/customer-licenses")
async def add_customer_license(body: LicenseIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _require_desk(user)
    record = {**body.model_dump(mode="json"), "state_code": body.state_code.upper(),
              "company_id": user["company_id"], "verified_by": user.get("sub"),
              "updated_at": datetime.now(timezone.utc).isoformat()}
    try:
        written = rows(db.table("customer_licenses").upsert(
            record, on_conflict="company_id,account_ref,state_code,license_number").execute())
    except Exception as exc:
        raise HTTPException(503, "Licence could not be saved") from exc
    if len(written) != 1 or written[0].get("company_id") != user["company_id"]:
        raise HTTPException(503, "Licence save was not confirmed")
    return written[0]


@router.get("/customer-licenses/{account_ref}")
async def list_customer_licenses(account_ref: str, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _require_desk_or_rep(user)
    if not _desk(user) and not rep_owns_account(db, user, account_ref):
        raise HTTPException(404, "Account not found")
    return {"licenses": db_rows(lambda: db.table("customer_licenses").select("*")
                                .eq("company_id", user["company_id"]).eq("account_ref", account_ref).execute(),
                                "Customer licences")}
