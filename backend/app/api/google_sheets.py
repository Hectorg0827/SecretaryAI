"""Export a list to a new Google Sheet in the company's connected Google account.

A person presses the button, and only a new private file is made, so there is
no draft to approve. Existing sheets are never read or changed here.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from app.api.accounts import list_accounts
from app.api.deps import get_adapter, get_db
from app.api.inventory import list_inventory
from app.auth.rbac import get_current_user
from app.connectors.google_access import failure_reason
from app.utils.audit import write_audit_event
from app.utils.rate_limiter import RedisRateLimiter, require_rate_limit

log = logging.getLogger(__name__)
router = APIRouter()
_EVERYTHING = 1_000_000
_limiter = RedisRateLimiter(max_calls=5, window_seconds=300, prefix="rl:sheet-export")


class ExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    list: Literal["inventory", "customers"]


def _exporter(user: dict = Depends(get_current_user)) -> dict:
    # The file lands in the company's Google account, with every customer or product in it.
    if user.get("role") not in ("owner", "manager", "back_office"):
        raise HTTPException(403, "Your role cannot export lists")
    return user


async def _inventory_rows(user: dict, adapter) -> list[list]:
    items = (await list_inventory(limit=_EVERYTHING, offset=0, status_filter=None,
                                  user=user, adapter=adapter))["items"]
    return [["Product", "SKU", "Quantity", "Unit price", "Stock status", "Weeks of stock left"]] + [
        [i["product_name"], i["sku"], i["total_qty"], i["unit_price"], i["stock_status"].replace("_", " "),
         i["weeks_remaining"]] for i in items]


async def _customer_rows(user: dict, adapter) -> list[list]:
    accounts = (await list_accounts(limit=_EVERYTHING, user=user, adapter=adapter))["accounts"]
    return [["Customer", "Email", "Phone", "State", "Balance", "Last order (past 365 days)", "Average order",
             "Health"]] + [
        [a["name"], a["email"], a["phone"], a["state"], a["current_balance"], a["last_order_date"],
         a["avg_order_value"] if a["avg_order_value_observed"] else None, a["health_status"]] for a in accounts]


@router.post("/export", dependencies=[Depends(require_rate_limit(_limiter))])
async def export_list(body: ExportBody, user: dict = Depends(_exporter),
                      adapter=Depends(get_adapter), db=Depends(get_db)):
    sheets = adapter.google_sheets
    if sheets is None:
        raise HTTPException(409, "Google is not connected. The owner can connect it in Settings.")
    rows = await (_inventory_rows if body.list == "inventory" else _customer_rows)(user, adapter)
    if len(rows) == 1:
        raise HTTPException(409, "There is nothing to export yet")
    title = f"Lion BI {body.list} {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC"
    try:
        url = await sheets.create_with_rows(title, rows)
    except Exception as exc:
        log.error("Google Sheets export failed (%s)", failure_reason(exc))
        raise HTTPException(502, "Google did not accept the export. Try again, or reconnect Google in "
                                 "Settings.") from None
    write_audit_event(db, company_id=user["company_id"], event_type="list_exported", actor_id=user["sub"],
                      metadata={"list": body.list, "rows": len(rows) - 1, "destination": "google_sheets"})
    return {"url": url, "rows": len(rows) - 1}
