"""Monthly pricing health report built from pricing integrity findings.

Answers: how much margin was given away last month, by whom (rep, account,
brand), how that compares with earlier months, and the few fixes worth the
most money. Pure calculation; the caller supplies one tenant's findings.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable, Optional

from app.intelligence.pricing.integrity import (
    GIVEAWAY_CLASSES, PROBLEM_CLASSES, IntegrityResult, LineFinding, ZERO, money, summarize,
)

TOP_FIXES = 5

FIX_TEXT = {
    "under_price": "Bill {account} the price-book price for {product}",
    "expired_deal_still_used": "Stop the expired special price for {account} on {product}",
    "stale_open_deal": "Review the open-ended special price for {account} on {product} and set an end date",
}


def month_start(day: date) -> date:
    return day.replace(day=1)


def previous_month(day: date) -> date:
    return month_start(month_start(day) - timedelta(days=1))


def month_end(first: date) -> date:
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return nxt - timedelta(days=1)


def months_back(report_month: date, count: int) -> list[date]:
    """``count`` month starts ending at ``report_month``, oldest first."""
    months = [month_start(report_month)]
    while len(months) < count:
        months.append(previous_month(months[-1]))
    return list(reversed(months))


def _pct_change(new: Decimal, old: Decimal) -> Optional[str]:
    if old == 0:
        return None
    return str(((new - old) / old * Decimal(100)).quantize(Decimal("0.1")))


def top_fixes(findings: Iterable[LineFinding], limit: int = TOP_FIXES) -> list[dict]:
    groups: dict[tuple, dict] = {}
    for f in findings:
        if f.classification not in PROBLEM_CLASSES or f.giveaway <= 0:
            continue
        key = (f.classification, f.customer_id, f.sku)
        g = groups.setdefault(key, {"finding": f, "giveaway": ZERO, "lines": 0, "reps": set()})
        g["giveaway"] += f.giveaway
        g["lines"] += 1
        g["reps"].add(f.sales_rep)
    ordered = sorted(groups.values(), key=lambda g: (-g["giveaway"], g["finding"].customer_name, g["finding"].sku))
    out = []
    for g in ordered[:limit]:
        f = g["finding"]
        out.append({
            "action": FIX_TEXT[f.classification].format(account=f.customer_name, product=f.sku or f.product_name),
            "classification": f.classification,
            "customer_id": f.customer_id, "customer_name": f.customer_name,
            "sku": f.sku, "sales_reps": sorted(g["reps"]),
            "giveaway": money(g["giveaway"]), "lines": g["lines"],
            "special_record_id": f.special_record_id or None,
            "requires_human_approval": True,
        })
    return out


def build_health_report(result: IntegrityResult, *, report_month: date, trend_months: int = 6) -> dict:
    """Report for ``report_month`` (any day in it); ``result`` must cover the trend window."""
    months = months_back(report_month, trend_months)
    target = months[-1]
    per_month: dict[date, dict[str, Decimal]] = {m: defaultdict(lambda: ZERO) for m in months}
    for f in result.findings:
        bucket = per_month.get(month_start(f.invoice_date))
        if bucket is not None and f.classification in GIVEAWAY_CLASSES:
            bucket[f.classification] += f.giveaway
    trend = []
    for m in months:
        needing = sum((per_month[m][c] for c in PROBLEM_CLASSES), ZERO)
        total = sum(per_month[m].values(), ZERO)
        trend.append({"month": m.isoformat()[:7], "giveaway_total": money(total),
                      "giveaway_needing_action": money(needing), "_needing": needing})
    current = trend[-1]["_needing"]
    prior = trend[-2]["_needing"] if len(trend) > 1 else None
    earlier = [t["_needing"] for t in trend[:-1]]
    avg = (sum(earlier, ZERO) / Decimal(len(earlier))) if earlier else None
    for t in trend:
        t.pop("_needing")

    month_result = IntegrityResult(
        findings=[f for f in result.findings if month_start(f.invoice_date) == target],
        invoices_read=result.invoices_read, invoices_skipped=result.invoices_skipped,
        lines_read=result.lines_read, deal_reviews=result.deal_reviews,
        settings_missing=result.settings_missing, price_book_rows_used=result.price_book_rows_used,
    )
    summary = summarize(month_result, max_lines=25)
    if prior is None:
        direction = "no_history"
    elif current > prior:
        direction = "worse"
    elif current < prior:
        direction = "better"
    else:
        direction = "unchanged"
    return {
        "report_month": target.isoformat()[:7],
        "period_start": target.isoformat(), "period_end": month_end(target).isoformat(),
        "giveaway_needing_action": summary["giveaway_needing_action"],
        "giveaway_total": summary["giveaway_total"],
        "giveaway_by_class": summary["giveaway_by_class"],
        "by_rep": summary["by_rep"][:10], "by_account": summary["by_account"][:10],
        "by_brand": summary["by_brand"][:10],
        "trend": trend,
        "change_vs_previous_month_pct": _pct_change(current, prior) if prior is not None else None,
        "previous_months_average": money(avg),
        "direction": direction,
        "top_fixes": top_fixes(month_result.findings),
        "deal_reviews": summary["deal_reviews"][:25],
        "line_counts": summary["line_counts"],
        "not_assessed_reasons": summary["not_assessed_reasons"],
        "settings_missing": summary["settings_missing"],
        "coverage_complete": summary["coverage_complete"],
        "price_changes_applied": False,
    }


def briefing_text(report: dict) -> str:
    """Short, data-only text block for Lola's briefing; no figures are invented."""
    if not isinstance(report, dict) or not report.get("report_month"):
        return ""
    lines = [f"PRICING HEALTH ({report['report_month']}, from QuickBooks invoices vs. approved price book):"]
    if report.get("settings_missing"):
        lines.append("- Not assessed: pricing settings needed (" + ", ".join(report["settings_missing"]) + ").")
        return "\n".join(lines)
    lines.append(f"- Margin given away needing action: ${report.get('giveaway_needing_action')}"
                 f" (direction vs. prior month: {report.get('direction')}).")
    reps = [r for r in report.get("by_rep", []) if r.get("giveaway") not in (None, "0.00")][:3]
    if reps:
        lines.append("- Largest by rep: " + "; ".join(f"{r['name']} ${r['giveaway']}" for r in reps) + ".")
    for fix in report.get("top_fixes", [])[:3]:
        lines.append(f"- Fix: {fix['action']} (${fix['giveaway']}). Needs human approval.")
    if not report.get("coverage_complete"):
        lines.append("- Some invoice lines could not be assessed; totals are a floor, not the full amount.")
    return "\n".join(lines)
