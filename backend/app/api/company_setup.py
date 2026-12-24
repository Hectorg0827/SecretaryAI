"""Company setup: warehouses, stock products, and where each customer sells.

These records are what receiving, stock counts and purchase orders need before
they can start. Nothing here changes a stock quantity or writes to QuickBooks.
"""
from __future__ import annotations

import logging
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api._desk_access import LEADERS, desk_user
from app.api.deps import get_adapter, get_db
from app.intelligence.pricing.sources import PricingSourceUnavailable, read_all

log = logging.getLogger(__name__)
router = APIRouter()
leader = desk_user(LEADERS)


def _text(value: str) -> str:
    cleaned = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    if not cleaned:
        raise ValueError("This cannot be blank")
    return cleaned


class WarehouseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=120)
    _clean = field_validator("code", "name")(lambda cls, v: _text(v))


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    _clean = field_validator("name")(lambda cls, v: _text(v))


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=120)
    product_name: str = Field(min_length=1, max_length=200)
    base_unit: Literal["case", "unit", "pallet"] = "case"
    qb_item_id: Optional[str] = Field(None, max_length=64)
    _clean = field_validator("sku", "product_name")(lambda cls, v: _text(v))


class ProductsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    products: Annotated[list[ProductIn], Field(min_length=1, max_length=2000)]


def _read(db, table: str, columns: str, company_id: str, order: str) -> list[dict]:
    try:
        return read_all(db, table, columns, company_id, order=order)
    except PricingSourceUnavailable:
        raise HTTPException(status_code=503, detail="Setup records are unavailable. Try again") from None


def _write(query, company_id: str) -> list[dict]:
    try:
        rows = query.execute().data
    except Exception as exc:
        if "23505" in str(exc) or "duplicate key" in str(exc):
            raise HTTPException(status_code=409, detail="That code already exists") from None
        log.warning("Company setup write failed")
        raise HTTPException(status_code=503, detail="It could not be saved; nothing changed") from None
    if not isinstance(rows, list) or not rows or any(str(r.get("company_id")) != str(company_id) for r in rows):
        raise HTTPException(status_code=503, detail="The save could not be confirmed")
    return rows


def _audit(db, user: dict, event: str, metadata: dict) -> None:
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=user["company_id"], event_type=event, actor_id=user.get("sub"), capability="company_setup",
                          path_used="api", metadata=metadata)
    except Exception:
        log.warning("Company setup audit event unavailable")


@router.get("/stock")
def stock_setup(user: dict = Depends(leader), db=Depends(get_db)):
    company_id = user["company_id"]
    warehouses = _read(db, "stock_warehouses", "id,company_id,code,name", company_id, "code")
    products = _read(db, "stock_skus", "company_id,sku,product_name,base_unit,qb_item_id", company_id, "sku")
    return {"warehouses": [{k: w[k] for k in ("id", "code", "name")} for w in warehouses],
            "products": [{k: p.get(k) for k in ("sku", "product_name", "base_unit", "qb_item_id")} for p in products]}


@router.post("/warehouses", status_code=201)
def add_warehouse(body: WarehouseIn, user: dict = Depends(leader), db=Depends(get_db)):
    company_id, code = user["company_id"], body.code.upper()
    row = _write(db.table("stock_warehouses").insert({"company_id": company_id, "code": code, "name": body.name}), company_id)[0]
    _audit(db, user, "warehouse_added", {"code": code})
    return {"id": row["id"], "code": row["code"], "name": row["name"]}


@router.put("/warehouses/{warehouse_id}")
def rename_warehouse(warehouse_id: UUID, body: NameIn, user: dict = Depends(leader), db=Depends(get_db)):
    company_id = user["company_id"]
    if str(warehouse_id) not in {str(w["id"]) for w in _read(db, "stock_warehouses", "id,company_id", company_id, "id")}:
        raise HTTPException(status_code=404, detail="Warehouse not found")
    _write(db.table("stock_warehouses").update({"name": body.name}).eq("company_id", company_id).eq("id", str(warehouse_id)), company_id)
    _audit(db, user, "warehouse_renamed", {"warehouse_id": str(warehouse_id)})
    return {"saved": True}


@router.get("/products/quickbooks")
async def products_from_quickbooks(user: dict = Depends(leader), db=Depends(get_db), adapter=Depends(get_adapter)):
    """QuickBooks inventory products not set up yet. A preview; nothing is saved."""
    known = _read(db, "stock_skus", "company_id,sku,qb_item_id", user["company_id"], "sku")
    skus, linked = {p["sku"].casefold() for p in known}, {str(p["qb_item_id"]) for p in known if p.get("qb_item_id")}
    try:
        items = await adapter.get_inventory_qb()
    except Exception:
        log.warning("QuickBooks products unavailable")
        raise HTTPException(status_code=503, detail="QuickBooks could not be read") from None
    new, no_code, seen = [], 0, set(skus)
    for item in items:
        sku, name = " ".join(str(item.sku or "").split()), " ".join(str(item.name or "").split())
        if str(item.qb_id) in linked or (sku and sku.casefold() in skus):
            continue
        if not sku or not name or len(sku) > 120 or sku.casefold() in seen:
            no_code += 1
            continue
        seen.add(sku.casefold())
        new.append({"sku": sku, "product_name": name[:200], "base_unit": "case", "qb_item_id": str(item.qb_id)})
    return {"products": new[:2000], "left_out": no_code, "more": max(0, len(new) - 2000)}


@router.post("/products", status_code=201)
def save_products(body: ProductsIn, user: dict = Depends(leader), db=Depends(get_db)):
    """Add stock products, or correct a name. The counting unit never changes once a product exists."""
    company_id = user["company_id"]
    known = {p["sku"].casefold(): p for p in _read(db, "stock_skus", "company_id,sku,base_unit,qb_item_id", company_id, "sku")}
    rows: dict[str, dict] = {}
    for product in body.products:
        key, old = product.sku.casefold(), known.get(product.sku.casefold())
        if key in rows:
            raise HTTPException(status_code=422, detail=f"{product.sku} is in the list twice")
        if old and old["base_unit"] != product.base_unit:
            raise HTTPException(status_code=409, detail=f"{old['sku']} is already counted by the {old['base_unit']}. Add a new code to count it another way")
        rows[key] = {"company_id": company_id, "sku": old["sku"] if old else product.sku, "product_name": product.product_name,
                     "base_unit": product.base_unit, "qb_item_id": product.qb_item_id or (old or {}).get("qb_item_id")}
    saved = _write(db.table("stock_skus").upsert(list(rows.values()), on_conflict="company_id,sku"), company_id)
    _audit(db, user, "stock_products_saved", {"count": len(saved)})
    return {"saved": len(saved)}


@router.get("/customers")
async def customers(user: dict = Depends(leader), adapter=Depends(get_adapter)):
    """Every QuickBooks customer, by name. Names and states only."""
    try:
        found = await adapter.get_all_customers()
    except Exception:
        log.warning("QuickBooks customers unavailable")
        raise HTTPException(status_code=503, detail="QuickBooks customers could not be read") from None
    out = []
    for row in found:
        get = row.get if isinstance(row, dict) else lambda k, r=row: getattr(r, k, None)
        if get("qb_id") or get("id"):
            out.append({"id": str(get("qb_id") or get("id")), "name": str(get("name") or ""), "state": get("state") or None})
    return {"customers": sorted(out, key=lambda c: c["name"].casefold())}


@router.get("/customer-channels")
def customer_channels(user: dict = Depends(leader), db=Depends(get_db)):
    rows = _read(db, "customer_channel_assignments", "company_id,customer_id,channel", user["company_id"], "customer_id")
    return {"channels": {r["customer_id"]: r["channel"] for r in rows if r.get("channel")}}
