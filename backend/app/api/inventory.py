"""Inventory API — real QB + warehouse data."""
import logging
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_adapter
from app.auth.rbac import require_permission
from app.intelligence.inventory_monitor import (
    InventoryStatus, at_or_below_reorder_point, count_needs_checking, evaluate_inventory,
)
from app.intelligence.demand_forecasting import forecast_product

log = logging.getLogger(__name__)
router = APIRouter()


def _inventory_status(item: dict) -> InventoryStatus:
    """Keep missing velocity distinct from a measured zero and retain fractions."""
    try:
        qty = Decimal(str(item.get("total_qty")))
        if not qty.is_finite():
            raise ValueError
        rate = None
        if item.get("weekly_sell_rate_observed") is True:
            rate = Decimal(str(item.get("weekly_sell_rate")))
            if not rate.is_finite() or rate < 0:
                raise ValueError
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(status_code=503, detail="Inventory measurement unavailable") from None
    status = evaluate_inventory(
        item_id=item.get("qb_id", ""),
        product_name=item.get("product_name", ""),
        warehouse_1_qty=qty,
        warehouse_2_qty=0,
        weekly_sell_rate=rate if rate is not None else Decimal(0),
    )
    if qty < 0:
        # One wrong count must not hide every other product.
        status.status = "unassessed"
        status.needs_po = False
        status.weeks_remaining = None
        status.message = "Count needs checking: QuickBooks shows less than zero in stock."
        return status
    if rate is None and qty > 0:
        status.status = "unassessed"
        status.needs_po = False
        status.weeks_remaining = None
        status.message = "Sales rate unavailable; stock coverage has not been assessed."
    if status.status in ("unassessed", "healthy") and at_or_below_reorder_point(qty, item.get("reorder_point")):
        status.status = "low"
        status.message = "At or below the reorder point set in QuickBooks."
    return status


def _build_alert_dict(item: dict, status) -> dict:
    """
    Normalise a merged inventory item into the InventoryAlert shape
    expected by the frontend:
      item_id, product_name, total_qty, weeks_remaining, stock_status, needs_po
    """
    return {
        "item_id":        item.get("qb_id", ""),          # was missing
        "product_name":   item.get("product_name", ""),
        "total_qty":      item.get("total_qty", 0),
        "weeks_remaining": float(status.weeks_remaining) if status.weeks_remaining is not None else None,
        "stock_status":   status.status,                   # was `status`
        "needs_po":       status.status in ("critical", "out_of_stock"),
        "reorder_point":  item.get("reorder_point"),
    }


@router.get("/")
@router.get("", include_in_schema=False)
async def list_inventory(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    status_filter: str = Query(None, alias="status"),
    user: dict = Depends(require_permission("view_inventory")),
    adapter=Depends(get_adapter),
):
    """
    List all inventory items.
    Response key is `items` (not `inventory`) to match frontend interface.
    """
    inventory = await adapter.get_inventory_merged()
    results = []
    can_view_cost = user.get("role") in ("owner", "manager", "back_office", "pricing_billbacks")

    for item in inventory:
        status = _inventory_status(item)

        entry = {
            "item_id":        item.get("qb_id"),            # frontend expects item_id
            "product_name":   item.get("product_name"),
            "sku":            item.get("sku"),
            "qb_qty":         item.get("qb_qty", 0),
            "warehouse_qty":  item.get("warehouse_qty", 0),
            "total_qty":      item.get("total_qty", 0),
            "reorder_point":  item.get("reorder_point"),
            "unit_price":     item.get("unit_price", 0),
            "purchase_cost":  item.get("purchase_cost", 0) if can_view_cost else None,
            "count_needs_checking": count_needs_checking(item.get("total_qty")),
            "weekly_sell_rate_observed": item.get("weekly_sell_rate_observed") is True,
            "stock_status":   status.status,               # was `status`
            "weeks_remaining": float(status.weeks_remaining) if status.weeks_remaining is not None else None,
            "needs_po":       status.status in ("critical", "out_of_stock"),
            "source":         item.get("source", "qb"),
            "quantity_source": item.get("quantity_source", "quickbooks"),
            "inventory_quantity_policy": item.get("inventory_quantity_policy", "qb_authoritative"),
            "reconciliation_required": item.get("reconciliation_required", False),
        }

        if status_filter and entry["stock_status"] != status_filter:
            continue
        results.append(entry)

    return {"items": results[offset:offset+limit], "total": len(results), "offset": offset, "limit": limit}  # `items`, not `inventory`


@router.get("/alerts")
async def get_inventory_alerts(
    user: dict = Depends(require_permission("view_inventory")),
    adapter=Depends(get_adapter),
):
    """Returns only items with low or critical stock status."""
    inventory = await adapter.get_inventory_merged()
    alerts = []
    unassessed = 0

    for item in inventory:
        status = _inventory_status(item)

        if status.status == "unassessed":
            unassessed += 1
        if status.status in ("critical", "low", "out_of_stock"):
            alerts.append(_build_alert_dict(item, status))

    return {"alerts": alerts, "count": len(alerts), "unassessed_count": unassessed}


@router.get("/{item_id}/forecast")
async def get_item_forecast(
    item_id: str,
    user: dict = Depends(require_permission("view_inventory")),
    adapter=Depends(get_adapter),
):
    """Demand forecast and recommended reorder date for a specific item."""
    inventory = await adapter.get_inventory_merged()
    item = next((i for i in inventory if i.get("qb_id") == item_id), None)

    if not item:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    # Derive sales history from actual QuickBooks invoices. Never manufacture
    # eight weeks of history by repeating the current weekly average.
    from datetime import date, datetime
    from app.intelligence.demand_forecasting import DEFAULT_LEAD_TIME_WEEKS

    try:
        invoices = await adapter.get_orders_last_n_days(84)
    except Exception as exc:
        log.warning("Inventory forecast source unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Historical sales data unavailable") from exc

    today = date.today()
    history = [0.0] * 12  # Oldest week first; backed by a complete invoice query.
    matching_invoices = 0
    sku = str(item.get("sku") or "").strip().casefold()
    product = str(item.get("product_name") or "").strip().casefold()

    for invoice in invoices:
        raw_date = invoice.get("date", invoice.get("order_date")) if isinstance(invoice, dict) else invoice.date
        if isinstance(raw_date, datetime):
            raw_date = raw_date.date()
        if not isinstance(raw_date, date):
            try:
                raw_date = date.fromisoformat(str(raw_date))
            except (TypeError, ValueError):
                continue
        age = (today - raw_date).days
        if age < 0 or age >= 84:
            continue
        status = str(invoice.get("status", "") if isinstance(invoice, dict) else invoice.status).lower()
        if status in ("void", "voided", "cancelled", "canceled", "refunded"):
            continue
        lines = invoice.get("line_items", invoice.get("items", [])) if isinstance(invoice, dict) else invoice.line_items
        found = False
        for line in lines or []:
            if not isinstance(line, dict):
                continue
            line_sku = str(line.get("sku") or "").strip().casefold()
            line_name = str(line.get("name") or "").strip().casefold()
            if (sku and line_sku == sku) or (product and line_name == product):
                try:
                    qty = float(line.get("quantity", 0))
                except (TypeError, ValueError):
                    continue
                if 0 < qty < float("inf"):
                    history[11 - age // 7] += qty
                    found = True
        if found:
            matching_invoices += 1

    raw_lead = item.get("lead_time_weeks")
    try:
        lead_time = int(raw_lead)
        if not 1 <= lead_time <= 104:
            raise ValueError("lead time out of range")
        lead_time_source = "product"
    except (TypeError, ValueError):
        lead_time = DEFAULT_LEAD_TIME_WEEKS
        lead_time_source = "industry_default"

    forecast = forecast_product(
        product_name=item.get("product_name", ""),
        current_qty=float(item.get("total_qty", 0)),
        weekly_sell_history=history if matching_invoices else [],
        lead_time_weeks=lead_time,
        today=today,
    )
    observed_weeks = sum(1 for qty in history if qty > 0)
    confidence = (
        "high" if observed_weeks >= 8 else
        "medium" if observed_weeks >= 4 else "low"
    )

    return {
        "product_name": item.get("product_name", ""),
        "current_stock": item.get("total_qty", 0),
        "projected_stockout_date": forecast.projected_stockout_date,
        "recommended_reorder_date": forecast.recommended_reorder_date,
        "recommended_order_qty": forecast.recommended_order_qty,
        "weekly_forecast": [],
        "weekly_sell_history": history if matching_invoices else [],
        "historical_invoice_count": matching_invoices,
        "lead_time_weeks": lead_time,
        "lead_time_source": lead_time_source,
        "data_source": "quickbooks_invoices",
        "confidence": confidence,
    }
