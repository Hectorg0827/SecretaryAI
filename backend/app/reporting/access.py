"""Fail-closed, per-user QuickBooks read grants for Report Studio.

Only independently verified QBO grants provisioned by a trusted operator are
accepted. A company OAuth token or Lion BI role alone is never evidence.
No client endpoint can create or modify a source grant.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.auth.rbac import ROLE_PERMISSIONS

DATASETS = {
    "sales": {"permission": "view_financials", "scopes": {"company", "customers"},
              "fields": {"customer", "product", "brand", "rep", "net_sales", "prior_sales", "change", "orders", "prior_orders", "goal_target"}},
    "inventory": {"permission": "view_inventory", "scopes": {"company", "items"},
                  "fields": {"name", "sku", "quantity_on_hand", "reorder_point"}},
    "inventory_movement": {"permission": "view_inventory", "scopes": {"company", "items"},
                           "fields": {"name", "sku", "brand", "quantity_on_hand", "reorder_point", "billed_units_30d", "cover_days", "movement_status", "reorder_status"}},
    "inventory_valuation": {"permission": "view_financials", "scopes": {"company", "items"},
                            "fields": {"name", "sku", "brand", "supplier", "quantity_on_hand", "unit_purchase_cost", "estimated_stock_value", "uncosted_items"}},
    "receivables": {"permission": "view_financials", "scopes": {"company", "customers"},
                    "fields": {"customer", "open_invoice_balance", "not_due", "overdue_1_30", "overdue_31_60",
                               "overdue_61_90", "overdue_91_plus", "unaged"}},
    "payables": {"permission": "view_financials", "scopes": {"company", "vendors"},
                  "fields": {"vendor", "open_bill_balance", "not_due", "overdue_1_30", "overdue_31_60",
                             "overdue_61_90", "overdue_91_plus", "unaged"}},
    "profitability": {"permission": "view_financials", "scopes": {"company", "customers"},
                      "fields": {"customer", "product", "brand", "rep", "product_line_sales",
                                 "estimated_cost", "estimated_profit", "estimated_margin_pct", "uncosted_lines"}},
    "customers": {"permission": "view_customers", "scopes": {"company", "customers"},
                  "fields": {"name", "state"}},
}
MAX_GRANT_AGE = timedelta(hours=24)


class ReportAccessDenied(Exception):
    """Do not expose grant, scope or connection identifiers to clients."""


@dataclass(frozen=True)
class ReportGrant:
    id: str
    company_id: str
    user_id: str
    role: str
    dataset: str
    realm: str
    environment: str
    connected_at: datetime
    scope: str
    entity_ids: frozenset[str]
    fields: frozenset[str]
    currency: str | None
    verified_at: datetime
    expires_at: datetime
    evidence_ref: str
    verified_by: str

    def permits(self, fields: set[str]) -> bool:
        return bool(fields) and fields <= self.fields

    def permits_id(self, value: str) -> bool:
        return self.scope == "company" or value in self.entity_ids


def _time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ReportAccessDenied()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReportAccessDenied() from exc
    if dt.tzinfo is None:
        raise ReportAccessDenied()
    return dt.astimezone(timezone.utc)


def _strings(value: Any, maximum: int) -> frozenset[str]:
    if not isinstance(value, list) or len(value) > maximum:
        raise ReportAccessDenied()
    if any(not isinstance(v, str) or not v or len(v) > 180 for v in value):
        raise ReportAccessDenied()
    result = frozenset(value)
    if len(result) != len(value):
        raise ReportAccessDenied()
    return result


def validate_grant(user: dict, company: dict, row: dict, dataset: str, *, now: datetime, environment: str) -> ReportGrant:
    spec = DATASETS.get(dataset)
    company_id, user_id, role = user.get("company_id"), user.get("sub"), user.get("role")
    if (not spec or not all(isinstance(v, str) and v for v in (company_id, user_id, role))
            or spec["permission"] not in ROLE_PERMISSIONS.get(role, set())
            or company.get("id") != company_id or company.get("qb_type") != "online"
            or company.get("qb_connection_status") != "connected"
            or not isinstance(company.get("qbo_realm_id"), str) or not company["qbo_realm_id"]
            or row.get("company_id") != company_id or row.get("user_id") != user_id
            or row.get("lion_role") != role or row.get("dataset") != dataset
            or environment not in ("sandbox", "production") or row.get("provider_environment") != environment
            or row.get("provider") != "qbo" or row.get("provider_identity") != company["qbo_realm_id"]
            or row.get("revoked_at") is not None
            or row.get("scope") not in spec["scopes"]):
        raise ReportAccessDenied()
    connected, bound = _time(company.get("qbo_connected_at")), _time(row.get("connection_stamp"))
    verified, expires = _time(row.get("verified_at")), _time(row.get("expires_at"))
    if connected != bound or not connected <= verified <= now < expires or expires - verified > MAX_GRANT_AGE:
        raise ReportAccessDenied()
    fields, ids = _strings(row.get("fields"), 20), _strings(row.get("entity_ids"), 10000)
    if not fields or not fields <= spec["fields"]:
        raise ReportAccessDenied()
    if (row["scope"] == "company" and ids) or (row["scope"] != "company" and not ids):
        raise ReportAccessDenied()
    if not all(isinstance(row.get(k), str) and row[k].strip() for k in ("id", "evidence_ref", "verified_by")):
        raise ReportAccessDenied()
    # A grant for monetary reports attests verified two-decimal single-currency coverage.
    # Refuse multi-currency or uncertified reports rather than silently sum them.
    currency = row.get("currency")
    if dataset in ("sales", "receivables", "payables", "profitability", "inventory_valuation") and (row.get("single_currency_verified") is not True
            or not isinstance(currency, str) or len(currency) != 3 or not currency.isascii()
            or not currency.isalpha() or currency != currency.upper()):
        raise ReportAccessDenied()
    if dataset in ("profitability", "inventory_valuation") and row.get("cost_basis_verified") is not True:
        raise ReportAccessDenied()
    if dataset == "inventory_valuation" and "view_inventory" not in ROLE_PERMISSIONS.get(role, set()):
        raise ReportAccessDenied()
    if dataset == "inventory_movement" and row.get("stock_unit_basis_verified") is not True:
        raise ReportAccessDenied()
    return ReportGrant(row["id"], company_id, user_id, role, dataset,
                       company["qbo_realm_id"], environment, connected, row["scope"], ids, fields,
                       currency if dataset in ("sales", "receivables", "payables", "profitability", "inventory_valuation") else None, verified, expires,
                       row["evidence_ref"], row["verified_by"])


def _one(result) -> dict:
    rows = getattr(result, "data", None)
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ReportAccessDenied()
    return rows[0]


def load_grant(db, user: dict, dataset: str) -> ReportGrant:
    """No caching, no default privileges; lookup uses server session only."""
    cid, uid = user.get("company_id"), user.get("sub")
    if not cid or not uid:
        raise ReportAccessDenied()
    company = _one(db.table("companies").select(
        "id,qb_type,qb_connection_status,qbo_realm_id,qbo_connected_at"
    ).eq("id", cid).limit(2).execute())
    row = _one(db.table("report_source_grants").select(
        "id,company_id,user_id,lion_role,dataset,provider,provider_environment,provider_identity,connection_stamp,"
        "scope,entity_ids,fields,currency,single_currency_verified,cost_basis_verified,stock_unit_basis_verified,verified_at,expires_at,"
        "revoked_at,evidence_ref,verified_by"
    ).eq("company_id", cid).eq("user_id", uid).eq("dataset", dataset).limit(2).execute())
    from app.config import get_settings
    grant = validate_grant(user, company, row, dataset, now=datetime.now(timezone.utc),
                           environment=get_settings().intuit_environment)
    # A shared realm across tenants is an ambiguous source identity.
    unique = _one(db.table("companies").select("id").eq("qb_type", "online")
                  .eq("qbo_realm_id", grant.realm).limit(2).execute())
    if unique.get("id") != cid:
        raise ReportAccessDenied()
    return grant


def assert_unchanged(db, user: dict, before: ReportGrant) -> None:
    if load_grant(db, user, before.dataset) != before:
        raise ReportAccessDenied()
