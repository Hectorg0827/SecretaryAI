"""Inventory planning and lot traceability under /api/logistics/inventory.

Mounted inside the logistics router, so the Logistics module switch
(LOGISTICS_ENABLED, default off) and the subscription paywall apply. The
company comes only from the authenticated user; every query carries it.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator

from app.api.deps import get_adapter, get_db
from app.auth.rbac import require_permission
from app.intelligence.inventory_monitor import count_needs_checking
from app.intelligence.wholesale_distribution.logistics.inventory_planning import (
    PlanningInput, SupplyProfile, inbound_quantities, plan_sku,
)
from app.intelligence.wholesale_distribution.logistics.journey import ShipmentLedger
from app.intelligence.wholesale_distribution.logistics.lot_traceability import (
    LotBalanceConflict, LotError, LotStoreUnavailable, SupabaseLotStore, receipt_movements,
)
from app.intelligence.wholesale_distribution.logistics.store import SupabaseEventStore

log = logging.getLogger(__name__)
router = APIRouter()

PROFILES = "sku_supply_profiles"
Text = Annotated[str, Field(min_length=1, max_length=120)]
OptText = Annotated[str, Field(default="", max_length=120)]


def _dec(value, *, allow_none: bool = True) -> Optional[Decimal]:
    if value is None and allow_none:
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("not a number") from None
    if not d.is_finite() or d < 0:
        raise ValueError("must be a finite non-negative number")
    return d


def _load_profiles(db, company_id: str) -> dict[str, SupplyProfile]:
    try:
        res = db.table(PROFILES).select("*").eq("company_id", company_id).execute()
        rows = res.data if isinstance(res.data, list) else None
        if rows is None:
            raise ValueError("malformed")
        out = {}
        for r in rows:
            if str(r.get("company_id")) != str(company_id):
                raise ValueError("tenant mismatch")
            out[str(r["sku"]).strip().upper()] = SupplyProfile(
                cases_per_pallet=r.get("cases_per_pallet"), pallets_per_20ft=r.get("pallets_per_20ft"),
                pallets_per_40ft=r.get("pallets_per_40ft"), moq_cases=_dec(r.get("moq_cases")),
                lead_time_days=r.get("lead_time_days"), service_level=_dec(r.get("service_level")),
                safety_stock_override=_dec(r.get("safety_stock_override")))
        return out
    except Exception as exc:  # noqa: BLE001
        log.warning("SKU supply profiles unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="SKU supply settings unavailable") from None


@router.get("/plan")
async def stock_plan(
    user: dict = Depends(require_permission("view_inventory")),
    db=Depends(get_db),
    adapter=Depends(get_adapter),
):
    """Reorder points, safety stock, horizon incl. on-water stock, container fill, flags."""
    company_id = user["company_id"]
    try:
        inventory = await adapter.get_inventory_merged()
    except Exception as exc:  # noqa: BLE001
        log.warning("inventory source unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Inventory data unavailable") from None
    profiles = _load_profiles(db, company_id)
    try:
        ledger = ShipmentLedger.load(company_id, SupabaseEventStore(db))
        inbound = inbound_quantities(ledger.shipments())
    except Exception as exc:  # noqa: BLE001
        log.warning("shipment ledger unavailable (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Shipment data unavailable") from None
    try:
        lots = SupabaseLotStore(db).load(company_id).lot_ages(date.today())
    except LotStoreUnavailable:
        raise HTTPException(status_code=503, detail="Lot data unavailable") from None

    plans, counts_to_check = [], []
    for item in inventory:
        sku = str(item.get("sku") or item.get("qb_id") or "").strip()
        if not sku:
            continue
        if count_needs_checking(item.get("total_qty")):
            counts_to_check.append(sku)
            continue  # QuickBooks shows less than zero: no plan from a wrong count
        try:
            on_hand = _dec(item.get("total_qty", 0), allow_none=False)
            rate = None
            if item.get("weekly_sell_rate_observed") is True:
                rate = _dec(item.get("weekly_sell_rate"), allow_none=False) / 7
        except ValueError:
            raise HTTPException(status_code=503, detail="Inventory measurement unavailable") from None
        key = sku.upper()
        inb = inbound.get(key, {})
        plan = plan_sku(PlanningInput(
            sku=sku, name=str(item.get("product_name") or ""), on_hand=on_hand,
            on_water=inb.get("on_water", Decimal(0)), on_order=inb.get("on_order", Decimal(0)),
            avg_daily_demand=rate, lots=[l for l in lots if l["sku"] == key],
            profile=profiles.get(key, SupplyProfile()),
        ), date.today())
        plans.append(plan.to_dict())
    order = {"order_now": 0, "order_soon": 1, "overstock": 2, "unassessed": 3, "ok": 4}
    plans.sort(key=lambda p: (order.get(p["status"], 9), p["sku"]))
    return {"skus": plans, "count": len(plans), "counts_to_check": counts_to_check, "as_of": date.today().isoformat(),
            "source_note": "Stock and sales rate from QuickBooks/warehouse data; on-water and on-order "
                           "quantities from recorded shipments; aging from recorded lots. Suggestions only."}


class SupplyProfileRequest(BaseModel):
    cases_per_pallet: Optional[int] = Field(default=None, gt=0, le=10_000)
    pallets_per_20ft: Optional[int] = Field(default=None, gt=0, le=100)
    pallets_per_40ft: Optional[int] = Field(default=None, gt=0, le=100)
    moq_cases: Optional[Decimal] = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    lead_time_days: Optional[int] = Field(default=None, ge=1, le=730)
    service_level: Optional[Literal["0.880", "0.930", "0.950", "0.970", "0.990"]] = None
    safety_stock_override: Optional[Decimal] = Field(default=None, ge=0, max_digits=18, decimal_places=4)


@router.put("/profiles/{sku}")
async def save_supply_profile(
    sku: str, request: SupplyProfileRequest,
    user: dict = Depends(require_permission("manage_inventory")),
    db=Depends(get_db),
):
    sku = sku.strip()
    if not 1 <= len(sku) <= 120:
        raise HTTPException(status_code=422, detail="Invalid SKU")
    row = {"company_id": user["company_id"], "sku": sku, "updated_by": str(user.get("sub", ""))}
    for k, v in request.model_dump().items():
        row[k] = str(v) if isinstance(v, Decimal) else v
    try:
        db.table(PROFILES).upsert(row, on_conflict="company_id,sku").execute()
    except Exception as exc:  # noqa: BLE001
        log.warning("supply profile save failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Not saved; please try again") from None
    return {"saved": True, "sku": sku}


class LotReceiptLine(BaseModel):
    sku: Text
    lot: Text
    good_cases: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    expiry_date: Optional[date] = None


class LotReceiptRequest(BaseModel):
    receipt_ref: Text
    supplier_id: OptText
    supplier_name: OptText
    received_on: date
    shipment_id: OptText
    po_number: OptText
    lines: list[LotReceiptLine] = Field(min_length=1, max_length=500)

    @field_validator("supplier_name")
    @classmethod
    def _supplier(cls, v, info):
        if not v and not info.data.get("supplier_id"):
            raise ValueError("supplier_id or supplier_name is required")
        return v


@router.post("/lots/receipts", status_code=201)
async def record_lot_receipt(
    request: LotReceiptRequest,
    user: dict = Depends(require_permission("manage_inventory")),
    db=Depends(get_db),
):
    """Record which lots arrived on a receipt (named person vouches: user_confirmed)."""
    try:
        moves = receipt_movements(
            user["company_id"], lines=[l.model_dump() for l in request.lines],
            supplier_id=request.supplier_id, supplier_name=request.supplier_name,
            receipt_ref=request.receipt_ref, received_on=request.received_on,
            source_system="user_confirmed", recorded_by=str(user.get("sub", "")),
            shipment_id=request.shipment_id, po_number=request.po_number)
        SupabaseLotStore(db).append(moves)
    except LotError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except LotStoreUnavailable:
        raise HTTPException(status_code=503, detail="Not saved; lot ledger unavailable") from None
    return {"recorded": len(moves)}


class LotAllocationRequest(BaseModel):
    sku: Text
    quantity_cases: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    customer_id: Text
    customer_name: OptText
    invoice_ref: Text
    invoice_line_ref: OptText
    invoice_date: date
    lot_code: Optional[str] = Field(default=None, max_length=120)
    dry_run: bool = False


@router.post("/lots/allocations")
async def allocate_invoice_line_to_lots(
    request: LotAllocationRequest,
    user: dict = Depends(require_permission("manage_inventory")),
    db=Depends(get_db),
):
    """Carry lots through a sale: assign an invoice line to lots (FEFO unless lot named)."""
    store = SupabaseLotStore(db)
    try:
        ledger = store.load(user["company_id"])
        result = ledger.allocate_invoice_line(
            sku=request.sku, quantity=request.quantity_cases, customer_id=request.customer_id,
            customer_name=request.customer_name, invoice_ref=request.invoice_ref,
            invoice_line_ref=request.invoice_line_ref, occurred_on=request.invoice_date,
            source_system="user_confirmed", recorded_by=str(user.get("sub", "")),
            lot_code=request.lot_code)
        from app.intelligence.compliance.department.operational_controls import open_recalls, recall_hit
        try:
            recalls = open_recalls(db, user["company_id"])
        except Exception as exc:
            raise HTTPException(503, "Recall evidence unavailable; allocation not cleared") from exc
        if any(recall_hit(recalls, m.sku, m.lot_code) for m in result.movements):
            raise HTTPException(409, "Active recall quarantine: review the affected lot before allocation")
        if not request.dry_run:
            store.append(result.movements)
    except LotBalanceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except LotError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except LotStoreUnavailable:
        raise HTTPException(status_code=503, detail="Lot ledger unavailable; nothing was saved") from None
    return dict(result.to_dict(), saved=not request.dry_run)


@router.get("/lots/recall")
async def lot_recall_report(
    sku: str = Query(min_length=1, max_length=120),
    lot: str = Query(min_length=1, max_length=120),
    format: Literal["json", "csv"] = "json",
    user: dict = Depends(require_permission("manage_inventory")),
    db=Depends(get_db),
):
    """Which customers received this lot, from which supplier receipt; CSV export."""
    try:
        report = SupabaseLotStore(db).load(user["company_id"]).recall(sku, lot)
    except LotStoreUnavailable:
        raise HTTPException(status_code=503, detail="Lot ledger unavailable") from None
    if format == "csv":
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in f"{sku}_{lot}")[:80]
        return Response(report.to_csv(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="recall_{safe}.csv"'})
    return report.to_dict()
