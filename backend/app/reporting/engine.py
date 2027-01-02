"""Builds one report from QuickBooks records. Fixed choices only: no formulas,
no free queries, and a record outside the person's access is dropped before
anything is grouped, counted or added up.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.intelligence.net_sales import NO_CUSTOMER_ID, OTHER_ITEM_ID, OTHER_ITEM_NAME, DetailedSale, detailed_sales
from app.intelligence.rep_credit import RepCredit
from app.intelligence.sales_report import validate_period
from app.reporting.access import ONE_ITEM_ONLY, REPORTS, Access, AccessDenied

ZERO = Decimal("0")
CENT = Decimal("0.01")
MAX_ROWS = 5000
STOCK_DAYS = 30


class MixedCurrency(ValueError):
    """Amounts in different currencies cannot be added up."""


class ReportDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report: Literal["sales", "receivables", "payables", "profit", "stock", "stock_movement", "stock_value"]
    group_by: str = Field(max_length=20)
    columns: list[str] = Field(min_length=1, max_length=8)
    start: date | None = None
    end: date | None = None

    @model_validator(mode="after")
    def _known(self):
        rules = REPORTS[self.report]
        if self.group_by not in rules.groups:
            raise ValueError("This report cannot be grouped that way")
        if len(set(self.columns)) != len(self.columns) or not set(self.columns) <= set(rules.columns):
            raise ValueError("This report does not have one of those columns")
        if self.group_by != "item" and self.report == "stock_value" and set(self.columns) & ONE_ITEM_ONLY:
            raise ValueError("Quantities and costs can only be shown item by item")
        if rules.dated:
            if self.start is None or self.end is None:
                raise ValueError("Choose the dates for this report")
            validate_period(self.start, self.end, today=date.today())
        elif self.start is not None or self.end is not None:
            raise ValueError("This report shows how things are now, so it has no dates")
        return self


def allow(definition: ReportDefinition, access: Access) -> None:
    if definition.report != access.report or definition.group_by not in access.groups():
        raise AccessDenied()


def _get(row: Any, name: str) -> Any:
    return row.get(name) if isinstance(row, dict) else getattr(row, name, None)


def _money(value: Decimal | None) -> str | None:
    return None if value is None else format(value.quantize(CENT, rounding=ROUND_HALF_UP), "f")


def _number(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _percent(part: Decimal, whole: Decimal) -> str | None:
    return str((part / whole * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)) if whole > 0 else None


def _day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if value in (None, ""):
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _table(definition: ReportDefinition, groups: dict[str, dict], total: dict | None, order: str, *,
           notes: Iterable[tuple[str, int]] = ()) -> dict:
    """``groups``: key -> {"label", column: Decimal | int | str | None}. Biggest first."""
    if len(groups) > MAX_ROWS:
        raise OverflowError("Too many rows")

    def rank(row: dict):
        value = row.get(order)
        amount = Decimal(str(value)) if isinstance(value, (Decimal, int)) else None
        return (amount is None, -(amount or ZERO), str(row["label"]).casefold())

    def shown(row: dict) -> list:
        return [row["label"], *(_show(definition.report, c, row.get(c)) for c in definition.columns)]
    return {
        "columns": [definition.group_by, *definition.columns],
        "rows": [shown(row) for row in sorted(groups.values(), key=rank)],
        "total": shown({"label": "", **total}) if total is not None and groups else None,
        "notes": [{"code": code, "count": count} for code, count in notes],
    }


_NUMBERS = frozenset({"on_hand", "reorder_point", "sold_30_days", "days_left"})


def _show(report: str, column: str, value: Any) -> Any:
    if not isinstance(value, Decimal):
        return value
    if column in ("change_pct", "margin_pct"):
        return str(value)
    return _number(value) if column in _NUMBERS else _money(value)


# ── sales and profit ──────────────────────────────────────────────────────────

def scoped_sales(inputs: dict, access: Access, which: str, period: tuple[date, date]) -> list[DetailedSale]:
    """Sales and returns of one period, only for customers this person may see."""
    def mine(rows):
        return [r for r in rows if access.sees(str(_get(r, "customer_id") or ""))]
    found = detailed_sales(*(mine(inputs.get(f"{which}_{kind}") or []) for kind in ("invoices", "receipts", "credits")))
    return [s for s in found if period[0] <= s.date <= period[1]]


def _who(group: str, sale: DetailedSale, line: dict, items: dict, brands: dict, credit: RepCredit) -> tuple[str, str]:
    item_id = str(line["item_id"])
    if group == "customer":
        if sale.customer_id == NO_CUSTOMER_ID:
            return sale.customer_id, "(no customer)"
        return sale.customer_id, sale.customer_name or sale.customer_id
    if group == "rep":
        rep = credit.name(sale.customer_id, sale.sales_rep)
        return (rep.casefold(), rep) if rep else ("", "(no sales rep)")
    if item_id == OTHER_ITEM_ID:
        return item_id, OTHER_ITEM_NAME
    info = items.get(item_id) or {}
    if group == "product":
        return item_id, str(info.get("name") or line.get("name") or item_id)
    brand = " ".join(str(brands.get(item_id) or info.get("brand") or "").split())
    return (brand.casefold(), brand) if brand else ("", "(no brand)")


def sales_table(definition: ReportDefinition, access: Access, inputs: dict, brands: dict,
                prior: tuple[date, date], credit: RepCredit = RepCredit()) -> dict:
    allow(definition, access)
    items = inputs.get("items") or {}
    groups: dict[str, dict] = {}
    everything = {"now": ZERO, "before": ZERO, "orders": set(), "prior_orders": set()}
    for which, amount, orders, period in (("current", "now", "orders", (definition.start, definition.end)),
                                          ("prior", "before", "prior_orders", prior)):
        for sale in scoped_sales(inputs, access, which, period):
            for line in sale.line_items:
                key, label = _who(definition.group_by, sale, line, items, brands, credit)
                row = groups.setdefault(key, {"label": label, "now": ZERO, "before": ZERO,
                                              "orders": set(), "prior_orders": set()})
                for each in (row, everything):
                    each[amount] += line["amount"]
                    if sale.is_order:
                        each[orders].add(sale.id)

    def figures(row: dict) -> dict:
        now, before = row["now"], row["before"]
        return {"label": row.get("label", ""), "net_sales": now, "prior_sales": before, "change": now - before,
                "change_pct": _percent(now - before, before),
                "orders": len(row["orders"]), "prior_orders": len(row["prior_orders"])}
    notes = [("sales_basis", 0)]
    if definition.group_by == "rep" and inputs.get("rep_field") != "configured":
        notes.append(("no_rep_field", 0))
    return _table(definition, {k: figures(v) for k, v in groups.items()}, figures(everything), "net_sales", notes=notes)


def profit_table(definition: ReportDefinition, access: Access, inputs: dict, costs: dict, brands: dict,
                 credit: RepCredit = RepCredit()) -> dict:
    """Product sales against today's purchase cost. An estimate, never the books."""
    allow(definition, access)
    groups: dict[str, dict] = {}
    blank = {"product_sales": ZERO, "sales_with_cost": ZERO, "cost": ZERO, "lines_without_cost": 0}
    everything = {"label": "", **blank}
    for sale in scoped_sales(inputs, access, "current", (definition.start, definition.end)):
        for line in sale.line_items:
            if line["item_id"] == OTHER_ITEM_ID:
                continue
            item_id, amount, quantity = str(line["item_id"]), line["amount"], line.get("quantity")
            key, label = _who(definition.group_by, sale, line, costs, brands, credit)
            unit = (costs.get(item_id) or {}).get("unit_cost")
            for each in (groups.setdefault(key, {"label": label, **blank}), everything):
                each["product_sales"] += amount
                # Money off without a quantity gives nothing back to the shelf.
                if unit is None or not quantity:
                    each["lines_without_cost"] += 1
                else:
                    each["sales_with_cost"] += amount
                    each["cost"] += unit * quantity

    def figures(row: dict) -> dict:
        known = bool(row["sales_with_cost"] or row["cost"])
        profit = row["sales_with_cost"] - row["cost"]
        return {**row, "sales_with_cost": row["sales_with_cost"] if known else None,
                "cost": row["cost"] if known else None, "profit": profit if known else None,
                "margin_pct": _percent(profit, row["sales_with_cost"]) if known else None}
    notes = [("profit_basis", 0)]
    if everything["lines_without_cost"]:
        notes.append(("lines_without_cost", everything["lines_without_cost"]))
    if definition.group_by == "rep" and inputs.get("rep_field") != "configured":
        notes.append(("no_rep_field", 0))
    return _table(definition, {k: figures(v) for k, v in groups.items()}, figures(everything), "product_sales", notes=notes)


# ── what is owed ──────────────────────────────────────────────────────────────

def one_currency(documents: Iterable[Any], fallback: str | None) -> str | None:
    """The currency of these amounts. None when QuickBooks does not say."""
    found = {str(c) for d in documents if (c := _get(d, "currency"))}
    if len(found) > 1 or (found and fallback and found != {fallback}):
        raise MixedCurrency()
    return next(iter(found), fallback)


def _age(due: date | None, today: date) -> str:
    if due is None:
        return "no_due_date"
    late = (today - due).days
    return ("not_due" if late <= 0 else "days_1_30" if late <= 30 else "days_31_60" if late <= 60
            else "days_61_90" if late <= 90 else "days_91_plus")


def in_scope(documents: Iterable[Any], access: Access) -> list:
    """Bills have no customer, so only whole-company access reaches them."""
    return [d for d in documents if access.sees(str(_get(d, "customer_id") or ""))]


def owed_table(definition: ReportDefinition, access: Access, documents: Iterable[Any], today: date) -> dict:
    """Open invoices (receivables) or open bills (payables) by how late they are."""
    allow(definition, access)
    who, ident = ("customer", "qb_id") if definition.report == "receivables" else ("vendor", "source_bill_id")
    ages = [c for c in REPORTS[definition.report].columns if c != "open_balance"]
    blank = dict.fromkeys(("open_balance", *ages), ZERO)
    groups: dict[str, dict] = {}
    everything = dict(blank)
    seen: set[str] = set()
    for doc in in_scope(documents, access):
        number, balance = str(_get(doc, ident) or ""), _get(doc, "balance")
        if not number or number in seen or not isinstance(balance, Decimal) or not balance.is_finite():
            raise ValueError("An open document could not be read")
        seen.add(number)
        if balance <= 0:
            continue
        key = str(_get(doc, who + "_id") or "")
        label = str(_get(doc, who + "_name") or key or "(no name)")
        age = _age(_day(_get(doc, "due_date")), today)
        for each in (groups.setdefault(key, {"label": label, **blank}), everything):
            each["open_balance"] += balance
            each[age] += balance
    basis = "receivables_basis" if definition.report == "receivables" else "payables_basis"
    return _table(definition, groups, everything, "open_balance", notes=[(basis, 0)])


# ── stock ─────────────────────────────────────────────────────────────────────

def _reorder(on_hand: Decimal | None, point: Decimal | None) -> str:
    if on_hand is None:
        return "unknown"
    if on_hand < 0:
        return "negative"
    if on_hand == 0:
        return "out"
    if point is None:
        return "no_point"
    return "reorder" if on_hand <= point else "ok"


def _unique(items: Iterable[dict]) -> list[dict]:
    items = list(items)
    ids = [i["id"] for i in items]
    if not all(ids) or len(set(ids)) != len(ids):
        raise ValueError("A stock item could not be read")
    return items


def stock_table(definition: ReportDefinition, access: Access, source: Iterable[Any]) -> dict:
    allow(definition, access)
    items = _unique([{"id": str(_get(i, "qb_id") or _get(i, "id") or ""), "row": i} for i in source])
    groups = {}
    for item in items:
        row = item["row"]
        on_hand, point = _get(row, "quantity_on_hand"), _get(row, "reorder_point")
        groups[item["id"]] = {"label": str(_get(row, "name") or item["id"]), "sku": _get(row, "sku") or None,
                              "on_hand": on_hand, "reorder_point": point, "reorder_status": _reorder(on_hand, point)}
    return _table(definition, groups, None, "", notes=[("stock_basis", 0)])


def movement_table(definition: ReportDefinition, access: Access, items: Iterable[dict], inputs: dict,
                   brands: dict, period: tuple[date, date]) -> dict:
    """Units billed in the last 30 full days against what is on the shelf."""
    allow(definition, access)
    sold: dict[str, Decimal] = {}
    unclear: set[str] = set()
    for sale in scoped_sales(inputs, access, "current", period):
        if not sale.is_order:
            continue
        for line in sale.line_items:
            item_id, quantity = str(line["item_id"]), line.get("quantity")
            if quantity is None:
                unclear.add(item_id)
            elif quantity > 0:
                sold[item_id] = sold.get(item_id, ZERO) + quantity
    groups = {}
    for item in _unique(items):
        key, on_hand = item["id"], item["on_hand"]
        units = None if key in unclear else sold.get(key, ZERO)
        left = (on_hand * STOCK_DAYS / units).quantize(Decimal("1"), rounding=ROUND_HALF_UP) \
            if units and on_hand is not None and on_hand >= 0 else None
        groups[key] = {"label": item["name"], "sku": item["sku"], "brand": brands.get(key) or item["brand"],
                       "on_hand": on_hand, "sold_30_days": units, "days_left": left,
                       "reorder_status": _reorder(on_hand, item["reorder_point"])}
    return _table(definition, groups, None, "sold_30_days", notes=[("movement_basis", 0)])


def value_table(definition: ReportDefinition, access: Access, items: Iterable[dict], brands: dict) -> dict:
    allow(definition, access)
    groups: dict[str, dict] = {}
    everything: dict[str, Any] = {"stock_value": None, "items_without_value": 0}
    for item in _unique(items):
        on_hand, cost = item["on_hand"], item["unit_cost"]
        value = (on_hand * cost).quantize(CENT, rounding=ROUND_HALF_UP) \
            if on_hand is not None and on_hand >= 0 and cost is not None else None
        if definition.group_by == "item":
            key, label = item["id"], item["name"]
        elif definition.group_by == "brand":
            label = str(brands.get(item["id"]) or item["brand"] or "(no brand)")
            key = label.casefold()
        else:
            key, label = item["supplier_id"], item["supplier"] or "(no preferred supplier)"
        row = groups.setdefault(key, {"label": label, "stock_value": None, "items_without_value": 0,
                                      "on_hand": on_hand, "unit_cost": cost, "sku": item["sku"]})
        for each in (row, everything):
            if value is None:
                each["items_without_value"] += 1
            else:
                each["stock_value"] = (each["stock_value"] or ZERO) + value
    notes = [("value_basis", 0)]
    if everything["items_without_value"]:
        notes.append(("items_without_value", everything["items_without_value"]))
    return _table(definition, groups, everything, "stock_value", notes=notes)
