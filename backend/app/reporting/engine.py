"""Allowlisted Report Studio execution; no SQL, raw facts, or arbitrary joins."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.reporting.access import DATASETS, ReportAccessDenied, ReportGrant
from app.intelligence.sales_report import validate_period

DIMENSIONS = {"customer", "product", "brand", "rep"}
METRICS = {"net_sales", "prior_sales", "change", "orders", "prior_orders"}
PROFIT_METRICS = {"product_line_sales", "estimated_cost", "estimated_profit", "estimated_margin_pct", "uncosted_lines"}
MAX_ROWS = 5000


class ReportDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: Literal["sales", "inventory", "customers", "receivables", "payables", "profitability", "inventory_movement", "inventory_valuation"]
    columns: list[str] = Field(min_length=1, max_length=8)
    group_by: str | None = None
    start: date | None = None
    end: date | None = None
    chart: Literal["table", "bar"] = "table"

    @model_validator(mode="after")
    def valid(self):
        if len(set(self.columns)) != len(self.columns) or not set(self.columns) <= DATASETS[self.dataset]["fields"]:
            raise ValueError("Invalid report columns")
        if self.dataset == "sales":
            if self.group_by not in DIMENSIONS or self.group_by not in self.columns or not set(self.columns) - {self.group_by} <= METRICS:
                raise ValueError("Select one sales dimension and one or more measures")
            if not set(self.columns) & METRICS or self.start is None or self.end is None:
                raise ValueError("Sales measures and dates required")
            validate_period(self.start, self.end, today=date.today())
        elif self.dataset == "profitability":
            if (self.group_by not in DIMENSIONS or self.group_by not in self.columns
                    or not set(self.columns) & PROFIT_METRICS
                    or not set(self.columns) - {self.group_by} <= PROFIT_METRICS
                    or self.start is None or self.end is None):
                raise ValueError("Select one profitability dimension, measures and dates")
            validate_period(self.start, self.end, today=date.today())
        elif self.dataset == "inventory_valuation":
            if self.group_by not in ("name", "brand", "supplier") or self.group_by not in self.columns or len(self.columns) < 2 or self.start is not None or self.end is not None:
                raise ValueError("Select a valuation group and measures")
            if self.group_by != "name" and not set(self.columns) - {self.group_by} <= {"estimated_stock_value", "uncosted_items"}:
                raise ValueError("Grouped valuation must not sum item quantities or unit costs")
        elif self.group_by is not None or self.start is not None or self.end is not None:
            raise ValueError("Snapshot datasets do not support a historical period or grouping")
        if self.dataset == "receivables" and ("customer" not in self.columns or len(self.columns) < 2):
            raise ValueError("Select customer and at least one open invoice measure")
        if self.dataset == "payables" and ("vendor" not in self.columns or len(self.columns) < 2):
            raise ValueError("Select vendor and at least one open bill measure")
        if self.dataset == "inventory_movement" and ("name" not in self.columns or len(self.columns) < 2):
            raise ValueError("Select item name and at least one movement measure")
        return self


def allow(definition: ReportDefinition, grant: ReportGrant) -> None:
    if definition.dataset != grant.dataset or not grant.permits(set(definition.columns)):
        raise ReportAccessDenied()
    if set(definition.columns) & {"estimated_profit", "estimated_margin_pct"} and not grant.permits({"product_line_sales", "estimated_cost", "estimated_profit"}):
        raise ReportAccessDenied()
    selected = set(definition.columns)
    if selected & {"cover_days", "movement_status"} and not grant.permits({"quantity_on_hand", "billed_units_30d"}):
        raise ReportAccessDenied()
    if "reorder_status" in selected and not grant.permits({"quantity_on_hand", "reorder_point"}):
        raise ReportAccessDenied()
    if selected & {"estimated_stock_value", "uncosted_items"} and not grant.permits({"quantity_on_hand", "unit_purchase_cost"}):
        raise ReportAccessDenied()
    # Derived change reveals both underlying measures. Require both explicitly.
    if "change" in definition.columns and not grant.permits({"net_sales", "prior_sales", "change"}):
        raise ReportAccessDenied()


def _amount(cents: int) -> str:
    return format(Decimal(cents).scaleb(-2), ".2f")


def sales_rows(data: dict, definition: ReportDefinition, grant: ReportGrant) -> list[list]:
    """Intersect entity scope before grouping or computing any amount/count."""
    allow(definition, grant)
    quality = data.get("quality") or {}
    if any(quality.get(k) != 0 for k in ("lines_skipped", "invoices_duplicate", "invoices_outside_period")):
        raise ValueError("Source coverage unavailable")
    if definition.group_by == "rep" and data.get("rep_field") != "configured":
        raise ValueError("Sales representative field not verified")
    selected = set(definition.columns)
    periods = ({0} if selected & {"net_sales", "orders", "change"} else set()) | ({1} if selected & {"prior_sales", "prior_orders", "change"} else set())
    groups: dict[str, dict] = {}
    for period, invoice, customer, product, rep, cents, _qty, _day in data["facts"]:
        if period not in periods:
            continue
        c = data["customers"][customer]
        if not grant.permits_id(c["id"]):
            continue
        p = data["products"][product]
        if definition.group_by == "customer":
            key, label = c["id"], c["name"]
        elif definition.group_by == "product":
            key, label = p["id"], p["name"]
        elif definition.group_by == "brand":
            key = label = p["brand"] or "(unassigned)"
        else:
            key = label = data["reps"][rep] or "(unassigned)"
        if period not in (0, 1) or type(cents) is not int:
            raise ValueError("Invalid source facts")
        row = groups.setdefault(key, {"label": label, "cents": [0, 0], "orders": [set(), set()]})
        row["cents"][period] += cents
        if invoice >= 0:
            row["orders"][period].add(invoice)
        if len(groups) > MAX_ROWS:
            raise ValueError("Too many groups; use a smaller report")
    result = []
    for row in sorted(groups.values(), key=lambda r: str(r["label"]).casefold()):
        current, prior = row["cents"]
        values = {definition.group_by: row["label"], "net_sales": _amount(current),
                  "prior_sales": _amount(prior), "change": _amount(current-prior),
                  "orders": len(row["orders"][0]), "prior_orders": len(row["orders"][1])}
        result.append([values[k] for k in definition.columns])
    return result


def snapshot_rows(source: list, definition: ReportDefinition, grant: ReportGrant) -> list[list]:
    allow(definition, grant)
    rows = []
    seen: set[str] = set()
    for item in source:
        ident = getattr(item, "qb_id", None)
        if not isinstance(ident, str) or not ident:
            raise ValueError("Source identity unavailable")
        if not grant.permits_id(ident):
            continue
        if ident in seen:
            raise ValueError("Duplicate source identity")
        seen.add(ident)
        values = []
        for name in definition.columns:
            value = getattr(item, name)
            if isinstance(value, Decimal):
                if not value.is_finite():
                    raise ValueError("Invalid source quantity")
                value = format(value, "f")
            if value is not None and not isinstance(value, str):
                raise ValueError("Invalid source field")
            values.append(value)
        rows.append(values)
        if len(rows) > MAX_ROWS:
            raise ValueError("Too many source rows")
    return rows


AGING_BUCKETS = ("not_due", "overdue_1_30", "overdue_31_60", "overdue_61_90", "overdue_91_plus", "unaged")


def receivables_rows(source: list, definition: ReportDefinition, grant: ReportGrant, as_of: date) -> list[list]:
    """Current open invoices only, not ledger AR. Scope before sums or labels."""
    return _aging_rows(source, definition, grant, as_of, "receivables", "customer", "open_invoice_balance")


def payables_rows(source: list, definition: ReportDefinition, grant: ReportGrant, as_of: date) -> list[list]:
    """Current open bills only, not ledger AP. Separate vendor permissions."""
    return _aging_rows(source, definition, grant, as_of, "payables", "vendor", "open_bill_balance")


def _aging_rows(source, definition, grant, as_of, dataset, dimension, measure):
    allow(definition, grant)
    if definition.dataset != dataset or not grant.currency or not isinstance(source, list):
        raise ValueError("Invalid aging source")
    seen: set[str] = set()
    groups: dict[str, dict] = {}
    for doc in source:
        if dataset == "payables":
            if not isinstance(doc, dict):
                raise ValueError("Invalid bill source")
            def read(key):
                return doc.get(key)
        else:
            def read(key):
                return getattr(doc, key, None)
        entity = read(dimension + "_id")
        if not isinstance(entity, str) or not entity.strip():
            raise ValueError("Source entity identity unavailable")
        if not grant.permits_id(entity):
            continue
        ident = read("qb_id")
        name = read(dimension + "_name")
        balance = read("balance")
        currency = read("currency")
        issued = read("date")
        due = read("due_date")
        if (not isinstance(ident, str) or not ident.strip() or ident in seen
                or not isinstance(name, str) or not name.strip()
                or not isinstance(balance, Decimal) or not balance.is_finite()
                or balance <= 0 or balance > Decimal("1000000000000000")
                or (currency is not None and currency != grant.currency)
                or type(issued) is not date or issued > as_of
                or (due is not None and type(due) is not date)):
            raise ValueError("Invalid aging facts")
        cents = balance * 100
        if cents != cents.to_integral_value():
            raise ValueError("Unsupported amount precision")
        seen.add(ident)
        row = groups.setdefault(entity, {dimension: name, measure: 0,
                                            **dict.fromkeys(AGING_BUCKETS, 0)})
        if row[dimension] != name:
            raise ValueError("Inconsistent entity label")
        if due is None:
            bucket = "unaged"
        else:
            days = (as_of - due).days
            bucket = ("not_due" if days <= 0 else "overdue_1_30" if days <= 30
                      else "overdue_31_60" if days <= 60 else "overdue_61_90" if days <= 90
                      else "overdue_91_plus")
        row[measure] += int(cents)
        row[bucket] += int(cents)
        if len(groups) > MAX_ROWS:
            raise ValueError("Too many entity groups")
    return [[row[k] if k == dimension else _amount(row[k]) for k in definition.columns]
            for row in sorted(groups.values(), key=lambda r: r[dimension].casefold())]


def envelope(definition: ReportDefinition, grant: ReportGrant, rows: list[list]) -> dict:
    return {"columns": definition.columns, "rows": rows, "source": "quickbooks_online",
            "as_of": datetime.now(timezone.utc).isoformat(), "currency": grant.currency,
            "accounting_reconciled": False, "scope": grant.scope,
            "basis": {"receivables": "open_invoices_only_not_ledger_ar",
                      "payables": "open_bills_only_not_ledger_ap",
                      "profitability": "product_lines_current_purchase_cost_estimate",
                      "inventory_movement": "active_items_gross_billed_units_30_completed_days",
                      "inventory_valuation": "active_items_current_purchase_cost_estimate"}.get(definition.dataset),
            "start": definition.start, "end": definition.end}
