"""Tenant-scoped reads and writes for the pricing desk.

Every query filters by the company id taken from the signed session (or the
company row in a worker). Reads return all pages or fail; a partial list never
looks complete.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from app.intelligence.compliance.department import rulebook
from app.intelligence.compliance.department.rulebook import Rule
from app.intelligence.pricing.sources import PricingSourceUnavailable, read_all

log = logging.getLogger(__name__)

CARD_COLUMNS = ("company_id,sku,name,brand,supplier_ref,tax_class,abv_pct,bottle_ml,bottles_per_case,origin_country,"
                "trade_agreement,fob_per_case,freight_per_case,other_cost_per_case,shipment_cases,sell_price_per_case,"
                "qb_item_id,qb_unit,qb_last_synced,qb_synced_at,qb_sync_state,qb_sync_note,archived_at,updated_at")
SETTING_FIELDS = ("default_freight_per_case", "default_other_per_case", "default_shipment_cases", "target_margin_pct",
                  "posting_states", "ny_posting_type", "quickbooks_sync")
RULE_COLUMNS = ("id,company_id,rule_key,rule_kind,jurisdiction_code,product_category,direction,title,value_decimal,"
                "value_unit,value_text,value_json,source_url,last_checked_at,checked_by,status,recheck_interval_days,"
                "effective_from,effective_to,version,supersedes_id,notes")
RATE_PREFIXES = ("duty.", "tariff.", "fee.", "excise_rate")
BOOK_COLUMNS = ("id,company_id,sku,package_label,market_code,channel,customer_ref,currency,list_price_per_case,"
                "effective_from,effective_to,revision,status")


class StoreError(RuntimeError):
    """A pricing-desk write was not confirmed."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_cards(db, company_id: str, *, include_archived: bool = False) -> list[dict]:
    rows = read_all(db, "pricing_product_cards", CARD_COLUMNS, company_id, order="sku")
    return rows if include_archived else [r for r in rows if not r.get("archived_at")]


def read_settings(db, company_id: str) -> dict:
    rows = read_all(db, "pricing_desk_settings", "company_id," + ",".join(SETTING_FIELDS), company_id)
    base: dict[str, Any] = {name: None for name in SETTING_FIELDS}
    base.update(posting_states=["NY"], ny_posting_type="retail", quickbooks_sync=False)
    if rows:
        base.update({k: rows[0].get(k) for k in SETTING_FIELDS if rows[0].get(k) is not None})
    return base


def read_book(db, company_id: str) -> list[dict]:
    return read_all(db, "pricing_price_book", BOOK_COLUMNS, company_id, filters=(("eq", "status", "approved"),), order="id")


def abv_band(value_json: Optional[dict]) -> tuple:
    return ((value_json or {}).get("abv_min_exclusive"), (value_json or {}).get("abv_max_inclusive"))


def same_rate(a: Rule, b: Rule) -> bool:
    return (a.rule_key, a.jurisdiction_code, a.product_category, a.direction, abv_band(a.value_json)) == (
        b.rule_key, b.jurisdiction_code, b.product_category, b.direction, abv_band(b.value_json))


def replaces(a: Rule, b: Rule) -> bool:
    """``a`` takes over from ``b``: it starts later, or on the same day and was confirmed later."""
    order = lambda r: (r.effective_from or date.min, r.version)  # noqa: E731
    return same_rate(a, b) and order(a) > order(b)


def read_rules(db, company_id: str, *, close_replaced: bool = True) -> list[Rule]:
    """The company's own rate rules. Shared seeds carry no confirmed value.

    ``close_replaced`` ends an older rate the day before its confirmed
    replacement starts (in memory: confirmed rows are never edited).
    """
    rows = read_all(db, "compliance_rulebook_rules", RULE_COLUMNS, company_id, order="id")
    rules = [Rule.from_row(r) for r in rows if str(r.get("rule_key") or "").startswith(RATE_PREFIXES)]
    if close_replaced:
        live = [r for r in rules if r.status == "verified"]
        for rule in live:
            starts = [r.effective_from for r in live if r.effective_from and replaces(r, rule)]
            if starts:
                end = min(starts) - timedelta(days=1)
                rule.effective_to = min(rule.effective_to, end) if rule.effective_to else end
    return rules


def resolver(rules: Iterable[Rule], company_id: str, *, now: Optional[datetime] = None):
    rules, now = list(rules), now or datetime.now(timezone.utc)
    return lambda **kw: rulebook.resolve(rules, company_id=company_id, now=now, **kw)


def write(query, what: str) -> list[dict]:
    try:
        rows = query.execute().data
    except Exception as exc:
        log.warning("Pricing desk write failed")
        raise StoreError(f"{what} could not be saved") from exc
    if not isinstance(rows, list) or not rows:
        raise StoreError(f"{what} could not be confirmed")
    return rows


def upsert_card(db, company_id: str, user_id: Optional[str], card: dict) -> dict:
    row = {**card, "company_id": company_id, "updated_by": user_id, "updated_at": now_iso()}
    saved = write(db.table("pricing_product_cards").upsert(row, on_conflict="company_id,sku"), "Product")[0]
    if str(saved.get("company_id")) != str(company_id):
        raise StoreError("Product save was not confirmed")
    return saved


def update_card(db, company_id: str, sku: str, values: dict) -> None:
    write(db.table("pricing_product_cards").update(values).eq("company_id", company_id).eq("sku", sku), "Product")


def verified_rule_row(rule: Rule, *, company_id: str, actor: str, source_url: str, value: str, unit: str,
                      value_json: dict, effective_from: Optional[str], note: str, version: int,
                      supersedes: Optional[str]) -> dict:
    """A person-confirmed rate row for the shared compliance rulebook."""
    row = rulebook.build_verified_version(
        rule, verifier_id=actor, source_url=source_url, now=datetime.now(timezone.utc), company_id=company_id,
        overrides={"value_decimal": value, "value_unit": unit, "value_json": value_json,
                   "effective_from": effective_from, "notes": note})
    row.update(version=version, supersedes_id=supersedes, created_by=actor)
    return row


def people(db, company_id: str, roles: Iterable[str]) -> list[str]:
    wanted = set(roles)
    rows = db.table("users").select("id,company_id,role,is_active").eq("company_id", company_id).eq("is_active", True).execute().data
    return [str(r["id"]) for r in rows or [] if r.get("is_active") is True and r.get("role") in wanted
            and str(r.get("company_id")) == str(company_id)]


def audit(db, company_id: str, event: str, actor: Optional[str], metadata: dict) -> None:
    try:
        from app.utils.audit import write_audit_event
        write_audit_event(db, company_id=company_id, event_type=event, actor_id=actor, capability="pricing_desk",
                          path_used="api", metadata=metadata)
    except Exception:
        log.warning("Pricing desk audit event unavailable")


__all__ = ["PricingSourceUnavailable", "StoreError"]
