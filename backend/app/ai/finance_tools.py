"""Lola's read-only finance planning tools (AP, cash forecast, margins, brand P&L).

Each tool reuses the exact calculations behind /api/finance/planning, scoped
to the caller's company and finance role. Output is compact plain text with
exact money strings, the source system and as-of date; it is wrapped as
untrusted tool data by app.ai.secretary before reaching the model.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Mapping, Optional

from app.domain.finance_access import finance_scopes_for_role

FINANCE_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "inspect_accounts_payable": {
        "name": "inspect_accounts_payable",
        "description": (
            "Read-only Accounts Payable lookup from QuickBooks: open supplier bills plus duties, freight "
            "and customs-broker invoices, aging buckets, overdue bills and what is due this week, with "
            "unapplied vendor credits shown separately. Never pays or approves a bill."
        ),
        "input_schema": {"type": "object", "properties": {
            "confirmed_currency": {"type": "string", "description": "3-letter code only if confirmed by the user; omit to use the company setting."},
        }},
    },
    "inspect_cash_forecast": {
        "name": "inspect_cash_forecast",
        "description": (
            "Read-only 13-week cash flow forecast: QuickBooks bank balances, expected customer collections "
            "(based on each customer's payment history), bills due and open purchase orders, with the "
            "lowest week and any week below the company's low-cash threshold."
        ),
        "input_schema": {"type": "object", "properties": {
            "confirmed_currency": {"type": "string", "description": "3-letter code only if confirmed by the user."},
        }},
    },
    "inspect_margins": {
        "name": "inspect_margins",
        "description": (
            "Read-only gross margin by brand, sku, account, rep or territory for the last N days, net of "
            "credit memos and returns, using current QuickBooks item cost (not landed cost)."
        ),
        "input_schema": {"type": "object", "properties": {
            "dimension": {"type": "string", "enum": ["brand", "sku", "account", "rep", "territory"]},
            "days": {"type": "integer", "description": "Look-back window in days (1-365, default 90)."},
            "confirmed_currency": {"type": "string"},
        }},
    },
    "inspect_brand_pnl": {
        "name": "inspect_brand_pnl",
        "description": (
            "Read-only brand P&L: true profit per brand after the company's explained cost allocation "
            "model (rep time, warehouse, delivery, samples, back office) for the last N days."
        ),
        "input_schema": {"type": "object", "properties": {
            "days": {"type": "integer", "description": "Look-back window in days (1-365, default 90)."},
            "confirmed_currency": {"type": "string"},
        }},
    },
}

_REQUIRED_SCOPES = {
    "inspect_accounts_payable": {"ap"},
    "inspect_cash_forecast": {"ledger"},
    "inspect_margins": {"ledger", "pricing"},
    "inspect_brand_pnl": {"ledger"},
}


def authorized_finance_tools(role: str, *, has_adapter: bool) -> list[str]:
    if not has_adapter:
        return []
    scopes = finance_scopes_for_role(role)
    return [name for name, needed in _REQUIRED_SCOPES.items() if scopes & needed]


async def _currency(params: Mapping[str, Any], db, company_id: str, adapter) -> Optional[str]:
    raw = params.get("confirmed_currency")
    if isinstance(raw, str) and len(raw.strip()) == 3 and raw.strip().isalpha():
        return raw.strip().upper()
    from app.api.finance_planning import load_settings, quickbooks_home_currency
    saved = load_settings(db, company_id).get("currency") if db is not None else None
    return saved or await quickbooks_home_currency(adapter)


def _days(params: Mapping[str, Any]) -> int:
    try:
        return max(1, min(int(params.get("days") or 90), 365))
    except (TypeError, ValueError):
        return 90


async def execute_finance_tool(name: str, params: Mapping[str, Any], *, user: dict, adapter, db) -> str:
    from app.api import finance_planning as fp

    company_id = str(user.get("company_id") or "")
    if not company_id:
        return "[ACCESS DENIED] No company context."
    currency = await _currency(params, db, company_id, adapter)
    if not currency:
        return ("[CURRENCY NOT CONFIRMED] Ask the user which currency their QuickBooks uses "
                "(or to set it in Finance settings). Do not state any amounts.")
    from app.utils.company_date import company_today
    today = company_today(db, company_id)
    settings = fp.load_settings(db, company_id) if db is not None else {
        "vendor_categories": {}, "low_cash_threshold": None, "allocation_model": None}

    if name == "inspect_accounts_payable":
        r = await fp.compute_payables(adapter, currency=currency,
                                      vendor_categories=settings["vendor_categories"], today=today)
        lines = [
            f"Accounts payable ({r['source_system']}, as of {r['as_of']}, {currency}; not reconciled):",
            f"Open {r['open_total']}, overdue {r['overdue_total']}, due this week {r['due_this_week_total']}.",
            "By category: " + ", ".join(f"{k} {v}" for k, v in r["by_category"].items() if v != "0.00"),
            "Aging: " + ", ".join(f"{k} {v}" for k, v in r["buckets"].items()),
            f"Unapplied vendor credits (shown separately): {r['vendor_credits_available']}.",
        ]
        for b in r["due_this_week"][:10]:
            lines.append(f"  due {b['due_date']}: {b['vendor_name']} {b['balance']} ({b['category']})")
        for b in r["overdue"][:10]:
            lines.append(f"  overdue {b['days_overdue']}d: {b['vendor_name']} {b['balance']} ({b['category']})")
        if r["exceptions"]:
            lines.append("Caveats: " + ", ".join(r["exceptions"]))
        return "\n".join(lines)

    if name == "inspect_cash_forecast":
        r = await fp.compute_cash_forecast(adapter, currency=currency,
                                           threshold=settings["low_cash_threshold"], today=today)
        if r["forecast_status"] == "unavailable":
            return "[SOURCE UNAVAILABLE] No QuickBooks bank balance was readable; no forecast can be given."
        lines = [
            f"13-week cash forecast ({r['source_system']}, as of {r['as_of']}, {currency}; estimate):",
            f"Opening cash {r['opening_cash']}. Lowest: week {r['lowest_week']['week']} at {r['lowest_week']['closing']}.",
            f"Threshold: {r['low_cash_threshold'] or 'not set'}.",
        ]
        if r["alert"]:
            lines.append("ALERT: " + r["alert"]["message"])
        for w in r["weeks"]:
            lines.append(f"  wk{w['week']} {w['week_start']}: in {w['collections']}, bills {w['bills']}, "
                         f"POs {w['purchase_orders']}, closing {w['closing']}")
        lines.append(f"Doubtful receivables excluded: {r['doubtful_total']}.")
        lines.append("Assumptions: " + " ".join(r["assumptions"]))
        return "\n".join(lines)

    end = today
    start = today - timedelta(days=_days(params) - 1)
    if name == "inspect_margins":
        dimension = params.get("dimension") if params.get("dimension") in {
            "brand", "sku", "account", "rep", "territory"} else "brand"
        r = await fp.compute_margins(adapter, db, company_id, dimension=dimension,
                                     start=start, end=end, currency=currency)
        t = r["totals"]
        lines = [
            f"Gross margin by {dimension}, {r['start']} to {r['end']} ({r['source_system']}, {currency}):",
            f"Net revenue {t['net_revenue']} (credits/returns {t['credits_and_returns']}), "
            f"gross margin {t['gross_margin']} ({t['gross_margin_pct']}%), cost coverage {t['cost_coverage_pct']}%.",
            "Cost basis: current QuickBooks purchase cost, not landed cost.",
        ]
        for row in r["rows"][:15]:
            lines.append(f"  {row['label']}: net {row['net_revenue']}, margin {row['gross_margin']} "
                         f"({row['gross_margin_pct']}%), credits {row['credits_and_returns']}")
        return "\n".join(lines)

    if name == "inspect_brand_pnl":
        from app.intelligence.finance.brand_pnl import build_brand_pnl
        report = await fp.compute_margins(adapter, db, company_id, dimension="brand",
                                          start=start, end=end, currency=currency)
        try:
            p = build_brand_pnl(report, settings["allocation_model"])
        except ValueError:
            p = build_brand_pnl(report, None)
        lines = [
            f"Brand P&L, {p['start']} to {p['end']} ({p['source_system']}, {currency}; management estimate):",
            *[e["explanation"] + f" Amount {e['amount']}." for e in p["explanations"]],
            *p["notes"],
        ]
        for row in p["rows"][:15]:
            lines.append(f"  {row['brand']}: gross margin {row['gross_margin']}, allocated {row['allocated_costs']}, "
                         f"brand profit {row['brand_profit']}")
        return "\n".join(lines)
    return f"[UNKNOWN TOOL] '{name}' is not recognized."
