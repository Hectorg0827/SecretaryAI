"""Read-only overnight scan for every active company.

The task receives a UnifiedDataAdapter, NOT the source-specific
QuickBooksAdapter. Source failures must propagate to the Celery task, which
records failure rather than publishing a misleading "all clear" snapshot.
No provider writes or notifications are performed here.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.intelligence.account_health import score_account
from app.intelligence.inventory_monitor import at_or_below_reorder_point, evaluate_inventory
from app.intelligence.net_sales import EXCLUDED


async def run_overnight_scan(company_id: str, adapter) -> dict:
    """Analyze current account and inventory health via the unified adapter."""
    results = {
        "company_id": company_id,
        "accounts_scanned": 0,
        "accounts_unscored": 0,
        "alerts_detected": 0,
        "alerts_queued": 0,  # legacy field: no delivery/queue is performed in this scan
        "inventory_alerts": [],
        "account_alerts": [],
        "inventory_rows": [],
    }

    # UnifiedDataAdapter exposes these methods. Source-specific get_customers,
    # get_invoices and get_inventory belong to QuickBooksAdapter instead.
    # Never convert connection exceptions into a successful empty scan.
    customers = await adapter.get_all_customers()
    invoices = await adapter.get_orders_last_n_days(365)
    inventory = await adapter.get_inventory_qb()

    orders_by_customer: dict[str, list[dict]] = {}
    for inv in invoices:
        orders_by_customer.setdefault(inv.customer_id, []).append(
            {"date": inv.date, "total": float(inv.total)}
        )

    for customer in customers:
        cust_orders = orders_by_customer.get(customer.qb_id, [])
        last_order_date = max((o["date"] for o in cust_orders), default=None)
        try:
            health = score_account(
                account_id=customer.id,
                account_name=customer.name,
                last_order_date=last_order_date,
                avg_order_cycle_days=None,
                order_history=cust_orders,
                current_balance=customer.balance,
            )
        except ValueError:
            # An unscorable account (e.g. a customer credit balance) is
            # counted, never alerted on, and must not abort the whole scan.
            results["accounts_unscored"] += 1
            continue

        results["accounts_scanned"] += 1
        if health.status in ("at_risk", "dormant"):
            results["account_alerts"].append(
                {
                    "account_id": customer.id,
                    "account_name": customer.name,
                    "status": health.status,
                    "flags": health.flags,
                }
            )
            results["alerts_detected"] += 1

    rates = _sell_rates(invoices)
    for item in inventory:
        weekly_rate = rates.get(item.qb_id, Decimal("0"))
        row = {
            "qb_item_id": item.qb_id, "product_name": item.name or item.qb_id, "sku": item.sku,
            "warehouse_1_qty": int(item.quantity_on_hand), "warehouse_2_qty": 0,
            "weekly_sell_rate": str(weekly_rate), "stock_status": "unknown",
        }
        results["inventory_rows"].append(row)
        if item.quantity_on_hand < 0:
            continue  # below zero: the count is wrong, so no stock alert
        reorder_point = getattr(item, "reorder_point", None)
        status = evaluate_inventory(
            item_id=item.id,
            product_name=item.name,
            warehouse_1_qty=int(item.quantity_on_hand),
            warehouse_2_qty=0,
            weekly_sell_rate=weekly_rate,
        )
        if status.status == "healthy" and at_or_below_reorder_point(item.quantity_on_hand, reorder_point):
            status.status = "low"
            status.message = "At or below the reorder point set in QuickBooks."
        row["stock_status"] = status.status

        if status.status in ("critical", "out_of_stock") or (
                status.status == "low" and at_or_below_reorder_point(item.quantity_on_hand, reorder_point)):
            results["inventory_alerts"].append(
                {
                    "item_id": item.id,
                    "product_name": item.name,
                    "status": status.status,
                    "message": status.message,
                }
            )
            results["alerts_detected"] += 1

    return results


SELL_RATE_DAYS = 91


def _weeks_of_history(invoices, today: date) -> int:
    """Up to 13 weeks; fewer when the company has not sold for that long."""
    first = min((inv.date for inv in invoices), default=today)
    return max(1, min(SELL_RATE_DAYS // 7, ((today - first).days + 7) // 7))


def _sell_rates(invoices, today: date | None = None) -> dict[str, Decimal]:
    """Average units sold per week for each product, returns included."""
    today = today or date.today()
    cutoff = today - timedelta(days=SELL_RATE_DAYS)
    sold: dict[str, Decimal] = {}
    for inv in invoices:
        if inv.date <= cutoff or str(inv.status or "").casefold() in EXCLUDED:
            continue
        for line in inv.line_items:
            item_id, quantity = str(line.get("item_id") or ""), line.get("quantity")
            if item_id and quantity is not None:
                sold[item_id] = sold.get(item_id, Decimal("0")) + Decimal(str(quantity))
    weeks = _weeks_of_history(invoices, today)
    return {item: max(units / weeks, Decimal("0")).quantize(Decimal("0.01")) for item, units in sold.items()}


def store_inventory(db, company_id: str, rows: list[dict]) -> None:
    """Save tonight's stock and weekly sales rate for every product.

    The dashboard, Inbox and stock pages read the rate from here. Products no
    longer in QuickBooks are removed, so they cannot raise alerts.
    """
    stamp = datetime.now(timezone.utc).isoformat()
    records = [{"company_id": company_id, **row, "last_updated": stamp} for row in rows]
    for start in range(0, len(records), 500):
        db.table("inventory").upsert(records[start:start + 500], on_conflict="company_id,qb_item_id").execute()
    if records:
        db.table("inventory").delete().eq("company_id", company_id).lt("last_updated", stamp).execute()
