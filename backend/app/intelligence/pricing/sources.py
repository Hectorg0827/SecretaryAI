"""Tenant-scoped reads for pricing integrity, cost creep and the price builder.

Lives outside app.api so Celery workers (tasks.pricing_health) can import it
without initializing the eagerly-mounted insight routes (circular import).

Every query filters by the authenticated company id (the service-role client
bypasses RLS) and reads ALL pages or fails: a partial price book or cost
history must never look complete. Callers turn ``PricingSourceUnavailable``
into HTTP 503 (API) or a failed run (scheduler).
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

from app.intelligence.pricing.integrity import (
    BookPrice, CatalogItem, IntegrityResult, IntegritySettings, SpecialPrice,
    book_price_from_row, check_pricing_integrity, special_from_row, to_decimal,
)
from app.intelligence.pricing.price_builder import StateInputs, state_inputs_from_row

log = logging.getLogger(__name__)

PAGE = 1000
MAX_ROWS = 20000


class PricingSourceUnavailable(RuntimeError):
    """A pricing source could not be read completely."""


def read_all(db, table: str, columns: str, company_id: str, *, filters=(), order: str = "") -> list[dict]:
    if not company_id:
        raise PricingSourceUnavailable("Tenant missing")
    rows: list[dict] = []
    offset = 0
    while True:
        try:
            query = db.table(table).select(columns).eq("company_id", company_id)
            for op, column, value in filters:
                query = getattr(query, op)(column, value)
            if order:
                query = query.order(order)
            page = query.range(offset, offset + PAGE - 1).execute().data
        except Exception as exc:
            log.warning("Pricing source read failed")
            raise PricingSourceUnavailable(f"{table} unavailable") from exc
        if not isinstance(page, list) or any(not isinstance(r, dict) for r in page):
            raise PricingSourceUnavailable(f"{table} returned an invalid page")
        for row in page:
            if "company_id" in row and str(row["company_id"]) != str(company_id):
                raise PricingSourceUnavailable(f"{table} returned another tenant's row")
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        offset += PAGE
        if offset >= MAX_ROWS:
            raise PricingSourceUnavailable(f"{table} exceeds the supported size")


def read_settings(db, company_id: str) -> tuple[IntegritySettings, Optional[dict]]:
    rows = read_all(db, "pricing_integrity_settings",
                    "company_id,invoice_quantity_unit,invoice_currency,under_price_tolerance_pct,"
                    "stale_deal_days,default_market_code,default_channel,updated_at", company_id)
    if not rows:
        return IntegritySettings(), None
    row = rows[0]
    tolerance = to_decimal(row.get("under_price_tolerance_pct"))
    try:
        stale = int(row.get("stale_deal_days") or 180)
    except (TypeError, ValueError):
        stale = 180
    return IntegritySettings(
        invoice_quantity_unit=row.get("invoice_quantity_unit"),
        invoice_currency=row.get("invoice_currency"),
        under_price_tolerance_pct=tolerance if tolerance is not None and tolerance >= 0 else Decimal("0.5"),
        stale_deal_days=stale,
        default_market_code=str(row.get("default_market_code") or ""),
        default_channel=str(row.get("default_channel") or ""),
    ), row


def read_price_book(db, company_id: str) -> list[BookPrice]:
    rows = read_all(db, "pricing_price_book",
                    "id,company_id,sku,package_label,market_code,channel,customer_ref,currency,"
                    "list_price_per_case,effective_from,effective_to,revision,status",
                    company_id, filters=(("eq", "status", "approved"),), order="id")
    return [p for p in (book_price_from_row(r) for r in rows) if p is not None]


SPECIAL_FIELDS = ("id,company_id,customer_ref,customer_name,sku,currency,special_price_per_case,starts_on,"
                  "ends_on,sales_rep,reason,evidence_ref,status,created_at,ended_at")


def read_special_rows(db, company_id: str) -> list[dict]:
    return read_all(db, "pricing_special_prices", SPECIAL_FIELDS, company_id, order="id")


def read_specials(db, company_id: str) -> list[SpecialPrice]:
    return [s for s in (special_from_row(r) for r in read_special_rows(db, company_id)) if s is not None]


def read_sku_profiles(db, company_id: str) -> tuple[dict[str, int], dict[str, Decimal], list[dict]]:
    rows = read_all(db, "pricing_sku_profiles",
                    "company_id,sku,bottles_per_case,bottle_size_ml,annual_volume_cases,updated_at",
                    company_id, order="sku")
    packs: dict[str, int] = {}
    volumes: dict[str, Decimal] = {}
    for row in rows:
        sku = str(row.get("sku") or "")
        pack = row.get("bottles_per_case")
        if isinstance(pack, int) and pack > 0:
            packs[sku] = pack
        volume = to_decimal(row.get("annual_volume_cases"))
        if volume is not None and volume >= 0:
            volumes[sku] = volume
    return packs, volumes, rows


def read_state_inputs(db, company_id: str) -> tuple[dict[str, StateInputs], list[dict]]:
    rows = read_all(db, "pricing_state_inputs",
                    "company_id,state_code,importer_margin_pct,state_excise_per_case,wholesaler_markup_pct,"
                    "retailer_markup_pct,sales_tax_pct,source_note,updated_at", company_id, order="state_code")
    parsed = {}
    for row in rows:
        item = state_inputs_from_row(row)
        if item is not None:
            parsed[item.state_code] = item
    return parsed, rows


def read_cost_records(db, company_id: str) -> tuple[list[dict], list[dict]]:
    snapshots = read_all(db, "pricing_cost_snapshots",
                         "id,company_id,sku,shipment_ref,currency,accepted_cases,cost_as_of,"
                         "evidence_status,created_at", company_id, order="id")
    lines = read_all(db, "pricing_cost_lines",
                     "company_id,cost_snapshot_id,expense_line_ref,component,cost_per_case",
                     company_id, order="expense_line_ref")
    return snapshots, lines


def read_logistics_cost_events(db, company_id: str) -> list[dict]:
    """Raw ledger rows; read regardless of the Logistics module switch."""
    return read_all(db, "logistics_events",
                    "company_id,shipment_id,kind,source,occurred_at,source_ref,payload,recorded_at,event_id",
                    company_id, filters=(("in_", "kind", ["cost", "shipment_created", "shipment_updated"]),),
                    order="event_id")


def read_brand_overrides(db, company_id: str) -> dict[str, str]:
    """item_id -> brand; brand labels are optional, so a failure only drops them."""
    try:
        rows = db.table("product_brand_overrides").select("item_id,brand").eq("company_id", company_id).execute().data
    except Exception:
        log.warning("Brand overrides unavailable for pricing integrity")
        return {}
    if not isinstance(rows, list):
        return {}
    return {str(r["item_id"]): str(r.get("brand") or "") for r in rows if isinstance(r, dict) and r.get("item_id")}


def build_catalog(inventory: list, brands: dict[str, str]) -> dict[str, CatalogItem]:
    catalog: dict[str, CatalogItem] = {}
    for row in inventory or []:
        get = row.get if isinstance(row, dict) else (lambda k, d=None, r=row: getattr(r, k, d))
        item_id = str(get("qb_id") or "").strip()
        if not item_id or item_id in catalog:
            continue
        catalog[item_id] = CatalogItem(
            item_id=item_id, sku=str(get("sku") or "").strip(),
            name=str(get("product_name") or get("name") or "").strip(),
            brand=brands.get(item_id) or str(get("brand") or "").strip(),
        )
    return catalog


async def run_integrity(adapter, db, company_id: str, *, days: int, today: date,
                        period_start: Optional[date] = None) -> IntegrityResult:
    """Read everything for one tenant and run the pure integrity check."""
    settings, _ = read_settings(db, company_id)
    book = read_price_book(db, company_id)
    specials = read_specials(db, company_id)
    packs, _volumes, _rows = read_sku_profiles(db, company_id)
    inventory = await adapter.get_inventory_merged()
    invoices = await adapter.get_orders_last_n_days(days)
    if not isinstance(inventory, list) or not isinstance(invoices, list):
        raise PricingSourceUnavailable("QuickBooks data unavailable")
    catalog = build_catalog(inventory, read_brand_overrides(db, company_id))
    return check_pricing_integrity(
        invoices=invoices, catalog=catalog, price_book=book, specials=specials, settings=settings,
        bottles_per_case=packs, today=today,
        period_start=period_start or today - timedelta(days=days), period_end=today,
    )


def can_edit_pricing_inputs(user: dict) -> bool:
    return user.get("role") in {"owner", "manager"}


def utc_today() -> date:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date()


def as_str(value: Any) -> Optional[str]:
    return None if value is None else str(value)
