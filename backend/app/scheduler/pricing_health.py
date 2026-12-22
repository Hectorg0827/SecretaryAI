"""Monthly pricing health report and cost creep check, per company.

Both are analysis only: they read QuickBooks invoices (via the adapter) and
Lion BI's own pricing/cost records, store the result for the app, and never
change a price, send a message or write to QuickBooks.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Optional

from app.api.insights._pricing_sources import (
    PricingSourceUnavailable, read_cost_records, read_logistics_cost_events, read_sku_profiles,
    run_integrity,
)
from app.intelligence.pricing.cost_creep import (
    detect_cost_creep, points_from_cost_lines, points_from_logistics_events,
)
from app.intelligence.pricing.health_report import (
    briefing_text, build_health_report, month_start, months_back, previous_month,
)

log = logging.getLogger(__name__)

TREND_MONTHS = 6
COST_CREEP_SNAPSHOT = "cost_creep_alerts"


async def compute_pricing_health(adapter, db, company_id: str, *, report_month: date, today: date,
                                 trend_months: int = TREND_MONTHS) -> dict:
    first = months_back(report_month, trend_months)[0]
    days = (today - first).days + 1
    result = await run_integrity(adapter, db, company_id, days=days, today=today, period_start=first)
    return build_health_report(result, report_month=report_month, trend_months=trend_months)


def store_pricing_health_report(db, company_id: str, report: dict, *, generated_by: str = "scheduler") -> None:
    row = {
        "company_id": company_id, "report_month": f"{report['report_month']}-01", "payload": report,
        "generated_by": generated_by, "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    written = db.table("pricing_health_reports").upsert(row, on_conflict="company_id,report_month").execute()
    rows = getattr(written, "data", None)
    if not isinstance(rows, list) or len(rows) != 1 or str(rows[0].get("company_id")) != str(company_id):
        raise PricingSourceUnavailable("Pricing health report storage not confirmed")


def latest_pricing_health_report(db, company_id: str) -> Optional[dict]:
    try:
        rows = (
            db.table("pricing_health_reports").select("report_month,payload,generated_at,generated_by")
            .eq("company_id", company_id).order("report_month", desc=True).limit(1).execute().data
        )
    except Exception as exc:
        raise PricingSourceUnavailable("Pricing health reports unavailable") from exc
    if not isinstance(rows, list):
        raise PricingSourceUnavailable("Pricing health reports unavailable")
    return rows[0] if rows else None


def compute_cost_creep(db, company_id: str, *, today: date, window: int = 3, threshold_pct=None) -> dict:
    """Cost creep from stored cost records only; works with Logistics switched off."""
    from decimal import Decimal

    snapshots, lines = read_cost_records(db, company_id)
    events = read_logistics_cost_events(db, company_id)
    _packs, volumes, _rows = read_sku_profiles(db, company_id)
    points, skipped_a = points_from_cost_lines(snapshots, lines)
    ledger_points, skipped_b = points_from_logistics_events(events)
    result = detect_cost_creep(
        points + ledger_points, today=today, window=window,
        threshold_pct=threshold_pct if threshold_pct is not None else Decimal("5"), annual_volume=volumes,
    )
    result["records_skipped_unreadable"] = skipped_a + skipped_b
    result["sources"] = {"pricing_cost_snapshots": len(snapshots), "logistics_cost_events": len(events)}
    return result


def pricing_briefing_section(db, company_id: str) -> str:
    """Stored report + stored cost creep alerts as briefing text; never calls QuickBooks."""
    parts = []
    try:
        latest = latest_pricing_health_report(db, company_id)
    except PricingSourceUnavailable:
        latest = None
    if latest and isinstance(latest.get("payload"), dict):
        parts.append(briefing_text(latest["payload"]))
    try:
        from app.scheduler.dashboard_snapshot import read_snapshot
        snap = read_snapshot(db, company_id, COST_CREEP_SNAPSHOT)
    except Exception:
        snap = None
    alerts = ((snap or {}).get("payload") or {}).get("alerts") if isinstance(snap, dict) else None
    if alerts:
        lines = ["COST CREEP (from recorded shipment costs):"]
        for alert in alerts[:3]:
            lines.append(f"- {alert.get('message')}")
        parts.append("\n".join(lines))
    return "\n\n".join(p for p in parts if p)


def default_report_month(today: date) -> date:
    """The scheduler reports on the month that just ended."""
    return previous_month(month_start(today))
