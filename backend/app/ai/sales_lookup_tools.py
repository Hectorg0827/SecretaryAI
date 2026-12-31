"""Lola's read-only lookups into QuickBooks sale and order lines (owner and manager).

The arithmetic is in app.intelligence.business_lookup. This file checks what
was asked, reads QuickBooks once per period per answer, and says plainly when
a period, name or source has nothing.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Mapping

from app.intelligence import business_lookup as lookup
from app.intelligence import invoice_checks
from app.intelligence.net_sales import detailed_sales
from app.intelligence.sales_ops.common import as_date, clean, dec
from app.intelligence.sales_ops.facts import SalesLine, account_index, build_sales_lines

log = logging.getLogger(__name__)

ROLES = frozenset({"owner", "manager"})
MAX_DAYS = 731
SALES, CUSTOMERS, LOW_MARGIN, ORDERS, INVOICES = (
    "look_up_sales", "find_customer_order_changes", "find_low_margin_sales", "check_open_supplier_orders",
    "check_invoices")
HISTORY_DAYS = 180                    # sales before the period, to know what is usual for a customer

_DATE = {"type": "string", "description": "YYYY-MM-DD"}

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    SALES: {
        "name": SALES,
        "description": (
            "Read-only exact sales for ANY dates: a month, quarter, year or custom period, in dollars and cases, "
            "for the whole company or one customer, product, brand, state or sales rep, ranked or split by one of "
            "them. Use it for every 'how much did we sell/buy', 'top N', 'last order' or 'compare with last year' "
            "question. net_sales = invoices + sales receipts - credits and refunds, before tax. "
            "Product type (beer, wine, spirits, soft drinks, coffee) is not a QuickBooks field: first call with "
            "group_by='product' and names_only=true to get every product as [code, name], decide which are that "
            "type, then call again with those codes in product_codes and use that total. If groups_not_shown is "
            "above 0, the list is incomplete: say the type total cannot be given in full. If a product could belong to two types (a canned "
            "cocktail, a wine cooler, a ginger beer), say in one short sentence whether you counted it. Never add "
            "rows up yourself."
        ),
        "input_schema": {"type": "object", "properties": {
            "start_date": {**_DATE, "description": "First day, YYYY-MM-DD. For 'in 2026' use 2026-01-01."},
            "end_date": {**_DATE, "description": "Last day, YYYY-MM-DD. For the current year or month use today."},
            "group_by": {"type": "string", "enum": sorted(lookup.GROUPS)},
            "sort": {"type": "string", "enum": ["net_sales", "cases"]},
            "limit": {"type": "integer", "description": "Rows to return, 1-100, default 25."},
            "names_only": {"type": "boolean", "description": "List names only, up to 1000 rows."},
            "customer": {"type": "string"}, "product": {"type": "string"}, "brand": {"type": "string"},
            "state": {"type": "string", "description": "Two-letter state of the customer."},
            "sales_rep": {"type": "string"},
            "product_codes": {"type": "array", "items": {"type": "string"}},
            "compare_start_date": _DATE, "compare_end_date": _DATE,
        }, "required": ["start_date", "end_date"]},
    },
    CUSTOMERS: {
        "name": CUSTOMERS,
        "description": (
            "Read-only list of customers who stopped ordering (judged by each one's own usual gap between orders), "
            "customers with no order in over a year, seasonal customers who only paused, and customers buying "
            "clearly less or more than a year earlier. Use it for 'who stopped ordering', 'who did we lose', "
            "'who is buying less' and 'who is growing'. Account health scores do not answer these questions."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    LOW_MARGIN: {
        "name": LOW_MARGIN,
        "description": (
            "Read-only list of customer and product pairs sold at almost no margin, and every invoice line sold "
            "below purchase cost, for a period. Use it for 'who buys at almost no margin' and 'did we sell "
            "anything below cost'."
        ),
        "input_schema": {"type": "object", "properties": {
            "start_date": {**_DATE, "description": "Default: 180 days ago."},
            "end_date": {**_DATE, "description": "Default: today."},
            "max_margin_pct": {"type": "number", "description": "Default 5. Up to 30."},
        }},
    },
    ORDERS: {
        "name": ORDERS,
        "description": (
            "Read-only check of open QuickBooks purchase orders: late, expected later, probably already received "
            "but never closed, and products a supplier billed above the order price. Use it for any question "
            "about late supplier orders, what is on the way, or supplier overcharges. Shipment and container "
            "tracking does not show purchase orders."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
}

TOOL_SCHEMAS[INVOICES] = {
    "name": INVOICES,
    "description": (
        "Read-only check of individual QuickBooks invoices. no_sales_rep: invoices without a sales rep. "
        "possible_duplicates: the same invoice entered twice. paid_short: customers who pay a little less than "
        "billed. below_list_price: prices under the list that other customers were not getting (unapproved "
        "discounts, customers still billed an old price). unusual_quantity: likely typing mistakes. Use it for "
        "any question about wrong, duplicate, short paid, underpriced or rep-less invoices, and for whether "
        "everyone got a price increase. It does not check whether a customer paid the same invoice twice. Present findings as things to check, not proven mistakes."
    ),
    "input_schema": {"type": "object", "properties": {
        "checks": {"type": "array", "items": {"type": "string", "enum": list(invoice_checks.CHECKS)},
                   "description": "Leave out to run all of them."},
        "start_date": {**_DATE, "description": "Default: 120 days ago."},
        "end_date": {**_DATE, "description": "Default: today."},
    }},
}


class BadRequest(ValueError):
    """What to tell the model when the request itself cannot be answered."""


def authorized(role: str, adapter: Any, db: Any) -> list[str]:
    return list(TOOL_SCHEMAS) if role in ROLES and adapter is not None and db is not None else []


def _period(params: Mapping[str, Any], prefix: str, today: date) -> tuple[date, date] | None:
    raw = params.get(f"{prefix}start_date"), params.get(f"{prefix}end_date")
    if not any(raw):
        return None
    start, end = as_date(raw[0]), as_date(raw[1])
    if start is None or end is None:
        raise BadRequest("Give both dates as YYYY-MM-DD.")
    end = min(end, today)
    if start > today:
        raise BadRequest("That period has not started yet.")
    if end < start:
        raise BadRequest("The last day is before the first day.")
    if (end - start).days >= MAX_DAYS:
        raise BadRequest("Ask for at most two years at a time.")
    return start, end


class SalesReader:
    """Reads each period once per answer, however many tools use it."""

    def __init__(self, adapter: Any, db: Any, company_id: str):
        self.adapter, self.db, self.company_id = adapter, db, company_id
        self._periods: dict[tuple[date, date], tuple[list[SalesLine], dict[str, str]]] = {}
        self._reference: tuple | None = None
        self._invoices: dict[tuple[date, date], list[Any]] = {}

    async def _load_reference(self) -> tuple:
        if self._reference is None:
            # One request first, alone: it renews an expired QuickBooks sign-in before several run together.
            items = await self.adapter.get_item_costs_read_only()
            customers = await self.adapter.get_all_customers()
            table = self.db.table
            accounts = account_index(table("accounts").select("qb_customer_id,assigned_rep_id,territory,state,name")
                                     .eq("company_id", self.company_id).execute().data or [])
            users = table("users").select("id,full_name,email").eq("company_id", self.company_id).execute().data or []
            brands = {}
            try:
                brands = {str(r["item_id"]): r.get("brand") for r in table("product_brand_overrides")
                          .select("item_id,brand").eq("company_id", self.company_id).execute().data or []}
            except Exception:
                log.warning("Brand overrides unavailable for a sales lookup")
            self._reference = (items, {str(c.qb_id): c.state or "" for c in customers}, accounts,
                               {str(u["id"]): str(u.get("full_name") or u.get("email") or "Rep") for u in users}, brands)
        return self._reference

    async def lines(self, start: date, end: date) -> tuple[list[SalesLine], dict[str, str]]:
        """(sale and credit lines, invoice id -> invoice number)."""
        if (start, end) not in self._periods:
            items, states, accounts, reps, brands = await self._load_reference()
            invoices, receipts, credits = await self.adapter.get_detailed_sales_between(start, end)
            self._invoices[(start, end)] = invoices
            lines, _quality = build_sales_lines(
                invoices=detailed_sales(invoices, receipts, credits, period_start=start),
                accounts=accounts, items=items, brand_overrides=brands, rep_names=reps, customer_states=states,
                unit_costs={k: v["unit_cost"] for k, v in items.items() if v.get("unit_cost")})
            self._periods[(start, end)] = (lines, {str(i.qb_id): i.number for i in invoices if i.number})
        return self._periods[(start, end)]

    async def invoices(self, start: date, end: date) -> list[Any]:
        await self.lines(start, end)
        return self._invoices[(start, end)]

    async def prices(self) -> dict[str, Decimal]:
        """Item id -> today's list price, where QuickBooks has one."""
        return {k: v["unit_price"] for k, v in (await self._load_reference())[0].items() if v.get("unit_price")}

    async def codes(self) -> dict[str, str]:
        return {k: v.get("sku") or k for k, v in (await self._load_reference())[0].items()}

    async def customer_names(self) -> list[str]:
        return [clean(c.name, 120) for c in await self.adapter.get_all_customers()]


def _narrow(lines: list[SalesLine], params: Mapping[str, Any], codes: Mapping[str, str],
            used: dict[str, list[str]]) -> list[SalesLine]:
    for param, name_of in (("customer", lambda l: l.account_name), ("product", lambda l: l.item_name),
                           ("brand", lambda l: l.brand), ("sales_rep", lambda l: l.rep_label)):
        if used.get(param):
            keep = set(used[param])
            lines = [l for l in lines if name_of(l) in keep]
    if params.get("state"):
        state = clean(params["state"], 20).upper()
        lines = [l for l in lines if l.state == state]
    if params.get("product_codes"):
        wanted = {str(c).strip().casefold() for c in params["product_codes"]}
        lines = [l for l in lines if codes.get(l.item_id, l.item_id).casefold() in wanted]
    return lines


async def _sales(params: Mapping[str, Any], reader: SalesReader, today: date) -> dict[str, Any]:
    period = _period(params, "", today)
    if period is None:
        raise BadRequest("Give start_date and end_date.")
    codes_asked = params.get("product_codes")
    if codes_asked is not None and not (isinstance(codes_asked, list) and codes_asked):
        raise BadRequest("product_codes is empty, so no product was chosen. Leave it out for all products; if no "
                         "product is of the type asked about, say the company has no sales of that type on record.")
    compare = _period(params, "compare_", today)
    lines, _ = await reader.lines(*period)
    earlier = (await reader.lines(*compare))[0] if compare else None
    codes = await reader.codes()
    out: dict[str, Any] = {"period": [d.isoformat() for d in period]}
    if not lines:
        out["no_records"] = ("QuickBooks has no sales at all dated in this period. The records may simply start "
                             "later. Say there is no data for it; do not say sales were zero.")
        return out
    if compare and not earlier:
        out["comparison_no_records"] = (f"QuickBooks has no sales at all dated {compare[0]} to {compare[1]}. Say there "
                                        "is nothing to compare with; do not say those sales were zero.")
        compare = earlier = None
    everything = lines + (earlier or [])
    known = {
        "customer": [l.account_name for l in everything],
        "product": [l.item_name for l in everything],
        "brand": [l.brand for l in everything if l.brand],
        "sales_rep": [l.rep_label for l in everything if l.rep_key],
    }
    used: dict[str, list[str]] = {}
    for param, names in known.items():
        wanted = clean(params.get(param), 120)
        if not wanted:
            continue
        used[param] = lookup.match_names(names, wanted)
        if not used[param]:
            if param == "customer" and lookup.match_names(await reader.customer_names(), wanted):
                out["no_records"] = f"{wanted} is a customer in QuickBooks but has no sales in this period."
            else:
                out["no_match"] = {"asked_for": param, "name": wanted,
                                   "similar_names": lookup.close_names(names, wanted)}
            return out
        out[f"matched_{param}"] = used[param][:20]
    if params.get("product_codes"):
        have = {codes.get(l.item_id, l.item_id).casefold() for l in everything}
        missing = [c for c in params["product_codes"] if str(c).strip().casefold() not in have]
        if missing:
            out["codes_without_sales"] = missing[:30]
    limit = params.get("limit")
    limit = max(1, min(int(limit), 100)) if isinstance(limit, (int, float)) and not isinstance(limit, bool) else 25
    names_only = params.get("names_only") is True
    if names_only:
        limit = 1000
    out.update(lookup.sales_summary(
        _narrow(lines, params, codes, used), group_by=str(params.get("group_by") or ""),
        sort=str(params.get("sort") or "net_sales"), limit=limit, codes=codes, names_only=names_only,
        earlier=None if earlier is None else _narrow(earlier, params, codes, used)))
    if params.get("group_by") == "rep" and not any(l.rep_key for l in lines):
        out["rep_note"] = "No sale here carries a sales rep name Lion BI could read. Say so; do not rank reps."
    if compare:
        out["compared_with"] = [d.isoformat() for d in compare]
    out["basis"] = "QuickBooks invoices and sales receipts minus credits and refunds, before tax. Exact, not estimated."
    return out


async def run(tool: str, params: Mapping[str, Any], *, user: dict, adapter: Any, db: Any,
              reader: SalesReader) -> str:
    from app.utils.company_date import company_today

    today = company_today(db, str(user["company_id"]))
    try:
        if tool == SALES:
            result = await _sales(params, reader, today)
        elif tool == CUSTOMERS:
            lines, _ = await reader.lines(today - timedelta(days=MAX_DAYS - 1), today)
            result = lookup.customer_changes(lines, today)
        elif tool == LOW_MARGIN:
            start, end = _period(params, "", today) or (today - timedelta(days=179), today)
            asked = dec(params.get("max_margin_pct"))
            margin = min(max(asked if asked is not None else Decimal("5"), Decimal("0")), Decimal("30"))
            lines, numbers = await reader.lines(start, end)
            result = {"period": [start.isoformat(), end.isoformat()], "max_margin_pct": str(margin),
                      **lookup.low_margin_sales(lines, margin_pct=margin, numbers=numbers)}
        elif tool == INVOICES:
            start, end = _period(params, "", today) or (today - timedelta(days=119), today)
            asked = params.get("checks")
            checks = [c for c in asked if c in invoice_checks.CHECKS] if isinstance(asked, list) else []
            if asked and not checks:
                raise BadRequest(f"checks must be from: {', '.join(invoice_checks.CHECKS)}.")
            checks = checks or list(invoice_checks.CHECKS)
            # Only the price and quantity rules need to know what was usual before the period.
            since = start - timedelta(days=HISTORY_DAYS) if {"below_list_price", "unusual_quantity"} & set(checks) else start
            lines, numbers = await reader.lines(since, end)
            result = {"period": [start.isoformat(), end.isoformat()], **invoice_checks.check_invoices(
                await reader.invoices(since, end), lines, start, end, today=today, checks=checks,
                prices=await reader.prices(), numbers=numbers)}
        else:
            orders = await adapter.get_open_purchase_orders_read_only()
            dates = [d for o in orders if (d := as_date(o.get("order_date")))]
            bills = await adapter.get_bill_lines_read_only(min(dates)) if dates else None
            result = lookup.open_supplier_orders(orders, bills, today)
    except BadRequest as exc:
        return f"[NEEDS INPUT] {exc}"
    return f"[{tool}] " + json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":"))
