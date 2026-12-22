"""Delivery planning: group approved orders by date and zone, order the stops.

No paid maps API. An optional geocoder hook exists behind the server flag
SALES_OPS_GEOCODER_ENABLED (default off); no provider is bundled, so with the
flag off (or no provider) stops without coordinates are listed as unrouted.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_current_user, get_db
from app.intelligence.sales_ops import routing

from ._shared import db_rows, perms, rows

router = APIRouter()
PLANNABLE = ("approved", "scheduled")


def geocoder_enabled() -> bool:
    return os.getenv("SALES_OPS_GEOCODER_ENABLED", "false").strip().lower() in ("1", "true", "yes")


def get_geocoder() -> Optional[routing.Geocoder]:
    """Hook for a future geocoder adapter. Off by default; none bundled."""
    if not geocoder_enabled():
        return None
    return None


def _desk(user: dict) -> None:
    if "view_orders" not in perms(user):
        raise HTTPException(403, "Only the order desk can plan deliveries")


def _depot(lat: Optional[str], lng: Optional[str]) -> Optional[dict]:
    if lat is None and lng is None:
        return None
    try:
        la, lo = Decimal(lat), Decimal(lng)
    except Exception:
        raise HTTPException(422, "Depot needs both a valid lat and lng") from None
    if abs(la) > 90 or abs(lo) > 180:
        raise HTTPException(422, "Depot coordinates out of range")
    return {"lat": la, "lng": lo}


def _orders(db, user: dict, day: date) -> list[dict]:
    return db_rows(lambda: db.table("order_queue").select(
        "id,account_name,ship_state,status,delivery_date,requested_date,delivery_zone,delivery_address,lat,lng")
        .eq("company_id", user["company_id"]).in_("status", list(PLANNABLE))
        .eq("delivery_date", day.isoformat()).execute(), "Order queue")


@router.get("/plan")
async def plan(day: date = Query(..., alias="date"), depot_lat: Optional[str] = Query(None),
               depot_lng: Optional[str] = Query(None), user: dict = Depends(get_current_user),
               db=Depends(get_db)):
    _desk(user)
    plans = routing.plan_deliveries(_orders(db, user, day), _depot(depot_lat, depot_lng), get_geocoder())
    return {"date": day.isoformat(), "plans": plans, "geocoder_enabled": geocoder_enabled(),
            "status": "proposal", "actions_executed": False}


class SaveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zone: str
    depot_lat: Optional[str] = None
    depot_lng: Optional[str] = None


@router.post("/plan/{day}/save")
async def save_plan(day: date, body: SaveIn, user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Save the computed route for one zone and mark its approved orders scheduled."""
    _desk(user)
    orders = [o for o in _orders(db, user, day)
              if (o.get("delivery_zone") or o.get("ship_state") or "no-zone") == body.zone]
    if not orders:
        raise HTTPException(404, "No approved orders for that date and zone")
    plan = routing.plan_deliveries(orders, _depot(body.depot_lat, body.depot_lng), get_geocoder())[0]
    try:
        saved = rows(db.table("delivery_plans").insert({
            "company_id": user["company_id"], "delivery_date": day.isoformat(), "zone": body.zone,
            "stops": plan["stops"], "unrouted": plan["unrouted"], "total_km": plan["total_km"],
            "method": plan["method"], "created_by": user.get("sub"),
        }).execute())
    except Exception as exc:
        raise HTTPException(503, "Plan could not be saved") from exc
    scheduled = 0
    for stop in plan["stops"]:
        try:
            done = rows(db.table("order_queue").update({
                "status": "scheduled", "updated_at": datetime.now(timezone.utc).isoformat()})
                .eq("company_id", user["company_id"]).eq("id", stop["order_id"]).eq("status", "approved")
                .execute())
            scheduled += len(done)
        except Exception:
            pass
    return {"plan": saved[0] if saved else plan, "orders_scheduled": scheduled}
