"""Short lists behind the search boxes: customers, products and suppliers.

One place, so every form offers the same names and nobody types a code from
memory. Names only: no balances, prices or costs. Each list checks its own
permission, and a sales rep gets only the customers assigned to them.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.concurrency import run_in_threadpool

from app.api.accounts import _assignments, _rep_names
from app.api.company_setup import _read
from app.api.deps import get_adapter, get_db
from app.auth.rbac import ROLE_PERMISSIONS, get_current_user
from app.connectors.errors import QuickBooksNotConnected

log = logging.getLogger(__name__)
router = APIRouter()


def _allow(response: Response, user: dict, *any_of: str) -> set[str]:
    response.headers["Cache-Control"] = "private, no-store"
    mine = ROLE_PERMISSIONS.get(str(user.get("role") or ""), set())
    if not mine.intersection(any_of):
        raise HTTPException(403, "Your role cannot use this list")
    return mine


async def _quickbooks(read, what: str) -> list:
    try:
        return await read()
    except QuickBooksNotConnected:
        raise
    except Exception as exc:
        log.warning("Pick list read failed: %s", what)
        raise HTTPException(503, f"{what} could not be read from QuickBooks") from exc


@router.get("/customers")
async def customers(response: Response, user: dict = Depends(get_current_user),
                    adapter=Depends(get_adapter), db=Depends(get_db)):
    mine = _allow(response, user, "view_customers", "view_own_accounts")
    own_only = "view_customers" not in mine
    try:
        assigned = await run_in_threadpool(_assignments, db, user["company_id"])
    except HTTPException:
        if own_only:
            raise  # without assignments nothing proves a customer is theirs
        assigned = {}
    if own_only:
        assigned = {c: r for c, r in assigned.items() if r == user.get("sub")}
        if not assigned:
            return {"items": []}
    names = await run_in_threadpool(_rep_names, db, user["company_id"]) if assigned else {}
    found = await _quickbooks(adapter.get_customer_addresses, "Customers")
    items = [{"id": str(c["id"]), "name": c["name"], "city": c.get("city") or "", "state": c.get("state") or "",
              "email": c.get("email") or "", "rep": names.get(assigned.get(str(c["id"]), ""), "")}
             for c in found if not own_only or str(c["id"]) in assigned]
    return {"items": sorted(items, key=lambda c: c["name"].casefold())}


@router.get("/products")
async def products(response: Response, user: dict = Depends(get_current_user),
                   adapter=Depends(get_adapter), db=Depends(get_db)):
    """Products by code: the ones set up in Lion BI, then the rest of QuickBooks."""
    _allow(response, user, "view_inventory", "view_pricing", "manage_compliance")
    saved = await run_in_threadpool(_read, db, "stock_skus", "company_id,sku,product_name", user["company_id"], "sku")
    items = {str(p["sku"]).casefold(): {"id": str(p["sku"]), "name": str(p.get("product_name") or p["sku"])}
             for p in saved if p.get("sku")}
    without_code, complete = 0, True
    try:
        for p in await _quickbooks(adapter.get_order_catalog, "Products"):
            if p.get("active") is False:
                continue
            if p["sku"]:
                items.setdefault(p["sku"].casefold(), {"id": p["sku"], "name": p["name"]})
            else:
                without_code += 1
    except (HTTPException, QuickBooksNotConnected):
        if not items:
            raise
        complete = False
    return {"items": sorted(items.values(), key=lambda p: p["name"].casefold()),
            "without_code": without_code, "complete": complete}


@router.get("/suppliers")
async def suppliers(response: Response, user: dict = Depends(get_current_user), adapter=Depends(get_adapter)):
    _allow(response, user, "draft_purchase_orders", "view_pricing")
    names = await _quickbooks(adapter.get_supplier_names, "Suppliers")
    return {"items": [{"id": n, "name": n} for n in sorted(set(names), key=str.casefold)]}
