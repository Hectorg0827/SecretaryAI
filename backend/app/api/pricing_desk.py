"""Pricing Desk: products, confirmed rates, price approvals, published-price
checks and QuickBooks product sync.

Handlers that notify people are plain ``def`` so they run in a worker thread
(the alert dispatcher starts its own event loop).
"""
from __future__ import annotations

import csv
import io
import logging
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from app.api._desk_access import LEADERS, POSTERS, PRICING, SEES_COSTS, VIEWERS, desk_user
from app.api.deps import get_adapter, get_db
from app.intelligence.pricing import product_import as imp
from app.intelligence.pricing.fob import calculate_landed, missing_card_fields
from app.intelligence.pricing.rate_library import AS_OF, COUNTRY_NAMES, EU
from app.pricing_desk import published, quickbooks_sync, store, workflow
from app.pricing_desk.notify import tell

log = logging.getLogger(__name__)
router = APIRouter()

MONEY = r"^[0-9]{1,9}(?:\.[0-9]{1,6})?$"
PRICE = r"^[0-9]{1,9}(?:\.[0-9]{1,2})?$"
STATE = r"^[A-Z]{2}$"
Money = Annotated[str, Field(pattern=MONEY)]
TaxClass = Literal["still_wine", "sparkling_wine", "carbonated_wine", "cider", "beer", "spirits", "non_alcoholic"]


def guard(call, *args, **kwargs):
    """Turn known problems into clear answers; never a silent success."""
    try:
        return call(*args, **kwargs)
    except (workflow.WorkflowError, quickbooks_sync.ProductSyncError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except store.StoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except store.PricingSourceUnavailable as exc:
        raise HTTPException(status_code=503, detail="Pricing data is unavailable; nothing was changed") from exc


class CardFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    brand: Optional[str] = Field(None, max_length=80)
    supplier_ref: Optional[str] = Field(None, max_length=120)
    tax_class: Optional[TaxClass] = None
    abv_pct: Optional[str] = Field(None, pattern=r"^[0-9]{1,3}(?:\.[0-9]{1,3})?$")
    bottle_ml: Optional[str] = Field(None, pattern=r"^[0-9]{1,6}(?:\.[0-9]{1,3})?$")
    bottles_per_case: Optional[int] = Field(None, ge=1, le=1000)
    origin_country: Optional[str] = Field(None, pattern=STATE)
    trade_agreement: Optional[bool] = None
    fob_per_case: Optional[Money] = None
    freight_per_case: Optional[Money] = None
    other_cost_per_case: Optional[Money] = None
    shipment_cases: Optional[Annotated[str, Field(pattern=r"^[0-9]{1,9}(?:\.[0-9]{1,3})?$")]] = None
    sell_price_per_case: Optional[Money] = None
    qb_unit: Optional[Literal["case", "bottle"]] = None


class CardInput(CardFields):
    sku: str = Field(min_length=1, max_length=120)


class BulkEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skus: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(min_length=1, max_length=5000)
    set: CardFields


class ImportRow(CardFields):
    sku: str = Field(min_length=1, max_length=120)
    qb_item_id: Optional[str] = Field(None, max_length=64)


class ImportSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[ImportRow] = Field(min_length=1, max_length=imp.MAX_ROWS)


class PasteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2_000_000)


def _plain(value: Any) -> Optional[str]:
    """12.500000 -> "12.5": what a person would type."""
    return None if value is None else f"{Decimal(str(value)).normalize():f}"


_CARD_NUMBERS = ("abv_pct", "bottle_ml", "fob_per_case", "freight_per_case", "other_cost_per_case", "shipment_cases", "sell_price_per_case")


def _clean_card(values: dict) -> dict:
    """Zero is not a FOB price or a selling price; leave those blank."""
    for name in ("fob_per_case", "sell_price_per_case", "bottle_ml", "shipment_cases"):
        if values.get(name) is not None and Decimal(values[name]) <= 0:
            values[name] = None
    if values.get("abv_pct") is not None and Decimal(values["abv_pct"]) > 100:
        raise HTTPException(status_code=422, detail="Alcohol % cannot be above 100")
    return values


def _protect_price(db, company_id: str, old: Optional[dict], values: dict) -> None:
    """A product with an approved price only changes through an approval."""
    if values.get("sell_price_per_case") is None or old is None:
        return
    if old.get("sell_price_per_case") is not None and Decimal(str(old["sell_price_per_case"])) == Decimal(values["sell_price_per_case"]):
        return
    if any(r["sku"] == old["sku"] for r in store.read_book(db, company_id)):
        raise HTTPException(status_code=409, detail="This product has an approved price. Propose a new price instead, so it can be approved")


# ─── Products ────────────────────────────────────────────────────────────────

@router.get("/products")
def list_products(
    state: str = Query("NY", pattern=STATE),
    user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db),
):
    company_id = user["company_id"]
    cards = guard(store.read_cards, db, company_id)
    settings = guard(store.read_settings, db, company_id)
    resolver = store.resolver(guard(store.read_rules, db, company_id), company_id)
    book = guard(store.read_book, db, company_id)
    approved = quickbooks_sync.approved_prices(book, market=state, on=workflow.today())
    has_book = {r["sku"] for r in book}
    sees_costs = user["role"] in SEES_COSTS
    rows, needed = [], {}
    for card in cards:
        cost = calculate_landed(card, resolver, state=state, on_date=workflow.today(), defaults=settings)
        for item in cost["rates_needed"]:
            needed.setdefault((item["rule_key"], item["jurisdiction"], item["category"]), {**item, "products": 0})["products"] += 1
        price = approved.get(card["sku"]) or quickbooks_sync.money(card.get("sell_price_per_case"))
        total = cost["total_per_case"]
        margin = None
        if price and total:
            margin = str((100 * (Decimal(price) - Decimal(total)) / Decimal(price)).quantize(Decimal("0.1")))
        row = {k: v for k, v in card.items() if k not in ("company_id", "qb_last_synced")}
        row.update({name: _plain(row[name]) for name in _CARD_NUMBERS})
        row.update(missing=cost["missing_details"], price=price, price_approved=card["sku"] in approved, has_approved_price=card["sku"] in has_book)
        if sees_costs:
            row.update(cost=cost, margin_pct=margin)
        else:
            for name in ("fob_per_case", "freight_per_case", "other_cost_per_case"):
                row.pop(name, None)
        rows.append(row)
    return {"products": rows, "state": state, "rates_needed": sorted(needed.values(), key=lambda n: -n["products"]),
            "can_edit": user["role"] in PRICING, "sees_costs": sees_costs}


@router.put("/products")
def save_product(body: CardInput, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    """Add or change one product. Fields left out keep their saved value."""
    company_id = user["company_id"]
    values = _clean_card(body.model_dump(exclude_unset=True))
    old = next((c for c in guard(store.read_cards, db, company_id, include_archived=True) if c["sku"] == body.sku), None)
    if old is None and not values.get("name"):
        raise HTTPException(status_code=422, detail="Enter the product name")
    if "name" in values and not values["name"]:
        raise HTTPException(status_code=422, detail="Enter the product name")
    _protect_price(db, company_id, old, values)
    saved = guard(store.upsert_card, db, company_id, user["sub"], {
        **({"name": old["name"]} if old else {}), **{k: v for k, v in values.items() if not (k in ("brand", "supplier_ref") and v is None)},
        "archived_at": None, **({"qb_sync_state": "to_quickbooks"} if old and old.get("qb_item_id") else {})})
    store.audit(db, company_id, "product_card_saved", user["sub"], {"sku": body.sku, "new": old is None})
    return {"saved": True, "sku": saved["sku"], "new": old is None, "missing": missing_card_fields({**(old or {}), **values})}


@router.post("/products/bulk-edit")
def bulk_edit(body: BulkEdit, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    """Set the same details on many products at once."""
    company_id = user["company_id"]
    values = _clean_card({k: v for k, v in body.set.model_dump(exclude_unset=True).items() if v is not None})
    if not values or "name" in values or "sell_price_per_case" in values:
        raise HTTPException(status_code=422, detail="Choose details to set. Names and prices are changed one product at a time")
    saved = {c["sku"] for c in guard(store.read_cards, db, company_id)}
    chosen = [s for s in dict.fromkeys(body.skus) if s in saved]
    if not chosen:
        raise HTTPException(status_code=404, detail="None of these products were found")
    for start in range(0, len(chosen), 200):
        guard(store.write, db.table("pricing_product_cards").update({**values, "updated_by": user["sub"], "updated_at": store.now_iso()})
              .eq("company_id", company_id).in_("sku", chosen[start:start + 200]), "Products")
    store.audit(db, company_id, "product_cards_bulk_edited", user["sub"], {"count": len(chosen), "fields": sorted(values)})
    return {"changed": len(chosen)}


class ArchiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=120)


@router.post("/products/archive")
def archive_product(body: ArchiveInput, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    """Hide a product. Its price history stays, and QuickBooks is not touched."""
    guard(store.update_card, db, user["company_id"], body.sku, {"archived_at": store.now_iso(), "updated_by": user["sub"]})
    store.audit(db, user["company_id"], "product_card_archived", user["sub"], {"sku": body.sku})
    return {"archived": True}


# ─── Bulk import ─────────────────────────────────────────────────────────────

def _preview(db, company_id: str, rows: list[dict], columns: dict) -> dict:
    existing = {c["sku"]: c for c in guard(store.read_cards, db, company_id, include_archived=True)}
    return {**imp.preview(rows, existing), "columns": columns}


def _table_preview(db, company_id: str, read) -> dict:
    try:
        rows, columns = imp.rows_from_table(read())
    except imp.ImportFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _preview(db, company_id, rows, columns)


async def _upload(file: UploadFile) -> bytes:
    data = await file.read(imp.MAX_BYTES + 1)
    if len(data) > imp.MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 10 MB")
    return data


@router.post("/products/import/file")
async def import_file(file: UploadFile = File(...), user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    """Read an Excel or CSV file and show what would change. Saves nothing."""
    data = await _upload(file)
    return await run_in_threadpool(_table_preview, db, user["company_id"], lambda: imp.read_table(data, file.filename or ""))


@router.post("/products/import/text")
def import_text(body: PasteInput, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    """The same preview for cells pasted from a spreadsheet."""
    return _table_preview(db, user["company_id"], lambda: imp.read_text(body.text))


@router.post("/products/import/quickbooks")
async def import_quickbooks(user: dict = Depends(desk_user(PRICING)), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Preview products read from QuickBooks. Saves nothing."""
    try:
        items = await adapter.get_product_items()
    except Exception as exc:
        log.warning("QuickBooks products unavailable")
        raise HTTPException(status_code=503, detail="QuickBooks could not be read. Check the connection and try again") from exc
    rows = [{"sku": i.get("sku") or i["name"], "name": i["name"], "brand": i.get("brand"), "unit_cost": i.get("cost"),
             "sell_price_per_case": i.get("price"), "qb_item_id": i["id"]} for i in items if i.get("active", True)]
    return await run_in_threadpool(_preview, db, user["company_id"], rows, {"name": "QuickBooks product name", "sku": "QuickBooks SKU",
                                                                            "unit_cost": "QuickBooks cost", "sell_price_per_case": "QuickBooks sales price"})


@router.post("/products/import/save")
def import_save(body: ImportSave, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    """Save the rows a person accepted from a preview."""
    company_id = user["company_id"]
    existing = {c["sku"]: c for c in guard(store.read_cards, db, company_id, include_archived=True)}
    has_book = {r["sku"] for r in guard(store.read_book, db, company_id)}
    linked = {c["qb_item_id"] for c in existing.values() if c.get("qb_item_id")}
    now, rows, kept = store.now_iso(), [], []
    for item in body.rows:
        values = _clean_card({k: v for k, v in item.model_dump(exclude_unset=True).items() if v is not None})
        old = existing.get(item.sku)
        if item.sku in has_book and values.pop("sell_price_per_case", None):
            kept.append(item.sku)  # an approved price is never replaced by an import
        if values.get("qb_item_id") and (values["qb_item_id"] in linked or old and old.get("qb_item_id")):
            values.pop("qb_item_id")
        # One statement needs the same columns on every row: start from the saved card.
        base = {k: (old or {}).get(k) for k in (*imp.CARD_KEYS, "qb_item_id")}
        row = {**base, **{k: v for k, v in values.items() if k in base}, "sku": item.sku}
        if values.get("qb_item_id"):
            # Remember what QuickBooks held, so the first sync can tell which side changed.
            row.update(qb_last_synced={"name": item.name or item.sku, "sku": item.sku, "price": quickbooks_sync.money(item.sell_price_per_case)},
                       qb_synced_at=now, qb_sync_state="in_sync")
        else:
            row.update({k: (old or {}).get(k) for k in ("qb_last_synced", "qb_synced_at")}, qb_sync_state=(old or {}).get("qb_sync_state") or "not_linked")
        row.update(name=row["name"] or item.sku, brand=row["brand"] or "", supplier_ref=row["supplier_ref"] or "", company_id=company_id,
                   archived_at=None, updated_by=user["sub"], updated_at=now)
        rows.append(row)
    if len({r["sku"] for r in rows}) != len(rows):
        raise HTTPException(status_code=422, detail="The same product is in the list twice")
    for start in range(0, len(rows), 200):
        batch = rows[start:start + 200]
        saved = guard(store.write, db.table("pricing_product_cards").upsert(batch, on_conflict="company_id,sku"), "Products")
        if len(saved) != len(batch):
            raise HTTPException(status_code=503, detail=f"Only the first {start} products were saved. Import the file again to finish")
    store.audit(db, company_id, "product_cards_imported", user["sub"], {"count": len(rows)})
    return {"saved": len(rows), "kept_approved_price": kept}


@router.get("/products/template")
def template(user: dict = Depends(desk_user(PRICING))):
    """An empty list to fill in, for people who are starting from scratch."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["SKU", "Product name", "Brand", "Supplier", "Type", "ABV %", "Bottle size", "Bottles per case", "Country of origin",
                     "FOB per case", "Freight per case", "Price per case"])
    writer.writerow(["EXAMPLE-1", "Example Red Wine", "Example", "Example Winery", "Wine", "13.5%", "750ml", "12", "Spain", "40.00", "3.00", "96.00"])
    return {"filename": "product-list-template.csv", "csv": out.getvalue()}


# ─── Settings and rates ──────────────────────────────────────────────────────

class SettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_freight_per_case: Optional[Money] = None
    default_other_per_case: Optional[Money] = None
    default_shipment_cases: Optional[Annotated[str, Field(pattern=r"^[1-9][0-9]{0,8}$")]] = None
    target_margin_pct: Optional[Annotated[str, Field(pattern=r"^[0-9]{1,2}(?:\.[0-9]{1,4})?$")]] = None
    posting_states: list[Annotated[str, Field(pattern=STATE)]] = Field(default_factory=lambda: ["NY"], max_length=51)
    ny_posting_type: Literal["retail", "wholesale"] = "retail"
    quickbooks_sync: bool = False


@router.get("/settings")
def get_desk_settings(user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    values = guard(store.read_settings, db, user["company_id"])
    allowed, why = quickbooks_sync.writes_allowed(db, user["company_id"], {**values, "quickbooks_sync": True})
    if user["role"] not in SEES_COSTS:
        values = {k: v for k, v in values.items() if k in ("posting_states", "ny_posting_type", "quickbooks_sync")}
    values = {k: _plain(v) if k.startswith("default_") or k == "target_margin_pct" else v for k, v in values.items()}
    return {"settings": values, "can_edit": user["role"] in LEADERS, "quickbooks_writing_available": allowed, "quickbooks_writing_note": why,
            "countries": [{"code": c, "name": n} for c, n in sorted(COUNTRY_NAMES.items(), key=lambda x: x[1])] + [{"code": c, "name": f"{c} (European Union)"} for c in sorted(EU)]}


@router.put("/settings")
def put_desk_settings(body: SettingsInput, user: dict = Depends(desk_user(LEADERS)), db=Depends(get_db)):
    guard(store.write, db.table("pricing_desk_settings").upsert(
        {**body.model_dump(), "posting_states": sorted(set(body.posting_states)), "company_id": user["company_id"], "updated_by": user["sub"],
         "updated_at": store.now_iso()}, on_conflict="company_id"), "Settings")
    store.audit(db, user["company_id"], "pricing_desk_settings_saved", user["sub"], {"quickbooks_sync": body.quickbooks_sync})
    return {"saved": True}


@router.get("/rates")
def list_rates(user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    rates = workflow.suggested_status(guard(store.read_rules, db, user["company_id"]))
    return {"rates": rates, "read_on": AS_OF.isoformat(), "can_confirm": user["role"] in LEADERS}


class ConfirmRates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keys: list[Annotated[str, Field(max_length=200)]] = Field(min_length=1, max_length=200)
    checked_official_links: Literal[True]


@router.post("/rates/confirm")
def confirm_rates(body: ConfirmRates, user: dict = Depends(desk_user(LEADERS)), db=Depends(get_db)):
    return {"confirmed": guard(workflow.confirm_suggested, db, user["company_id"], user["sub"], body.keys)}


# ─── Prices ──────────────────────────────────────────────────────────────────

@router.get("/proposals")
def list_proposals(user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    company_id = user["company_id"]
    try:
        rows = (db.table(workflow.T_PROPOSALS).select("*").eq("company_id", company_id).order("created_at", desc=True).limit(500).execute().data) or []
        changes = {str(c["id"]): c["status"] for c in (db.table(workflow.T_CHANGES).select("id,company_id,status").eq("company_id", company_id)
                                                       .order("created_at", desc=True).limit(200).execute().data) or []}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Price proposals are unavailable") from exc
    names = {c["sku"]: c["name"] for c in guard(store.read_cards, db, company_id, include_archived=True)}
    out = []
    for row in rows:
        item = {k: v for k, v in row.items() if k != "company_id"}
        item.update(name=names.get(row["sku"], row["sku"]), mine=str(row.get("proposed_by")) == str(user["sub"]),
                    rate_confirmed=not row.get("rate_change_id") or changes.get(str(row["rate_change_id"])) != "needs_confirmation")
        item.update({name: quickbooks_sync.money(item.get(name)) for name in
                     ("current_price", "current_cost", "new_cost", "proposed_price", "approved_price", "posted_price")})
        if user["role"] not in SEES_COSTS:
            for name in ("current_cost", "new_cost", "cost_lines", "options"):
                item.pop(name, None)
        out.append(item)
    return {"proposals": out, "can_approve": user["role"] in PRICING, "can_post": user["role"] in POSTERS}


class ProposeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=120)
    market_code: str = Field(pattern=STATE)
    channel: Literal["distributor", "retail", "on_premise", "direct", "other"] = "retail"
    price: Optional[Annotated[str, Field(pattern=PRICE)]] = None
    wanted_from: date
    reason: str = Field("", max_length=600)


@router.post("/proposals", status_code=201)
def propose(body: ProposeInput, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    row = guard(workflow.propose_price, db, user["company_id"], user["sub"], sku=body.sku, market=body.market_code, channel=body.channel,
                price=Decimal(body.price) if body.price else None, wanted=body.wanted_from, reason=body.reason or "New price")
    return {"id": row["id"], "effective_from": row["effective_from"], "posting_due_on": row["posting_due_on"], "price": quickbooks_sync.money(row["proposed_price"])}


class ApproveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    price: Optional[Annotated[str, Field(pattern=PRICE)]] = None


@router.post("/proposals/{proposal_id}/approve")
def approve(proposal_id: UUID, body: ApproveInput, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    return guard(workflow.approve_price, db, user["company_id"], str(proposal_id), user["sub"], price=Decimal(body.price) if body.price else None)


class RejectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=600)


@router.post("/proposals/{proposal_id}/reject")
def reject(proposal_id: UUID, body: RejectInput, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db)):
    guard(workflow.reject_price, db, user["company_id"], str(proposal_id), user["sub"], body.reason)
    return {"rejected": True}


class PostedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    posted_price: Annotated[str, Field(pattern=PRICE)]
    reference: str = Field(min_length=2, max_length=300)


@router.post("/proposals/{proposal_id}/posted")
def posted(proposal_id: UUID, body: PostedInput, user: dict = Depends(desk_user(POSTERS)), db=Depends(get_db)):
    return guard(workflow.record_posting, db, user["company_id"], str(proposal_id), user["sub"], posted_price=Decimal(body.posted_price), reference=body.reference)


# ─── Published prices ────────────────────────────────────────────────────────

def _save_check(db, company_id: str, actor: Optional[str], *, source: str, label: str, market: str, month: date, make_rows) -> dict:
    cards = {c["sku"]: c for c in guard(store.read_cards, db, company_id, include_archived=True)}
    expected = published.expected_prices(guard(store.read_book, db, company_id), cards, market=market, month=month)
    if not expected:
        raise HTTPException(status_code=409, detail=f"There are no approved {market} prices for that month yet, so there is nothing to compare")
    return check_published(db, company_id, actor, source=source, label=label, market=market, month=month, expected=expected, rows=make_rows(expected))


def check_published(db, company_id: str, actor: Optional[str], *, source: str, label: str, market: str, month: date,
                    expected: list[dict], rows: list[dict]) -> dict:
    result = published.compare(expected, rows)
    summary = {**result["summary"], "market": market}
    guard(store.write, db.table("published_price_checks").insert({
        "company_id": company_id, "source": source, "source_label": label[:80], "price_month": month.isoformat(), "results": result["results"],
        "summary": summary, "checked_by": actor}), "Price check")
    wrong = summary["different"] + summary["missing"]
    if wrong:
        name = label or published.SOURCES[source]
        problems = sorted(f"{r['sku']}:{r['result']}:{r.get('published_price')}" for r in result["results"] if r["result"] in ("different", "missing"))
        import hashlib
        digest = hashlib.sha256("|".join(problems).encode()).hexdigest()[:16]
        tell(db, company_id, ("pricing", "compliance"), kind="published_price_mismatch", urgent=summary["different"] > 0,
             title=f"{name}: {wrong} price{'s' if wrong != 1 else ''} to fix",
             body=f"{summary['different']} different and {summary['missing']} missing compared with the approved {market} prices. Open the Pricing Desk.",
             key=f"published:{source}:{market}:{month.isoformat()}:{digest}")
    store.audit(db, company_id, "published_prices_checked", actor, {"source": source, "market": market, **{k: summary[k] for k in ("match", "different", "missing", "unclear")}})
    return {"source": source, "price_month": month.isoformat(), "results": result["results"], "summary": summary}


Source = Literal["sla_ny", "sevenfifty", "provi", "beverage_media", "other"]


def _published_rows(read) -> list[dict]:
    try:
        return imp.rows_from_table(read())[0]
    except imp.ImportFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/published")
def list_published(user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    try:
        rows = (db.table("published_price_checks").select("id,company_id,source,source_label,price_month,results,summary,created_at")
                .eq("company_id", user["company_id"]).order("created_at", desc=True).limit(20).execute().data) or []
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Price checks are unavailable") from exc
    return {"checks": [{k: v for k, v in r.items() if k != "company_id"} for r in rows], "sources": published.SOURCES}


@router.post("/published/file")
async def published_file(source: Source = Form(...), market: str = Form("NY", pattern=STATE), price_month: date = Form(...),
                         label: str = Form("", max_length=80), file: UploadFile = File(...),
                         user: dict = Depends(desk_user(POSTERS)), db=Depends(get_db)):
    data = await _upload(file)
    return await run_in_threadpool(lambda: _save_check(
        db, user["company_id"], user["sub"], source=source, label=label, market=market, month=price_month.replace(day=1),
        make_rows=lambda _: _published_rows(lambda: imp.read_table(data, file.filename or ""))))


class PublishedPaste(PasteInput):
    source: Source
    market: str = Field("NY", pattern=STATE)
    price_month: date
    label: str = Field("", max_length=80)


@router.post("/published/text")
def published_text(body: PublishedPaste, user: dict = Depends(desk_user(POSTERS)), db=Depends(get_db)):
    return _save_check(db, user["company_id"], user["sub"], source=body.source, label=body.label, market=body.market,
                       month=body.price_month.replace(day=1), make_rows=lambda _: _published_rows(lambda: imp.read_text(body.text)))


@router.post("/published/quickbooks")
async def published_quickbooks(user: dict = Depends(desk_user(POSTERS)), db=Depends(get_db), adapter=Depends(get_adapter)):
    try:
        items = await adapter.get_product_items()
    except Exception as exc:
        log.warning("QuickBooks prices unavailable")
        raise HTTPException(status_code=503, detail="QuickBooks could not be read. Check the connection and try again") from exc
    settings = await run_in_threadpool(guard, store.read_settings, db, user["company_id"])
    return await run_in_threadpool(lambda: _save_check(
        db, user["company_id"], user["sub"], source="quickbooks", label="", market=(settings["posting_states"] or ["NY"])[0], month=workflow.today(),
        make_rows=lambda expected: published.quickbooks_rows(items, expected)))


# ─── QuickBooks sync ─────────────────────────────────────────────────────────

@router.post("/quickbooks/sync")
async def run_quickbooks_sync(user: dict = Depends(desk_user(PRICING)), db=Depends(get_db), adapter=Depends(get_adapter)):
    try:
        return await quickbooks_sync.sync(db, adapter, user["company_id"], user["sub"], on=workflow.today())
    except (store.StoreError, store.PricingSourceUnavailable) as exc:
        raise HTTPException(status_code=503, detail="The sync stopped before it finished. Run it again; nothing is entered twice") from exc
    except Exception as exc:
        log.warning("QuickBooks product sync failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="QuickBooks could not be read. Check the connection and try again") from exc


class SettleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=120)
    item_id: str = Field(min_length=1, max_length=64)
    keep: Literal["lion_bi", "quickbooks"]


@router.post("/quickbooks/settle")
async def settle(body: SettleInput, user: dict = Depends(desk_user(PRICING)), db=Depends(get_db), adapter=Depends(get_adapter)):
    """Pick a side for a product that changed in both places."""
    try:
        items = await adapter.get_product_items()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="QuickBooks could not be read. Check the connection and try again") from exc
    item = next((i for i in items if i["id"] == body.item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="That product was not found in QuickBooks")
    if body.keep == "quickbooks" and any(r["sku"] == body.sku for r in guard(store.read_book, db, user["company_id"])):
        raise HTTPException(status_code=409, detail="This product has an approved price. Propose the new price instead, so it can be approved")
    guard(quickbooks_sync.settle_conflict, db, user["company_id"], body.sku, body.keep, item)
    store.audit(db, user["company_id"], "quickbooks_conflict_settled", user["sub"], {"sku": body.sku, "keep": body.keep})
    return {"settled": True}


class TradeReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str = Field(min_length=2, max_length=2)
    category: Literal["beer", "wine", "spirits", "non_alcoholic", "hemp_thc"]
    kind: Literal["gift", "discount", "promotion"]
    value_usd: str = Field(min_length=1, max_length=30)


@router.post("/trade-review")
def review_trade(body: TradeReviewInput, user: dict = Depends(desk_user(VIEWERS)), db=Depends(get_db)):
    """No pricing write or promotion execution. Check state and federal separately."""
    from app.intelligence.compliance.department import confirmed, market_access, rulebook, workflows
    from datetime import datetime, timezone
    state = body.state.upper()
    if state not in market_access.STATES:
        raise HTTPException(422, "Choose a valid state")
    company = user["company_id"]
    try:
        rules = confirmed.read_own_rules(db, company)
        def resolve(**kw):
            return rulebook.resolve([r for r in rules if r.jurisdiction_code == kw["jurisdiction_code"]],
                                    company_id=company, now=datetime.now(timezone.utc), **kw)
        return workflows.check_trade_practice(kind=body.kind, value_usd=body.value_usd,
                    jurisdictions=["US", "US-" + state], product_category=body.category, resolver=resolve)
    except (workflows.WorkflowError, rulebook.RulebookError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "Trade-practice evidence unavailable; review required") from exc
