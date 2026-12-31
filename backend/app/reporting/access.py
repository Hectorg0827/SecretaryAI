"""Who may open which report.

The owner chooses, person by person. Owners can open everything; everyone else
starts with nothing. A sales rep only ever sees the customers assigned to them.
A choice holds until the owner changes it or the person gets another job.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.auth.rbac import ROLE_PERMISSIONS

REP = "sales_rep"


@dataclass(frozen=True)
class Report:
    groups: tuple[str, ...]        # what one row can stand for
    columns: tuple[str, ...]       # what can be shown beside it
    dated: bool = False            # needs a period; the others are "as of now"
    money: bool = False            # needs a currency
    # Company-wide costs, suppliers and margins are never offered to sales reps.
    for_reps: bool = False


_AGES = ("not_due", "days_1_30", "days_31_60", "days_61_90", "days_91_plus", "no_due_date")
REPORTS: dict[str, Report] = {
    "sales": Report(("customer", "product", "brand", "rep"),
                    ("net_sales", "prior_sales", "change", "change_pct", "orders", "prior_orders"),
                    dated=True, money=True, for_reps=True),
    "receivables": Report(("customer",), ("open_balance", *_AGES), money=True, for_reps=True),
    "payables": Report(("supplier",), ("open_balance", *_AGES), money=True),
    "profit": Report(("customer", "product", "brand", "rep"),
                     ("product_sales", "sales_with_cost", "cost", "profit", "margin_pct", "lines_without_cost"),
                     dated=True, money=True),
    "stock": Report(("item",), ("sku", "on_hand", "reorder_point", "reorder_status"), for_reps=True),
    "stock_movement": Report(("item",), ("sku", "brand", "on_hand", "sold_30_days", "days_left", "reorder_status")),
    "stock_value": Report(("item", "brand", "supplier"),
                          ("stock_value", "items_without_value", "on_hand", "unit_cost", "sku"), money=True),
}
# Adding up quantities of different products, or unit costs, means nothing.
ONE_ITEM_ONLY = frozenset({"on_hand", "unit_cost", "sku"})


class AccessDenied(Exception):
    pass


@dataclass(frozen=True)
class Access:
    report: str
    # None = the whole company. Otherwise only these QuickBooks customers.
    customers: frozenset[str] | None = None

    def groups(self) -> tuple[str, ...]:
        groups = REPORTS[self.report].groups
        return groups if self.customers is None else tuple(g for g in groups if g != "rep")

    def sees(self, customer_id: str) -> bool:
        return self.customers is None or customer_id in self.customers


def can_have(role: str) -> tuple[str, ...]:
    """The reports an owner may give someone with this job."""
    if role not in ROLE_PERMISSIONS:
        return ()
    return tuple(k for k, r in REPORTS.items() if r.for_reps or role != REP)


def _data(result) -> list[dict]:
    rows = getattr(result, "data", None)
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise RuntimeError("Report access could not be read")
    return rows


def load(db, user: dict) -> dict[str, Access]:
    """Every report this person may open now. Raises when that cannot be read.

    ``user`` must already have passed the live role check.
    """
    company_id, user_id, role = str(user["company_id"]), str(user["sub"]), user["role"]
    if role == "owner":
        return {key: Access(key) for key in REPORTS}
    rows = _data(db.table("report_access").select("company_id,user_id,report,role")
                 .eq("company_id", company_id).eq("user_id", user_id).limit(50).execute())
    allowed = can_have(role)
    given = {r["report"] for r in rows
             if str(r.get("company_id")) == company_id and str(r.get("user_id")) == user_id
             and r.get("role") == role and r.get("report") in allowed}
    customers = None
    if role == REP and given:
        customers = frozenset(
            str(r["qb_customer_id"]) for r in _data(
                db.table("accounts").select("qb_customer_id,assigned_rep_id").eq("company_id", company_id)
                .eq("assigned_rep_id", user_id).execute())
            if r.get("qb_customer_id") and str(r.get("assigned_rep_id")) == user_id)
    return {key: Access(key, customers if key != "stock" else None) for key in REPORTS if key in given}


def one(db, user: dict, report: str) -> Access:
    found = load(db, user).get(report)
    if found is None:
        raise AccessDenied()
    return found
