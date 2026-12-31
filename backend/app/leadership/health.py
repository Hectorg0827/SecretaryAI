"""Business health at a glance and the monthly portfolio health report.

Each figure carries ``source`` and ``as_of``; a figure that cannot be read is
``status: unavailable`` with a reason, never zero. Cash is shown as not
connected: Lion BI has no bank or balance-sheet feed today, and money
customers owe (QuickBooks open balances) is not cash.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from app.leadership import bottlenecks as bn
from app.leadership import goals as goal_store
from app.leadership import research
from app.leadership.what_if import _dec, _field, load_economics

log = logging.getLogger(__name__)

CENT = Decimal("0.01")
PORTFOLIO_REPORT_TYPE = "portfolio_health_monthly"
SNAPSHOT_MAX_AGE_SECONDS = 36 * 3600


def _unavailable(reason: str) -> dict:
    return {"status": "unavailable", "reason": reason}


def _snapshot_figures(db, company_id: str, now: datetime) -> tuple[dict, dict, dict]:
    from app.scheduler.dashboard_snapshot import (
        read_snapshot, snapshot_freshness, validate_dashboard_cached_payload,
    )
    try:
        row = read_snapshot(db, company_id, "dashboard_summary")
        if not row:
            raise LookupError("none")
        payload = validate_dashboard_cached_payload(row.get("payload"))
    except Exception:
        reason = "No valid dashboard snapshot yet (it is refreshed with the morning briefing)."
        return _unavailable(reason), _unavailable(reason), _unavailable(reason)
    as_of = row.get("generated_at")
    fresh = snapshot_freshness(as_of, now=now, max_age_seconds=SNAPSHOT_MAX_AGE_SECONDS)
    common = {"status": "ok", "source": "QuickBooks via daily dashboard snapshot",
              "as_of": as_of, "stale": fresh["stale"]}
    sales = {**common, "sales_30d": str(Decimal(str(payload["sales_30d"])).quantize(CENT)),
             "basis": "Invoice totals for the last 30 days; not GL-reconciled."}
    alerts = payload.get("inventory_alerts") or []
    stock = {**common,
             "out_of_stock": sum(1 for a in alerts if a.get("stock_status") == "out_of_stock"),
             "critical": sum(1 for a in alerts if a.get("stock_status") == "critical"),
             "low": sum(1 for a in alerts if a.get("stock_status") == "low"),
             "not_assessed": payload.get("inventory_unassessed")}
    acc = payload["accounts"]
    accounts = {**common, "total": acc["total"], "at_risk": acc["at_risk"],
                "slowing": acc["slowing"], "dormant": acc["dormant"]}
    return sales, stock, accounts


async def _live_stock(adapter, now: datetime) -> Optional[dict]:
    """Stock read from QuickBooks now, or None so the saved snapshot is used instead."""
    from app.api.inventory import _inventory_status

    try:
        counts = dict.fromkeys(("out_of_stock", "critical", "low", "healthy", "unassessed"), 0)
        short: list[tuple[Decimal, str]] = []
        for item in await adapter.get_inventory_merged():
            if item.get("weekly_sell_rate_source_status") == "unavailable":
                # Fast sellers would look fine; the dated snapshot is more honest.
                raise RuntimeError("sales rates unavailable")
            status = _inventory_status(item).status
            counts[status] += 1
            if status in ("out_of_stock", "critical", "low"):
                point = _dec(item.get("reorder_point")) or Decimal("0")
                qty = Decimal(str(item["total_qty"]))
                # Emptiest against its own reorder point first.
                short.append((qty / point if point > 0 else Decimal("0"),
                              f"{item.get('product_name') or 'Unnamed product'} "
                              f"({qty.normalize():f} left" + (f", reorder point {point.normalize():f})" if point > 0 else ")")))
    except Exception as exc:
        log.warning("Live stock unavailable for business health (%s)", type(exc).__name__)
        return None
    return {"status": "ok", "source": "QuickBooks, read now", "as_of": now.isoformat(), "stale": False,
            "out_of_stock": counts["out_of_stock"], "critical": counts["critical"], "low": counts["low"],
            "not_assessed": counts["unassessed"], "shortest": [name for _, name in sorted(short)[:5]]}


async def _margin(adapter, db, company_id: str, today: date, now: datetime) -> dict:
    try:
        products, warnings = await load_economics(adapter, db, company_id, today=today)
    except Exception:
        return _unavailable("Product prices and costs could not be read.")
    revenue = profit = Decimal("0")
    used = 0
    for p in products:
        cost = sum(p.cost_components.values(), Decimal("0")) if p.cost_components else None
        if p.price_per_case is None or cost is None or not p.cases_sold:
            continue
        revenue += p.price_per_case * p.cases_sold
        profit += (p.price_per_case - cost) * p.cases_sold
        used += 1
    if not used or revenue <= 0:
        return _unavailable("No product has price, cost and 90-day sales volume on record.")
    return {"status": "ok", "source": "price book / landed cost, else QuickBooks; volume from QuickBooks invoices",
            "as_of": now.isoformat(),
            "gross_margin_pct": str((profit / revenue * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)),
            "products_used": used, "products_total": len(products), "warnings": warnings,
            "basis": "Volume-weighted list price minus recorded cost per case over the last 90 days; "
                     "excludes discounts, billbacks and costs not recorded."}


async def _receivables(adapter, now: datetime) -> dict:
    try:
        customers = list(await adapter.get_all_customers() or [])
    except Exception:
        return _unavailable("QuickBooks customers could not be read.")
    owed = Decimal("0")
    for c in customers:
        bal = _dec(_field(c, "balance"))
        if bal is not None and bal > 0:
            owed += bal
    return {"status": "ok", "source": "QuickBooks customer open balances", "as_of": now.isoformat(),
            "open_receivables": str(owed.quantize(CENT)), "basis": "Money customers owe; not cash in the bank."}


async def business_health(db, adapter, company_id: str, *, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    sales, stock, accounts = _snapshot_figures(db, company_id, now)
    if adapter is not None:
        stock = await _live_stock(adapter, now) or stock
    margin = await _margin(adapter, db, company_id, now.date(), now) if adapter is not None else \
        _unavailable("QuickBooks is not connected.")
    receivables = await _receivables(adapter, now) if adapter is not None else \
        _unavailable("QuickBooks is not connected.")
    try:
        bottlenecks = bn.find_bottlenecks(db, company_id, now=now)
    except Exception:
        bottlenecks = {"ranked": [], "unavailable": [{"label": "all"}]}
    risks = []
    if stock.get("status") == "ok" and (stock["out_of_stock"] or stock["critical"] or stock["low"]):
        names = f"; shortest: {'; '.join(stock['shortest'])}" if stock.get("shortest") else ""
        risks.append({"risk": f"{stock['out_of_stock']} out of stock, {stock['critical']} critical, "
                              f"{stock['low']} low (at or below reorder point, or running out){names}",
                      "source": stock["source"], "as_of": stock["as_of"]})
    if accounts.get("status") == "ok" and accounts["at_risk"]:
        risks.append({"risk": f"{accounts['at_risk']} accounts at risk of being lost",
                      "source": accounts["source"], "as_of": accounts["as_of"]})
    for c in bottlenecks.get("ranked", [])[:3]:
        if c["past_threshold"]:
            risks.append({"risk": f"{c['label']}: {c['past_threshold']} past {c['threshold_days']} day(s)",
                          "source": "Lion BI records", "as_of": bottlenecks.get("as_of")})
    return {
        "as_of": now.isoformat(),
        "sales": sales,
        "margin": margin,
        "cash": {"status": "not_connected",
                 "reason": "No bank or balance-sheet connection yet; cash is not shown rather than guessed."},
        "receivables": receivables,
        "stock": stock,
        "accounts": accounts,
        "open_risks": risks,
        "bottlenecks_checked": not bottlenecks.get("unavailable"),
    }


# ─── Monthly portfolio health report ──────────────────────────────────────────

def _line(label: str, block: dict, text: str) -> str:
    if block.get("status") != "ok":
        return f"{label}: not available ({block.get('reason', 'source unavailable')})"
    return f"{label}: {text} (source: {block.get('source')}, as of {block.get('as_of')})"


def portfolio_report_text(company_name: str, month_label: str, health: dict,
                          goals_text: str, bottleneck_text: str, confirmed_findings: int) -> str:
    s, m, st, a, r = (health["sales"], health["margin"], health["stock"], health["accounts"],
                      health["receivables"])
    lines = [
        f"{company_name} — portfolio health for {month_label}",
        "",
        _line("Sales, last 30 days", s, f"${s.get('sales_30d')}"),
        _line("Gross margin", m, f"{m.get('gross_margin_pct')}% across {m.get('products_used')} products"),
        _line("Money owed by customers", r, f"${r.get('open_receivables')}"),
        "Cash: not connected (no bank feed).",
        _line("Stock", st, f"{st.get('out_of_stock')} out, {st.get('critical')} critical, {st.get('low')} low"),
        _line("Accounts", a, f"{a.get('at_risk')} at risk, {a.get('slowing')} slowing, {a.get('dormant')} dormant of {a.get('total')}"),
        "",
        goals_text or "No active company goals.",
        "",
        "Where work is piling up:",
        bottleneck_text,
        "",
        f"Research findings confirmed by your team this month: {confirmed_findings}.",
        "Figures come from your connected systems and are not GL-reconciled.",
    ]
    return "\n".join(lines)


async def build_portfolio_report(db, adapter, company: dict, *, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    company_id = company["id"]
    health = await business_health(db, adapter, company_id, now=now)
    goals_text = ""
    progress: list[dict] = []
    try:
        goals = goal_store.list_goals(db, company_id)
        progress = await goal_store.progress_for_goals(goals, adapter=adapter, db=db,
                                                       company_id=company_id, today=now.date())
        goals_text = goal_store.goals_progress_text(goals, progress)
    except Exception:
        goals_text = "Company goals could not be read."
    try:
        bottleneck_text = bn.bottlenecks_text(bn.find_bottlenecks(db, company_id, now=now))
    except Exception:
        bottleneck_text = "Could not be checked."
    # The scheduled run is on the 1st, so it reports on the month that just ended.
    covered = now.date() - timedelta(days=1) if now.day == 1 else now.date()
    month_start = covered.replace(day=1).isoformat()
    month_end = now.date().replace(day=1).isoformat() if now.day == 1 else "9999"
    try:
        confirmed = sum(1 for f in research.list_findings(db, company_id, status="confirmed", limit=200)
                        if month_start <= str(f.get("reviewed_at") or "") < month_end)
    except Exception:
        confirmed = 0
    month_label = covered.strftime("%B %Y")
    text = portfolio_report_text(company.get("name") or "Your company", month_label, health,
                                 goals_text, bottleneck_text, confirmed)
    return {"status": "ready", "month": month_label, "generated_at": now.isoformat(),
            "health": health, "goal_progress": progress, "report_text": text,
            "email_subject": f"Portfolio health — {month_label}",
            "delivery": "stored_in_app_only"}


def store_portfolio_report(db, company_id: str, report: dict) -> None:
    from app.scheduler.dashboard_snapshot import store_snapshot
    store_snapshot(db, company_id, PORTFOLIO_REPORT_TYPE, report, generated_by="portfolio_health")


def read_portfolio_report(db, company_id: str) -> Optional[dict]:
    from app.scheduler.dashboard_snapshot import read_snapshot
    row = read_snapshot(db, company_id, PORTFOLIO_REPORT_TYPE)
    return (row or {}).get("payload") if row else None
