"""
Veteran Cross-Department COO Intelligence & Read-Only Department Tools.

Equips Lola with a wholesale importer & three-tier distribution
executive's cross-department diagnostic synthesis and read-only drilldown
tools across:
  1. CEO / Strategy, Revenue Concentration & NBWA Industry Benchmarks
  2. CFO / Customer Balance Exposure, Implied DSO, AR Aging & Collections
  3. VP Sales / Account Health Cadence & Tier A/B/C Mix
  4. VP Supply Chain / Case Cover vs. 6-12 Week Overseas Container Lead Times
  5. Pricing / Gross Margin Waterfall vs. NBWA Benchmarks & Landed-Cost Guardrail
  6. Logistics / Container & Customs Control Tower (when LOGISTICS_ENABLED)
  7. Regulatory / Three-Tier TTB, COLA, FDA & State Liquor Registry (when COMPLIANCE_ENABLED)

All monetary and percentage calculations use exact Decimal arithmetic.
Every read-only tool enforces strict role-based access control (RBAC), tenant
scoping, module switches, and prompt-injection untrusted-data framing.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterator, Mapping, Optional, Sequence

from app.connectors.errors import NOT_CONNECTED_FOR_LOLA, quickbooks_is_missing

log = logging.getLogger(__name__)

# NBWA / Wholesale Distribution Reference Benchmarks (external yardsticks only)
NBWA_DSO_AVG_DAYS = Decimal("32.0")
NBWA_DSO_TOP_QUARTILE_DAYS = Decimal("21.0")
NBWA_GROSS_MARGIN_AVG_PCT = Decimal("24.0")
NBWA_GROSS_MARGIN_TOP_QUARTILE_PCT = Decimal("28.0")
CONTAINER_LEAD_TIME_MIN_WEEKS = Decimal("6.0")
CONTAINER_LEAD_TIME_MAX_WEEKS = Decimal("12.0")
CRITICAL_STOCK_WEEKS = Decimal("2.0")
TIER_A_ANNUAL_REVENUE = Decimal("50000.00")
TIER_B_ANNUAL_REVENUE = Decimal("20000.00")

_ACTIVE_TOOL_RUNTIME: contextvars.ContextVar[Optional["VeteranToolRuntime"]] = (
    contextvars.ContextVar("veteran_tool_runtime", default=None)
)


def get_active_tool_runtime() -> Optional["VeteranToolRuntime"]:
    """Return the per-request VeteranToolRuntime bound to this async context, if any."""
    return _ACTIVE_TOOL_RUNTIME.get()


@contextlib.contextmanager
def veteran_tool_scope(runtime: Optional["VeteranToolRuntime"]) -> Iterator[None]:
    """Bind a VeteranToolRuntime for the duration of a chat turn."""
    token = _ACTIVE_TOOL_RUNTIME.set(runtime)
    try:
        yield
    finally:
        _ACTIVE_TOOL_RUNTIME.reset(token)


def _to_decimal(value: object) -> Optional[Decimal]:
    """Parse a finite Decimal without accepting booleans, NaN, or Infinity."""
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return dec if dec.is_finite() else None


def _fmt_money(dec: Decimal) -> str:
    quantized = dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{quantized:,.2f}"


def _fmt_pct(dec: Decimal) -> str:
    quantized = dec.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{quantized}"


def _read_attr_or_key(record: object, key: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        val = record.get(key, default)
        return default if val is None else val
    val = getattr(record, key, default)
    return default if val is None else val


def _as_date(value: object) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


# ─── Pure In-Memory Cross-Department Diagnostics (Zero Extra I/O) ─────────────


def compute_cross_department_diagnostics(
    *,
    customers: Sequence[object] = (),
    billable_invoices: Sequence[Mapping[str, Any]] = (),
    account_snapshots: Sequence[Mapping[str, Any]] = (),
    raw_inventory: Sequence[Mapping[str, Any]] = (),
    as_of: Optional[date] = None,
    include_cost_and_margins: bool = True,
) -> dict[str, Any]:
    """
    Synthesize deterministic cross-department veteran COO signals from already-fetched
    in-memory records using exact Decimal arithmetic (no extra DB or connector calls).
    """
    today = as_of or date.today()
    diagnostics: dict[str, Any] = {"as_of": today.isoformat()}

    # 1. Executive 90d & 365d Gross Billed Run-Rate, Tier A/B/C Mix & Concentration
    if billable_invoices:
        start_90 = today - timedelta(days=89)
        start_365 = today - timedelta(days=364)
        billed_90 = Decimal("0.00")
        count_90 = 0
        billed_365 = Decimal("0.00")
        count_365 = 0
        by_cust_365: dict[str, Decimal] = {}
        cust_names: dict[str, str] = {}

        for c in customers:
            cid = str(_read_attr_or_key(c, "qb_id", "") or "")
            cname = str(_read_attr_or_key(c, "name", "") or "")
            if cid and cname:
                cust_names[cid] = cname

        for row in billable_invoices:
            inv_date = _as_date(row.get("date"))
            total = _to_decimal(row.get("total"))
            if inv_date is None or total is None or total < 0:
                continue
            if start_365 <= inv_date <= today:
                billed_365 += total
                count_365 += 1
                cid = str(row.get("customer_id") or "")
                if cid:
                    by_cust_365[cid] = by_cust_365.get(cid, Decimal("0.00")) + total
                    if row.get("customer_name") and cid not in cust_names:
                        cust_names[cid] = str(row["customer_name"])
            if start_90 <= inv_date <= today:
                billed_90 += total
                count_90 += 1

        ranked = sorted(by_cust_365.items(), key=lambda kv: (-kv[1], kv[0]))
        tier_a = sum(1 for _, rev in ranked if rev >= TIER_A_ANNUAL_REVENUE)
        tier_b = sum(
            1 for _, rev in ranked if TIER_B_ANNUAL_REVENUE <= rev < TIER_A_ANNUAL_REVENUE
        )
        tier_c = sum(1 for _, rev in ranked if Decimal("0") < rev < TIER_B_ANNUAL_REVENUE)

        top1_share_pct: Optional[Decimal] = None
        top3_share_pct: Optional[Decimal] = None
        if billed_365 > 0 and ranked:
            top1_share_pct = (ranked[0][1] / billed_365) * Decimal("100")
            top3_sum = sum((rev for _, rev in ranked[:3]), Decimal("0.00"))
            top3_share_pct = (top3_sum / billed_365) * Decimal("100")

        diagnostics["executive_sales"] = {
            "gross_billed_90d": billed_90,
            "invoice_count_90d": count_90,
            "gross_billed_365d": billed_365,
            "invoice_count_365d": count_365,
            "tier_counts_365d": {"tier_a_50k_plus": tier_a, "tier_b_20k_50k": tier_b, "tier_c_under_20k": tier_c},
            "top1_account_name": cust_names.get(ranked[0][0], ranked[0][0]) if ranked else None,
            "top1_concentration_pct": top1_share_pct,
            "top3_concentration_pct": top3_share_pct,
        }

    # 2. CFO Customer Balance Exposure, Credit Balances, Implied DSO & Sales×AR Cross-Check
    if customers:
        positive_total = Decimal("0.00")
        positive_accounts: list[tuple[str, str, Decimal]] = []
        credit_total_abs = Decimal("0.00")
        credit_count = 0
        unverified_count = 0

        for c in customers:
            cid = str(_read_attr_or_key(c, "qb_id", "") or "")
            cname = str(_read_attr_or_key(c, "name", "Unknown") or "Unknown")
            raw_bal = c.get("balance") if isinstance(c, Mapping) else getattr(c, "balance", None)
            bal = _to_decimal(raw_bal)
            if bal is None:
                unverified_count += 1
                continue
            if bal > 0:
                positive_total += bal
                positive_accounts.append((cid, cname, bal))
            elif bal < 0:
                credit_total_abs += abs(bal)
                credit_count += 1

        positive_accounts.sort(key=lambda item: (-item[2], item[1]))

        snap_by_name = {
            str(s.get("name")): s
            for s in account_snapshots
            if isinstance(s, Mapping) and s.get("name")
        }
        at_risk_with_open_balance = []
        for _cid, cname, bal in positive_accounts:
            snap = snap_by_name.get(cname)
            status = snap.get("health_status") if snap else None
            if status in ("slowing", "at_risk", "dormant"):
                at_risk_with_open_balance.append(
                    {
                        "name": cname,
                        "health_status": status,
                        "open_balance": bal,
                        "last_order_date": snap.get("last_order_date") if snap else None,
                    }
                )

        implied_dso_days: Optional[Decimal] = None
        working_capital_vs_nbwa_avg: Optional[Decimal] = None
        billed_365_val = (
            diagnostics.get("executive_sales", {}).get("gross_billed_365d")
            if isinstance(diagnostics.get("executive_sales"), dict)
            else None
        )
        if (
            isinstance(billed_365_val, Decimal)
            and billed_365_val > 0
            and unverified_count == 0
        ):
            implied_dso_days = (positive_total / billed_365_val) * Decimal("365")
            if implied_dso_days > NBWA_DSO_AVG_DAYS:
                daily_billed = billed_365_val / Decimal("365")
                working_capital_vs_nbwa_avg = (implied_dso_days - NBWA_DSO_AVG_DAYS) * daily_billed

        diagnostics["ar_exposure"] = {
            "total_positive_customer_balance": positive_total,
            "positive_balance_accounts_count": len(positive_accounts),
            "top_open_balances": [
                {"name": cname, "balance": bal} for _cid, cname, bal in positive_accounts[:5]
            ],
            "credit_balance_accounts_count": credit_count,
            "total_credit_balance_abs": credit_total_abs,
            "unverified_balance_accounts_count": unverified_count,
            "implied_dso_days": implied_dso_days,
            "working_capital_tied_above_nbwa_32d": working_capital_vs_nbwa_avg,
            "at_risk_with_open_balance": at_risk_with_open_balance[:5],
        }

    # 3. VP Supply Chain: 6-12 Week Overseas Container Lead-Time Window & Pricing Margins
    if raw_inventory:
        critical_skus: list[dict[str, Any]] = []
        lead_time_window_skus: list[dict[str, Any]] = []
        valued_inventory_cost = Decimal("0.00")
        valued_sku_count = 0
        margin_rows: list[dict[str, Any]] = []

        for item in raw_inventory:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("product_name") or item.get("sku") or "Unnamed SKU")
            qty_dec = _to_decimal(item.get("total_qty"))
            weeks_dec = _to_decimal(item.get("weeks_remaining"))
            status = str(item.get("stock_status") or "")

            if status in ("out_of_stock", "critical") or (
                weeks_dec is not None and weeks_dec <= CRITICAL_STOCK_WEEKS
            ):
                critical_skus.append(
                    {"product_name": name, "total_qty": qty_dec, "weeks_remaining": weeks_dec}
                )
            elif weeks_dec is not None and CRITICAL_STOCK_WEEKS < weeks_dec < CONTAINER_LEAD_TIME_MIN_WEEKS:
                lead_time_window_skus.append(
                    {"product_name": name, "total_qty": qty_dec, "weeks_remaining": weeks_dec}
                )

            if include_cost_and_margins:
                price_dec = _to_decimal(item.get("unit_price"))
                cost_dec = _to_decimal(item.get("purchase_cost"))
                if qty_dec is not None and qty_dec >= 0 and cost_dec is not None and cost_dec > 0:
                    valued_inventory_cost += qty_dec * cost_dec
                    valued_sku_count += 1
                if price_dec is not None and price_dec > 0 and cost_dec is not None and cost_dec > 0:
                    margin_pct = ((price_dec - cost_dec) / price_dec) * Decimal("100")
                    margin_rows.append(
                        {
                            "product_name": name,
                            "unit_price": price_dec,
                            "purchase_cost": cost_dec,
                            "gross_margin_pct": margin_pct,
                            "below_nbwa_24pct": margin_pct < NBWA_GROSS_MARGIN_AVG_PCT,
                        }
                    )

        diagnostics["supply_chain_lead_time"] = {
            "critical_under_2w_count": len(critical_skus),
            "inside_6_to_12w_container_window_count": len(lead_time_window_skus),
            "critical_skus": critical_skus[:6],
            "lead_time_window_skus": lead_time_window_skus[:6],
            "valued_inventory_purchase_cost": valued_inventory_cost if valued_sku_count > 0 else None,
            "valued_sku_count": valued_sku_count,
        }

        if margin_rows:
            margin_rows.sort(key=lambda r: (r["gross_margin_pct"], r["product_name"]))
            avg_margin = sum((r["gross_margin_pct"] for r in margin_rows), Decimal("0.0")) / Decimal(
                str(len(margin_rows))
            )
            below_avg = [r for r in margin_rows if r["below_nbwa_24pct"]]
            diagnostics["pricing_margins"] = {
                "costed_sku_count": len(margin_rows),
                "simple_avg_gross_margin_pct": avg_margin,
                "below_nbwa_24pct_count": len(below_avg),
                "lowest_margin_skus": margin_rows[:5],
            }

    return diagnostics


def summarize_veteran_cross_department(diagnostics: Mapping[str, Any]) -> str:
    """Render deterministic cross-department veteran COO intelligence into plain text."""
    if not isinstance(diagnostics, Mapping):
        return ""

    lines: list[str] = []
    exec_sales = diagnostics.get("executive_sales")
    if isinstance(exec_sales, Mapping):
        b365 = exec_sales.get("gross_billed_365d")
        b90 = exec_sales.get("gross_billed_90d")
        if isinstance(b365, Decimal) and isinstance(b90, Decimal):
            tiers = exec_sales.get("tier_counts_365d") or {}
            lines.append(
                f"  Executive run-rate for the last 90 and 365 days (invoices only: credits are NOT subtracted, and it "
                f"is NOT a calendar month, quarter or year; NOT recognized revenue): "
                f"90d=${_fmt_money(b90)} ({exec_sales.get('invoice_count_90d', 0)} invoices); "
                f"365d=${_fmt_money(b365)} ({exec_sales.get('invoice_count_365d', 0)} invoices). "
                f"365d account tiers: Tier A (>=$50k)={tiers.get('tier_a_50k_plus', 0)}, "
                f"Tier B ($20k-$50k)={tiers.get('tier_b_20k_50k', 0)}, "
                f"Tier C (<$20k)={tiers.get('tier_c_under_20k', 0)}."
            )
            top1_pct = exec_sales.get("top1_concentration_pct")
            top3_pct = exec_sales.get("top3_concentration_pct")
            if isinstance(top1_pct, Decimal) and isinstance(top3_pct, Decimal):
                conc_flag = " [HIGH CONCENTRATION RISK]" if top1_pct >= Decimal("25.0") else ""
                lines.append(
                    f"  Revenue concentration (365d billed): top account "
                    f"({exec_sales.get('top1_account_name')})={_fmt_pct(top1_pct)}%, "
                    f"top 3 accounts={_fmt_pct(top3_pct)}%{conc_flag}."
                )

    ar = diagnostics.get("ar_exposure")
    if isinstance(ar, Mapping):
        pos_total = ar.get("total_positive_customer_balance")
        if isinstance(pos_total, Decimal):
            ar_line = (
                f"  Customer balance exposure (QuickBooks customer headers, NOT GL-reconciled AR): "
                f"${_fmt_money(pos_total)} positive balance across "
                f"{ar.get('positive_balance_accounts_count', 0)} account(s)"
            )
            credit_cnt = ar.get("credit_balance_accounts_count", 0)
            credit_abs = ar.get("total_credit_balance_abs")
            if credit_cnt and isinstance(credit_abs, Decimal):
                ar_line += (
                    f"; {credit_cnt} account(s) hold credit balances totaling "
                    f"-${_fmt_money(credit_abs)} (kept separate, never netted)"
                )
            unver = ar.get("unverified_balance_accounts_count", 0)
            if unver:
                ar_line += f"; {unver} account(s) have unverified/non-numeric balances"
            lines.append(ar_line + ".")

            top_open = ar.get("top_open_balances") or []
            if top_open:
                lines.append(
                    "  Largest positive customer balances: "
                    + "; ".join(
                        f"{row['name']}: ${_fmt_money(row['balance'])}"
                        for row in top_open
                        if isinstance(row.get("balance"), Decimal)
                    )
                )

            dso = ar.get("implied_dso_days")
            if isinstance(dso, Decimal):
                wc = ar.get("working_capital_tied_above_nbwa_32d")
                wc_note = (
                    f" (~${_fmt_money(wc)} tied up above the 32.0d NBWA average)"
                    if isinstance(wc, Decimal) and wc > 0
                    else " (at or better than the 32.0d NBWA industry average; top quartile is 21.0d)"
                )
                lines.append(
                    f"  Header-implied DSO benchmark check: ~{_fmt_pct(dso)} days{wc_note} "
                    "[indicative header ratio, not GL-reconciled DSO]."
                )

            cross_risk = ar.get("at_risk_with_open_balance") or []
            if cross_risk:
                lines.append(
                    "  [CROSS-DEPT SALES x AR ALERT] Slowing/at-risk/dormant accounts carrying open balances "
                    "(coordinate AR collection & credit check before extending terms; DRAFT AND WAIT for outreach): "
                    + "; ".join(
                        f"{r['name']} ({r['health_status']}, balance=${_fmt_money(r['open_balance'])})"
                        for r in cross_risk
                        if isinstance(r.get("open_balance"), Decimal)
                    )
                )

    sc = diagnostics.get("supply_chain_lead_time")
    if isinstance(sc, Mapping):
        crit_cnt = sc.get("critical_under_2w_count", 0)
        win_cnt = sc.get("inside_6_to_12w_container_window_count", 0)
        valued = sc.get("valued_inventory_purchase_cost")
        if crit_cnt or win_cnt or isinstance(valued, Decimal):
            sc_parts = []
            if crit_cnt:
                sc_parts.append(
                    f"{crit_cnt} SKU(s) <=2.0 weeks cover (cannot be saved by a new 6-12 week overseas container; "
                    "check inbound containers/POs and protect allocation for current Tier-A payers)"
                )
            if win_cnt:
                sc_parts.append(
                    f"{win_cnt} SKU(s) between 2.0 and 6.0 weeks cover (inside the 6-12 week container reorder window; "
                    "verify open supplier PO or draft reorder now)"
                )
            if isinstance(valued, Decimal):
                sc_parts.append(
                    f"on-hand inventory purchase-cost basis=${_fmt_money(valued)} across "
                    f"{sc.get('valued_sku_count', 0)} costed SKU(s) (excludes unverified landed freight/duty/FET)"
                )
            lines.append("  Supply chain & container lead-time check: " + "; ".join(sc_parts) + ".")

    pm = diagnostics.get("pricing_margins")
    if isinstance(pm, Mapping):
        avg_m = pm.get("simple_avg_gross_margin_pct")
        if isinstance(avg_m, Decimal):
            below_cnt = pm.get("below_nbwa_24pct_count", 0)
            low_list = pm.get("lowest_margin_skus") or []
            low_desc = "; ".join(
                f"{r['product_name']}: {_fmt_pct(r['gross_margin_pct'])}% "
                f"(price=${_fmt_money(r['unit_price'])}, purchase_cost=${_fmt_money(r['purchase_cost'])})"
                for r in low_list[:3]
            )
            lines.append(
                f"  Gross margin check (list price vs. QuickBooks purchase cost across "
                f"{pm.get('costed_sku_count', 0)} SKU(s); excludes landed freight/duties/broker/FET/billbacks): "
                f"simple SKU average={_fmt_pct(avg_m)}% vs. NBWA 24.0% avg / 28.0% top quartile; "
                f"{below_cnt} SKU(s) below 24.0% ({low_desc})."
            )

    if not lines:
        return ""
    return "[Cross-Department Veteran COO Synthesis]\n" + "\n".join(lines)


# ─── Multi-Department Question Detector (Bilingual EN/ES) ─────────────────────

_EXECUTIVE_KEYWORDS = (
    "cross-department",
    "cross department",
    "across departments",
    "all departments",
    "full business",
    "executive briefing",
    "coo briefing",
    "board update",
    "working capital",
    "cash to cash",
    "biggest risks",
    "red flags",
    "what should i focus on",
    "panorama completo",
    "todos los departamentos",
    "resumen ejecutivo",
    "capital de trabajo",
)

_DEPT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "inventory": (
        "inventory", "stock", "cases", "sku", "depletion", "out of stock",
        "reorder", "warehouse", "3pl", "lead time", "inventario", "cajas",
        "agotado", "almacen", "almacén", "reorden",
    ),
    "accounts": (
        "account", "accounts", "customer", "customers", "dormant", "slowing",
        "at risk", "at-risk", "churn", "tier a", "buyer", "cuenta", "cuentas",
        "cliente", "clientes", "inactivo",
    ),
    "ar_finance": (
        "receivable", "receivables", "aging", "overdue", "past due", "past-due",
        "collection", "collections", "dso", "credit limit", "credit hold",
        "dispute", "disputed", "open balance", "owe", "owes", "cobranza",
        "vencid", "saldo", "cuentas por cobrar",
    ),
    "pricing": (
        "margin", "margins", "pricing", "price", "landed cost", "billback",
        "discount", "markup", "cogs", "margen", "márgenes", "precio", "costo",
    ),
    "logistics": (
        "container", "containers", "shipment", "shipments", "customs", "eta",
        "vessel", "port", "demurrage", "detention", "drayage", "freight",
        "contenedor", "embarque", "aduana", "flete",
    ),
    "compliance": (
        "compliance", "ttb", "cola", "colas", "license", "licenses", "permit",
        "permits", "fda", "regulator", "regulatory", "liquor authority",
        "price posting", "three-tier", "three tier", "licencia", "permiso",
        "cumplimiento", "regulatorio", "organic", "orgánico", "organico", "hemp", "excise", "brand registration",
    ),
}


def detect_secondary_departments(message: str, primary_intent: str) -> set[str]:
    """Identify additional departments referenced in a cross-department or COO query."""
    lowered = (message or "").casefold()
    matched: set[str] = set()

    if any(kw in lowered for kw in _EXECUTIVE_KEYWORDS) or primary_intent == "general_question":
        if any(kw in lowered for kw in _EXECUTIVE_KEYWORDS):
            matched.update({"inventory", "accounts", "ar_finance", "pricing", "logistics", "compliance"})

    for dept, keywords in _DEPT_KEYWORDS.items():
        if any(kw in lowered for kw in keywords):
            matched.add(dept)

    # Remove slices already covered by the primary intent so we never duplicate sections.
    covered_by_primary = {
        "inventory_check": {"inventory"},
        "account_status": {"accounts"},
        "sales_report": {"accounts"},
        "general_question": {"accounts", "inventory"},
        "customs_status": {"logistics"},
        "compliance_check": {"compliance"},
        "receivables_aging": {"ar_finance"},
        "collections_priority": {"ar_finance"},
    }
    matched -= covered_by_primary.get(primary_intent, set())
    return matched


# ─── Read-Only Veteran Department Tools (RBAC + Module-Switch Enforced) ───────


_ALL_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "inspect_account_deep_dive": {
        "name": "inspect_account_deep_dive",
        "description": (
            "Read-only VP Sales & Account Health lookup. Inspects a specific customer/account "
            "(or top slowing/at-risk/dormant accounts when account_query is 'overview') using "
            "verified 365-day QuickBooks invoice headers, health score, order cycle, 30d/90d trends, "
            "and current QuickBooks balance."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "account_query": {
                    "type": "string",
                    "description": "Account/customer name to inspect, or 'overview' for all accounts needing attention.",
                }
            },
            "required": ["account_query"],
        },
    },
    "inspect_ar_aging_and_collections": {
        "name": "inspect_ar_aging_and_collections",
        "description": (
            "Read-only CFO / Accounts Receivable & Credit Control lookup. Summarizes exact Decimal "
            "QuickBooks customer positive balances, separate credit balances, slowing/dormant accounts "
            "carrying open balances, and aged open-invoice buckets when invoice currency & due dates "
            "are present. Never sends dunning communications (DRAFT AND WAIT required)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "confirmed_currency": {
                    "type": "string",
                    "description": "Optional 3-letter ISO currency code ONLY if explicitly confirmed by the user (e.g. 'USD'). Omit if not explicitly confirmed.",
                }
            },
        },
    },
    "inspect_inventory_and_reorder_risk": {
        "name": "inspect_inventory_and_reorder_risk",
        "description": (
            "Read-only VP Supply Chain & Warehouse case inventory lookup. Reports out-of-stock, "
            "critical (<2 weeks), and container-window (<6 weeks vs. 6-12 week ocean lead time) SKUs, "
            "plus unassessed sell-through items."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "focus_filter": {
                    "type": "string",
                    "enum": ["all", "at_risk_only"],
                    "description": "Use 'at_risk_only' for critical/low/container-window items or 'all' for full summary.",
                }
            },
        },
    },
    "inspect_pricing_and_margin_benchmarks": {
        "name": "inspect_pricing_and_margin_benchmarks",
        "description": (
            "Read-only Pricing & Gross Margin desk check. Evaluates SKU list price vs. QuickBooks "
            "purchase cost using exact Decimal math against NBWA wholesale benchmarks (24% avg, 28% top quartile) "
            "and flags SKUs below target margin with explicit landed-cost caveats."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "target_margin_pct": {
                    "type": "number",
                    "description": "Target gross margin percentage threshold (default 24.0 for NBWA wholesale average).",
                }
            },
        },
    },
    "inspect_logistics_shipments": {
        "name": "inspect_logistics_shipments",
        "description": (
            "Read-only Logistics & Container Control Tower lookup. Queries recorded tenant shipment "
            "events, container numbers, linked POs, customs/port status, and separates verified milestones "
            "from unverified email-parsed ETAs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "Specific shipment, container number, PO, delay, or customs question.",
                }
            },
            "required": ["question"],
        },
    },
    "inspect_compliance_readiness": {
        "name": "inspect_compliance_readiness",
        "description": (
            "Read-only Three-Tier Regulatory & Compliance Officer lookup. Checks the company's Lion BI "
            "compliance registry for federal TTB permits, state liquor licenses, COLAs, brand/distributor "
            "registrations, setup completeness, and 90-day renewal alerts (registry records only, not regulator certification). Also returns the official rules that match the "
            "question: alcohol tax rates and filing dates, brand registration, gifts and discounts to retailers, FDA, organic and hemp."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"question": {"type": "string", "description": "The user's compliance question, in their words."}},
        },
    },
}


class VeteranToolRuntime:
    """
    Per-request, RBAC-gated, tenant-scoped read-only tool executor for Lola.
    Caches connector fetches within a single turn to avoid duplicate QBO/QBD calls.
    """

    def __init__(self, *, user: dict, adapter: Any, db: Any):
        self.user = user or {}
        self.adapter = adapter
        self.db = db
        self._customers_cache: Optional[list] = None
        self._invoices_365_cache: Optional[list] = None
        self._inventory_cache: Optional[list] = None
        self._drafts_saved = 0
        self._sales_reader: Any = None

    @property
    def role(self) -> str:
        return str(self.user.get("role") or "viewer")

    def authorized_tool_names(self) -> list[str]:
        """Return only the read-only tools permitted for this caller's RBAC role & server switches."""
        from app.config import get_settings

        cfg = get_settings()
        role = self.role
        allowed: list[str] = []

        if role in {"owner", "manager"}:
            if self.adapter is not None:
                allowed.extend(
                    [
                        "inspect_account_deep_dive",
                        "inspect_ar_aging_and_collections",
                        "inspect_inventory_and_reorder_risk",
                        "inspect_pricing_and_margin_benchmarks",
                    ]
                )
            if cfg.logistics_enabled and self.db is not None:
                allowed.append("inspect_logistics_shipments")
            if cfg.compliance_enabled and self.db is not None:
                allowed.append("inspect_compliance_readiness")
            # Owner leadership tools (goals, watch items, what-if, bottlenecks, health).
            from app.leadership.chat_tools import tool_names_for

            allowed.extend(tool_names_for(role, has_db=self.db is not None))
        elif role == "sales_rep":
            # Strict RBAC isolation: sales reps may ONLY inspect inventory availability.
            if self.adapter is not None:
                allowed.append("inspect_inventory_and_reorder_risk")
        elif role in {"finance_controller", "ar_specialist"}:
            if self.adapter is not None:
                allowed.append("inspect_ar_aging_and_collections")
        elif role == "pricing_billbacks":
            if self.adapter is not None:
                allowed.append("inspect_pricing_and_margin_benchmarks")

        # Read-only finance planning tools, gated by exact finance scopes.
        from app.ai.finance_tools import authorized_finance_tools
        allowed.extend(authorized_finance_tools(role, has_adapter=self.adapter is not None))

        # Pricing & cost tools (app.ai.pricing_tools): owner, manager, pricing_billbacks.
        from app.ai.pricing_tools import authorized_pricing_tools

        allowed.extend(authorized_pricing_tools(
            role, has_adapter=self.adapter is not None, has_db=self.db is not None,
        ))

        from app.ai import brand_portfolio_tools

        allowed.extend(brand_portfolio_tools.authorized(role, self.adapter, self.db))
        from app.ai import sales_lookup_tools

        allowed.extend(sales_lookup_tools.authorized(role, self.adapter, self.db))
        from app.ai import bill_back_tools

        allowed.extend(bill_back_tools.authorized(role, self.db))
        from app.ai import draft_tools

        allowed.extend(draft_tools.authorized(role, self.db))
        from app.ai import email_tools

        allowed.extend(email_tools.authorized(role, self.adapter))
        if role in {"owner", "manager"} and self.db is not None and self.user.get("company_id"):
            allowed.append(email_tools.ACTIONS)
        return allowed

    def tool_schemas(self) -> list[dict[str, Any]]:
        from app.ai.brand_portfolio_tools import TOOL_SCHEMAS as brand_schemas
        from app.ai.bill_back_tools import TOOL_SCHEMAS as bill_back_schemas
        from app.ai.draft_tools import TOOL_SCHEMAS as draft_schemas
        from app.ai.email_tools import TOOL_SCHEMAS as email_schemas
        from app.ai.finance_tools import FINANCE_TOOL_SCHEMAS
        from app.ai.pricing_tools import PRICING_TOOL_SCHEMAS
        from app.ai.sales_lookup_tools import TOOL_SCHEMAS as sales_lookup_schemas
        from app.leadership.chat_tools import TOOL_SCHEMAS as _LEADERSHIP_SCHEMAS

        schemas = {
            **_ALL_TOOL_SCHEMAS, **FINANCE_TOOL_SCHEMAS, **PRICING_TOOL_SCHEMAS, **brand_schemas,
            **_LEADERSHIP_SCHEMAS, **bill_back_schemas, **draft_schemas, **email_schemas,
            **sales_lookup_schemas,
        }
        return [schemas[name] for name in self.authorized_tool_names()]

    async def _get_customers_and_invoices_365(self) -> tuple[list, list]:
        from app.connectors.unified_adapter import read_invoice_summaries

        if self._customers_cache is None:
            self._customers_cache = list(await self.adapter.get_all_customers())
        if self._invoices_365_cache is None:
            self._invoices_365_cache = list(await read_invoice_summaries(self.adapter, 365))
        return self._customers_cache, self._invoices_365_cache

    async def _get_inventory(self) -> list:
        if self._inventory_cache is None:
            self._inventory_cache = list(await self.adapter.get_inventory_merged())
        return self._inventory_cache

    async def execute(self, tool_name: str, tool_input: Optional[Mapping[str, Any]] = None) -> str:
        """Execute an authorized read-only department tool; fail closed on RBAC or source errors."""
        params = dict(tool_input or {})
        if tool_name not in self.authorized_tool_names():
            return (
                f"[ACCESS DENIED] Tool '{tool_name}' is not authorized for role '{self.role}' "
                "or is disabled on this server. Do not infer or guess restricted records."
            )
        from app.ai import brand_portfolio_tools

        if tool_name in brand_portfolio_tools.TOOL_SCHEMAS:
            return await brand_portfolio_tools.execute(
                tool_name, params, user=self.user, adapter=self.adapter, db=self.db,
            )
        from app.ai import bill_back_tools

        if tool_name in bill_back_tools.TOOL_SCHEMAS:
            return bill_back_tools.execute(params, user=self.user, db=self.db)
        from app.ai import draft_tools

        if tool_name in draft_tools.TOOL_SCHEMAS:
            self._drafts_saved += 1
            if self._drafts_saved > draft_tools.MAX_DRAFTS_PER_ANSWER:
                return "[NOT SAVED] Only a few drafts can be saved per answer. Ask the user to continue in the next message."
            try:
                return await draft_tools.execute(tool_name, params, user=self.user, db=self.db, inventory=self._get_inventory)
            except Exception as exc:
                log.warning("Draft tool unavailable: %s", type(exc).__name__)
                return "[NOT SAVED] The draft could not be saved. Say so; do not claim it exists."
        from app.ai import email_tools

        if tool_name == email_tools.ACTIONS:
            return email_tools.read_actions(params, self.user, self.db)
        if tool_name == email_tools.READ:
            return await email_tools.execute(params, adapter=self.adapter)
        from app.ai import sales_lookup_tools

        try:
            if tool_name in sales_lookup_tools.TOOL_SCHEMAS:
                if self._sales_reader is None:
                    self._sales_reader = sales_lookup_tools.SalesReader(
                        self.adapter, self.db, str(self.user["company_id"]))
                return await sales_lookup_tools.run(tool_name, params, user=self.user, adapter=self.adapter,
                                                    db=self.db, reader=self._sales_reader)
            if tool_name == "inspect_account_deep_dive":
                return await self._tool_account_deep_dive(str(params.get("account_query") or "overview"))
            if tool_name == "inspect_ar_aging_and_collections":
                currency = params.get("confirmed_currency")
                return await self._tool_ar_aging(
                    str(currency).strip().upper() if isinstance(currency, str) and currency.strip() else None
                )
            if tool_name == "inspect_inventory_and_reorder_risk":
                return await self._tool_inventory(str(params.get("focus_filter") or "all"))
            if tool_name == "inspect_pricing_and_margin_benchmarks":
                target = _to_decimal(params.get("target_margin_pct")) or NBWA_GROSS_MARGIN_AVG_PCT
                return await self._tool_pricing_margins(target)
            if tool_name == "inspect_logistics_shipments":
                return self._tool_logistics(str(params.get("question") or "shipment overview"))
            if tool_name == "inspect_compliance_readiness":
                return await self._tool_compliance(str(params.get("question") or ""))
            from app.leadership.chat_tools import TOOL_SCHEMAS as _LEADERSHIP_SCHEMAS

            if tool_name in _LEADERSHIP_SCHEMAS:
                from app.leadership.chat_tools import execute as _leadership_execute

                return await _leadership_execute(
                    tool_name, params, user=self.user, db=self.db, adapter=self.adapter,
                )
            from app.ai.finance_tools import FINANCE_TOOL_SCHEMAS, execute_finance_tool
            if tool_name in FINANCE_TOOL_SCHEMAS:
                return await execute_finance_tool(
                    tool_name, params, user=self.user, adapter=self.adapter, db=self.db,
                )
            from app.ai.pricing_tools import PRICING_TOOL_SCHEMAS, run_pricing_tool

            if tool_name in PRICING_TOOL_SCHEMAS:
                return await run_pricing_tool(
                    tool_name, params, user=self.user, adapter=self.adapter, db=self.db, today=date.today(),
                )
        except Exception as exc:
            log.warning("Veteran tool '%s' unavailable: %s", tool_name, type(exc).__name__)
            if quickbooks_is_missing(exc):
                return NOT_CONNECTED_FOR_LOLA
            return (
                f"[SOURCE UNAVAILABLE] Verified records for '{tool_name}' could not be retrieved. "
                "State clearly that the source is temporarily unavailable and do not invent figures."
            )
        return f"[UNKNOWN TOOL] '{tool_name}' is not recognized."

    async def _tool_account_deep_dive(self, account_query: str) -> str:
        from app.ai.data_summarizer import summarize_account, summarize_accounts_overview
        from app.api.accounts import _field
        from app.api.chat import _account_snapshot, _match_accounts, _validated_account_rows

        customers, invoices = await self._get_customers_and_invoices_365()
        _billable, by_customer = _validated_account_rows(customers, invoices)

        if account_query.strip().lower() not in ("", "overview", "all", "all accounts"):
            matches = _match_accounts(customers, account_query)
            if len(matches) == 1:
                customer = matches[0]
                cid = _field(customer, "qb_id")
                acct_invoices = by_customer.get(cid, [])
                snap = _account_snapshot(customer, acct_invoices)
                recent = [
                    {"order_date": r["date"], "total_amount": r["total"]}
                    for r in sorted(acct_invoices, key=lambda row: (row["date"], row["id"]))[-5:]
                ]
                return summarize_account(snap, recent)
            if len(matches) > 1:
                names = [_field(c, "name") for c in matches[:8]]
                return (
                    "Multiple accounts match that query: "
                    + ", ".join(str(n) for n in names)
                    + ". Ask the user which specific account they mean."
                )

        accounts = []
        for customer in customers:
            try:
                snap = _account_snapshot(customer, by_customer.get(_field(customer, "qb_id"), []))
                accounts.append(
                    {
                        "name": snap["name"],
                        "health_status": snap["health_status"],
                        "health_score": snap["health_score"],
                        "current_balance": snap.get("current_balance"),
                        "last_order_date": snap.get("last_order_date"),
                    }
                )
            except (ValueError, TypeError, ArithmeticError):
                accounts.append(
                    {"name": _field(customer, "name"), "health_status": "unknown", "health_score": None}
                )
        return summarize_accounts_overview(accounts)

    async def _tool_ar_aging(self, confirmed_currency: Optional[str]) -> str:
        from app.ai.data_summarizer import summarize_receivables_aging
        from app.api.accounts import _field
        from app.api.chat import _account_snapshot, _validated_account_rows
        from app.connectors.unified_adapter import read_invoice_summaries
        from app.intelligence.collections import prioritize_ar_collections
        from app.intelligence.receivables import age_invoice_balances

        customers, invoices_365 = await self._get_customers_and_invoices_365()
        billable, by_customer = _validated_account_rows(customers, invoices_365)
        snapshots = []
        for c in customers:
            try:
                snapshots.append(_account_snapshot(c, by_customer.get(_field(c, "qb_id"), [])))
            except (ValueError, TypeError, ArithmeticError):
                pass

        diag = compute_cross_department_diagnostics(
            customers=customers,
            billable_invoices=billable,
            account_snapshots=snapshots,
        )
        parts = [summarize_veteran_cross_department({"ar_exposure": diag.get("ar_exposure")})]

        # Attempt full open-invoice aging ONLY when currency is explicitly confirmed or present on invoices.
        today = date.today()
        tenant_id = str(self.user.get("company_id") or "")
        full_days = (today - date(1990, 1, 1)).days
        all_invoices = list(await read_invoice_summaries(self.adapter, full_days))

        observed_currencies = {
            str(_read_attr_or_key(inv, "currency", "")).strip().upper()
            for inv in all_invoices
            if str(_read_attr_or_key(inv, "currency", "")).strip()
        }
        effective_currency = confirmed_currency or (
            next(iter(observed_currencies)) if len(observed_currencies) == 1 else None
        )

        if effective_currency and len(effective_currency) == 3 and effective_currency.isalpha():
            now_utc = datetime.now(timezone.utc)
            customer_names = {
                str(_field(c, "qb_id")): str(_field(c, "name") or _field(c, "qb_id"))
                for c in customers
                if _field(c, "qb_id")
            }
            valid_rows: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            skipped = 0
            for inv in all_invoices:
                sid = str(_read_attr_or_key(inv, "qb_id") or _read_attr_or_key(inv, "id") or "").strip()
                cid = str(_read_attr_or_key(inv, "customer_id") or "").strip()
                if not sid or not cid or sid in seen_ids:
                    skipped += 1
                    continue
                row = {
                    "tenant_id": tenant_id,
                    "source_connection_id": "quickbooks",
                    "source_invoice_id": sid,
                    "source_ref": f"quickbooks:invoice:{sid}",
                    "customer_id": cid,
                    "date": _read_attr_or_key(inv, "date"),
                    "due_date": _read_attr_or_key(inv, "due_date"),
                    "total": _read_attr_or_key(inv, "total"),
                    "balance": _read_attr_or_key(inv, "balance"),
                    "status": _read_attr_or_key(inv, "status"),
                    "currency": effective_currency,
                }
                try:
                    age_invoice_balances(
                        [row],
                        as_of=today,
                        tenant_id=tenant_id,
                        source_connection_id="quickbooks",
                        source_as_of=today,
                        source_observed_at=now_utc,
                        evaluated_at=now_utc,
                        source_complete=True,
                        covers_all_open_invoices=True,
                        currency_verified=True,
                        currency=effective_currency,
                    )
                except (ValueError, TypeError):
                    skipped += 1
                    continue
                seen_ids.add(sid)
                valid_rows.append(row)

            aging = age_invoice_balances(
                valid_rows,
                as_of=today,
                tenant_id=tenant_id,
                source_connection_id="quickbooks",
                source_as_of=today,
                source_observed_at=now_utc,
                evaluated_at=now_utc,
                source_complete=(skipped == 0),
                covers_all_open_invoices=True,
                currency_verified=True,
                currency=effective_currency,
            )
            collections = prioritize_ar_collections(
                aging,
                tenant_id=tenant_id,
                as_of=today,
                customer_names=customer_names,
            )
            parts.append(summarize_receivables_aging(aging, collections))
        else:
            parts.append(
                "Invoice-bucket aging note: QuickBooks invoice headers did not include a verified 3-letter "
                "ISO currency code. Report the customer-level open balances above (not GL-reconciled) and "
                "ask the user to confirm invoice currency (e.g. USD) if exact 1-30/31-60/61-90/91+ invoice "
                "aging buckets are needed."
            )

        return "\n\n".join(p for p in parts if p)

    async def _tool_inventory(self, focus_filter: str) -> str:
        from app.ai.data_summarizer import summarize_inventory
        from app.api.chat import _qty_to_status, _weeks_remaining

        raw_items = await self._get_inventory()
        enriched = []
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            status = _qty_to_status(dict(item))
            weeks = _weeks_remaining(dict(item))
            row = {
                **item,
                "product_name": item.get("product_name", ""),
                "total_qty": item.get("total_qty", 0),
                "stock_status": status,
                "weeks_remaining": weeks,
            }
            if focus_filter == "at_risk_only":
                w_dec = _to_decimal(weeks)
                if status in ("out_of_stock", "critical", "low", "unassessed") or (
                    w_dec is not None and w_dec < CONTAINER_LEAD_TIME_MIN_WEEKS
                ):
                    enriched.append(row)
            else:
                enriched.append(row)

        base_summary = summarize_inventory(enriched)
        if self.role == "sales_rep":
            return base_summary
        diag = compute_cross_department_diagnostics(
            raw_inventory=enriched,
            include_cost_and_margins=(self.role in {"owner", "manager", "pricing_billbacks"}),
        )
        sc_block = summarize_veteran_cross_department(
            {"supply_chain_lead_time": diag.get("supply_chain_lead_time")}
        )
        return f"{base_summary}\n\n{sc_block}" if sc_block else base_summary

    async def _tool_pricing_margins(self, target_margin_pct: Decimal) -> str:
        raw_items = await self._get_inventory()
        costed: list[dict[str, Any]] = []
        missing_cost_or_price = 0
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("product_name") or item.get("sku") or "Unnamed SKU")
            price = _to_decimal(item.get("unit_price"))
            cost = _to_decimal(item.get("purchase_cost"))
            qty = _to_decimal(item.get("total_qty"))
            if price is None or price <= 0 or cost is None or cost <= 0:
                missing_cost_or_price += 1
                continue
            margin_pct = ((price - cost) / price) * Decimal("100")
            costed.append(
                {
                    "product_name": name,
                    "unit_price": price,
                    "purchase_cost": cost,
                    "total_qty": qty,
                    "margin_pct": margin_pct,
                    "below_target": margin_pct < target_margin_pct,
                }
            )

        if not costed:
            return (
                f"Pricing & margin source incomplete: 0 SKUs have both selling unit_price and purchase_cost "
                f"recorded ({missing_cost_or_price} SKU(s) missing price or cost). Do not estimate margins."
            )

        costed.sort(key=lambda r: (r["margin_pct"], r["product_name"]))
        avg_margin = sum((r["margin_pct"] for r in costed), Decimal("0.0")) / Decimal(str(len(costed)))
        below = [r for r in costed if r["below_target"]]
        lines = [
            f"Source: QuickBooks item list price vs. purchase cost across {len(costed)} costed SKU(s) "
            f"({missing_cost_or_price} SKU(s) skipped due to missing price or purchase cost).",
            "Cost-basis guardrail: purchase_cost ONLY — excludes unverified ocean freight, customs duties, "
            "customs broker fees, port/drayage, marine insurance, 3PL storage, Federal Excise Tax (FET), and billbacks.",
            f"Simple SKU average gross margin: {_fmt_pct(avg_margin)}% vs. target {_fmt_pct(target_margin_pct)}% "
            "(NBWA wholesale average: 24.0%, top quartile: 28.0%).",
            f"SKUs below {_fmt_pct(target_margin_pct)}% target: {len(below)} of {len(costed)}.",
        ]
        for row in costed[:10]:
            flag = "[BELOW TARGET]" if row["below_target"] else "[OK]"
            lines.append(
                f"  {flag} {row['product_name']}: margin={_fmt_pct(row['margin_pct'])}% "
                f"(list=${_fmt_money(row['unit_price'])}, purchase_cost=${_fmt_money(row['purchase_cost'])})"
            )
        return "\n".join(lines)

    def _tool_logistics(self, question: str) -> str:
        from app.api.chat import _verified_logistics_chat_context

        return _verified_logistics_chat_context(self.user, self.db, question)

    async def _tool_compliance(self, question: str = "") -> str:
        from app.ai.data_summarizer import build_query_context
        from app.api.chat import _verified_compliance_context

        data = await _verified_compliance_context(self.user, self.db, question)
        return build_query_context("compliance_check", data)


# ─── Non-Fatal Multi-Department Context Enrichment for Authorized Execs ──────


async def enrich_cross_department_context(
    *,
    primary_intent: str,
    message: str,
    user: dict,
    adapter: Any,
    db: Any,
) -> str:
    """
    When an owner/manager asks a multi-department or COO executive question,
    proactively append authorized secondary department slices (Logistics,
    Compliance, Inventory, Accounts/Sales, Pricing/Margins, Finance Snapshot)
    non-fatally so Lola synthesizes across the whole business in a single pass.
    """
    role = str((user or {}).get("role") or "viewer")
    if role not in {"owner", "manager"}:
        return ""

    secondary = detect_secondary_departments(message, primary_intent=primary_intent)
    if not secondary:
        return ""

    from app.ai.data_summarizer import build_query_context, summarize_inventory
    from app.config import get_settings

    cfg = get_settings()
    extra_sections: list[str] = []

    # 1. Accounts & Sales + AR balance exposure if primary was inventory/compliance/logistics
    if (secondary & {"accounts", "ar_finance"}) and adapter is not None:
        try:
            from app.ai.data_summarizer import summarize_accounts_overview
            from app.api.accounts import _field
            from app.api.chat import _account_snapshot, _validated_account_rows
            from app.connectors.unified_adapter import read_invoice_summaries

            customers = list(await adapter.get_all_customers())
            invoices = list(await read_invoice_summaries(adapter, 365))
            billable, by_customer = _validated_account_rows(customers, invoices)
            full_snapshots: list[dict[str, Any]] = []
            overview_rows: list[dict[str, Any]] = []
            for customer in customers:
                try:
                    snap = _account_snapshot(customer, by_customer.get(_field(customer, "qb_id"), []))
                    full_snapshots.append(snap)
                    overview_rows.append(
                        {
                            "name": snap["name"],
                            "health_status": snap["health_status"],
                            "health_score": snap["health_score"],
                        }
                    )
                except (ValueError, TypeError, ArithmeticError):
                    overview_rows.append(
                        {"name": _field(customer, "name"), "health_status": "unknown", "health_score": None}
                    )
            diag = compute_cross_department_diagnostics(
                customers=customers,
                billable_invoices=billable,
                account_snapshots=full_snapshots,
            )
            acct_parts = [
                summarize_accounts_overview(overview_rows),
                summarize_veteran_cross_department(diag),
            ]
            rendered = "\n\n".join(p for p in acct_parts if p)
            if rendered:
                extra_sections.append("[Cross-Department Accounts, Sales & Balance Exposure]\n" + rendered)
        except Exception as exc:
            log.debug("Secondary accounts/sales slice skipped: %s", type(exc).__name__)

    # 2. Inventory & Pricing/Margin slice if primary did not already load inventory
    if (secondary & {"inventory", "pricing"}) and adapter is not None:
        try:
            from app.api.chat import _qty_to_status, _weeks_remaining

            raw_items = await adapter.get_inventory_merged()
            enriched_items = [
                {
                    **item,
                    "product_name": item.get("product_name", ""),
                    "total_qty": item.get("total_qty", 0),
                    "stock_status": _qty_to_status(dict(item)),
                    "weeks_remaining": _weeks_remaining(dict(item)),
                }
                for item in raw_items
                if isinstance(item, Mapping)
            ]
            inv_parts = []
            if "inventory" in secondary:
                inv_parts.append(summarize_inventory(enriched_items))
            diag = compute_cross_department_diagnostics(raw_inventory=enriched_items)
            vet_sc_pm = summarize_veteran_cross_department(
                {
                    "supply_chain_lead_time": diag.get("supply_chain_lead_time"),
                    "pricing_margins": diag.get("pricing_margins"),
                }
            )
            if vet_sc_pm:
                inv_parts.append(vet_sc_pm)
            if inv_parts:
                extra_sections.append(
                    "[Cross-Department Supply Chain & Margin Check]\n" + "\n".join(inv_parts)
                )
        except Exception as exc:
            log.debug("Secondary inventory/pricing slice skipped: %s", type(exc).__name__)

    # 3. Cached Finance Workspace Snapshot if ar_finance requested and db snapshot is fresh
    if "ar_finance" in secondary and db is not None:
        try:
            from app.api.chat import _verified_finance_chat_context

            fin_json = _verified_finance_chat_context(user, db)
            if fin_json:
                extra_sections.append("[Cross-Department Finance Workspace Snapshot]\n" + fin_json)
        except Exception as exc:
            log.debug("Secondary finance snapshot skipped: %s", type(exc).__name__)

    # 4. Logistics & Container Control Tower slice when LOGISTICS_ENABLED=true
    if "logistics" in secondary and cfg.logistics_enabled and db is not None:
        try:
            from app.api.chat import _verified_logistics_chat_context

            logistics_json = _verified_logistics_chat_context(user, db, message)
            parsed = json.loads(logistics_json)
            extra_sections.append(
                "[Cross-Department Logistics & Container Control Tower]\n"
                f"Source: {parsed.get('source')} ({parsed.get('coverage')}). "
                f"Recorded visible shipments: {parsed.get('recorded_visible_shipments', 0)}. "
                f"Summary: {(parsed.get('answer') or {}).get('answer', 'No recorded shipment details.')}"
            )
        except Exception as exc:
            log.debug("Secondary logistics slice skipped: %s", type(exc).__name__)

    # 5. Regulatory & Compliance Registry slice when COMPLIANCE_ENABLED=true
    if "compliance" in secondary and cfg.compliance_enabled and db is not None:
        try:
            from app.api.chat import _verified_compliance_context

            comp_data = await _verified_compliance_context(user, db, message)
            comp_text = build_query_context("compliance_check", comp_data)
            if comp_text:
                extra_sections.append("[Cross-Department Regulatory & Compliance Registry]\n" + comp_text)
        except Exception as exc:
            log.debug("Secondary compliance slice skipped: %s", type(exc).__name__)

    return "\n\n".join(extra_sections)
