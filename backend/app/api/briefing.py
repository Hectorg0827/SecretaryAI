"""Read-only owner/manager briefing built from the tenant's cached dashboard.

This is the first *partial* v1 briefing endpoint. It does not claim that
opportunities, actions taken, or real-time provider state were inspected.
No live connector calls, outbound messages, or action execution occur.

GET /weekly returns the stored weekly leadership report written by
tasks/weekly_report.py, plus the outcome of its latest run.
"""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db
from app.config import get_settings
from app.utils.deployment import quickbooks_label
from app.auth.rbac import require_permission
from app.domain.briefing_contract import (
    BriefingSection, DigestEntry, EvidenceRef, RoleBriefing,
)
from app.domain.briefing_wire import BriefingTodayResponseV1
from app.scheduler.dashboard_snapshot import read_snapshot, snapshot_freshness, SnapshotReadUnavailable
from app.scheduler.finance_comparison import FinanceReportInvalid, validate_finance_comparison
from app.scheduler.purchasing_coverage import (
    PurchasingCoverageInvalid, validate_purchasing_coverage,
)
from app.scheduler.finance_document_coverage import (
    FinanceDocumentCoverageInvalid, validate_finance_document_coverage,
)
from app.scheduler.weekly_report import (
    WeeklyReportInvalid, WeeklyReportResponseV1, read_weekly_report,
)

router = APIRouter()


class BriefingSourceUnavailable(ValueError):
    """No usable, recent, source-qualified company snapshot is available."""


def _count(obj: dict, key: str) -> int:
    value = obj.get(key)
    if type(value) is not int or value < 0:
        raise BriefingSourceUnavailable(f"Invalid summary count: {key}")
    return value


def _snapshot_time(raw) -> datetime:
    if not isinstance(raw, (str, datetime)):
        raise BriefingSourceUnavailable("Missing snapshot timestamp")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00")) if isinstance(raw, str) else raw
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Timezone required")
    except (TypeError, ValueError, OverflowError) as exc:
        raise BriefingSourceUnavailable("Invalid snapshot timestamp") from exc
    return parsed


def build_owner_briefing(
    *, company_id: str, role: str, snapshot: dict, now: datetime | None = None,
    cash_alert: dict | None = None,
) -> dict:
    """Strict read-only aggregate projection; never includes rep/customer records."""
    if role not in ("owner", "manager"):
        raise PermissionError("Detailed company briefing requires executive role")
    if not company_id or not isinstance(snapshot, dict):
        raise BriefingSourceUnavailable("Company snapshot unavailable")
    payload = snapshot.get("payload")
    if not isinstance(payload, dict) or payload.get("source_read_status") != "completed":
        raise BriefingSourceUnavailable("Incomplete source snapshot")
    # V1 has no independently verified provider-lineage certificate. A
    # cached row cannot self-promote to "verified" merely by changing a flag.
    if payload.get("source_quality") != "partial":
        raise BriefingSourceUnavailable("Briefing snapshot provenance unverified")
    current = now or datetime.now(timezone.utc)
    observed = _snapshot_time(snapshot.get("generated_at"))
    freshness = snapshot_freshness(observed, now=current)
    if freshness["status"] != "fresh":
        raise BriefingSourceUnavailable("Snapshot is stale or invalid")

    accounts = payload.get("accounts")
    inventory = payload.get("inventory_alerts")
    sales = payload.get("sales_30d")
    if not isinstance(accounts, dict) or not isinstance(inventory, list):
        raise BriefingSourceUnavailable("Snapshot fields are incomplete")
    counts = {key: _count(accounts, key) for key in
              ("healthy", "slowing", "at_risk", "dormant", "total")}
    # Unscored accounts are part of the total; older snapshots have none.
    counts["unknown"] = _count(accounts, "unknown") if "unknown" in accounts else 0
    if sum(counts[x] for x in ("healthy", "slowing", "at_risk", "dormant", "unknown")) != counts["total"]:
        raise BriefingSourceUnavailable("Account aggregate mismatch")
    if type(sales) not in (int, float):
        raise BriefingSourceUnavailable("Invalid sales figure")
    try:
        finite_sales = isfinite(float(sales))
    except (ValueError, OverflowError, TypeError):
        finite_sales = False
    if not finite_sales:
        raise BriefingSourceUnavailable("Invalid sales figure")
    for item in inventory:
        if not isinstance(item, dict) or item.get("stock_status") not in (
            "critical", "out_of_stock", "low"
        ):
            raise BriefingSourceUnavailable("Invalid inventory alert")
    critical = sum(i["stock_status"] in ("critical", "out_of_stock") for i in inventory)
    low = sum(i["stock_status"] == "low" for i in inventory)
    # In-stock items with no measured sell rate; older snapshots have none.
    unassessed = payload.get("inventory_unassessed", 0)
    if type(unassessed) is not int or unassessed < 0:
        raise BriefingSourceUnavailable("Invalid inventory coverage")

    finance = payload.get("finance_comparison")
    if finance is not None:
        try:
            finance = validate_finance_comparison(finance)
        except FinanceReportInvalid as exc:
            raise BriefingSourceUnavailable("Invalid financial comparison evidence") from exc

    purchasing = payload.get("purchasing_coverage")
    if purchasing is not None:
        try:
            purchasing = validate_purchasing_coverage(purchasing)
        except PurchasingCoverageInvalid as exc:
            raise BriefingSourceUnavailable("Invalid purchasing evidence") from exc
    finance_documents = payload.get("finance_document_coverage")
    if finance_documents is not None:
        try:
            finance_documents = validate_finance_document_coverage(finance_documents)
        except FinanceDocumentCoverageInvalid as exc:
            raise BriefingSourceUnavailable("Invalid AR/AP evidence") from exc

    evidence = (EvidenceRef(
        source_system="dashboard_snapshot",
        source_record_id=f"{company_id}:dashboard_summary:{observed.isoformat()}",
        fetched_at=observed, quality="partial", confidence=40,
    ),)
    scope = frozenset({"owner", "manager"})
    entries: list[DigestEntry] = []

    def add(key: str, section: BriefingSection, title: str, *,
            entry_evidence=None, status: str = "needs_review") -> None:
        entries.append(DigestEntry(
            company_id=company_id, entry_id=key, section=section,
            title=title, role_scope=scope, evidence=entry_evidence or evidence,
            detected_at=observed, status=status,
        ))

    if counts["at_risk"] or counts["dormant"] or critical:
        add("aggregate-risk", BriefingSection.RED_ALERTS,
            f"{counts['at_risk']} at-risk accounts, {counts['dormant']} dormant accounts, "
            f"{critical} critical inventory alerts (snapshot only)")
    if counts["slowing"] or low:
        add("aggregate-watch", BriefingSection.YELLOW_ALERTS,
            f"{counts['slowing']} slowing accounts and {low} low-stock alerts (snapshot only)")
    if unassessed:
        # Never let missing sell rates read as an all-clear on stock.
        add("inventory-unassessed", BriefingSection.YELLOW_ALERTS,
            f"{unassessed} in-stock products not assessed: no measured sell rate (snapshot only)")
    classified = counts["total"] - counts["unknown"]
    unscored = f" and {counts['unknown']} unscored accounts" if counts["unknown"] else ""
    add("aggregate-scoreboard", BriefingSection.SCOREBOARD,
        f"Last 30-day sales in snapshot: {float(sales):.2f} "
        f"across {classified} classified accounts{unscored} (source not independently verified)")

    if finance is not None:
        source_quality = finance["source_quality"]
        finance_evidence = (EvidenceRef(
            source_system="qbo_profit_loss",
            source_record_id=(f"{company_id}:ProfitAndLoss:"
                              f"{finance['window_start']}:{finance['window_end']}"),
            fetched_at=_snapshot_time(finance["fetched_at"]) if source_quality == "partial" else observed,
            quality=source_quality,
            confidence=50 if source_quality == "partial" else 0,
        ),)
        if finance["status"] == "unavailable":
            explanation = {
                "report_no_data": "QuickBooks returned no report data for this period",
                "report_income_missing": "QuickBooks returned no income section for this period",
                "report_income_summary_missing": "QuickBooks income summary is absent",
                "report_income_columns_missing": "QuickBooks income summary has no usable columns",
                "report_income_label_mismatch": "QuickBooks income total label is not recognized",
                "report_income_amount_missing": "QuickBooks did not return an income total amount",
                "report_income_amount_ambiguous": "QuickBooks returned multiple income total values",
                "report_income_amount_invalid": "QuickBooks income total is not a valid amount",
                "provider_auth_failed": f"{quickbooks_label(get_settings())} authorization needs attention",
                "provider_access_denied": "QuickBooks denied access to the report",
                "provider_rate_limited": "QuickBooks temporarily limited report requests",
            }.get(finance["reason"])
            title = ("QuickBooks accrual Profit & Loss unavailable; invoice sales "
                     "cannot be compared to ledger income")
            if explanation:
                title = f"{title} ({explanation})"
            add("ledger-comparison-unavailable", BriefingSection.YELLOW_ALERTS,
                title,
                entry_evidence=finance_evidence, status="source_unavailable")
        else:
            currency = finance["currency"]
            add("ledger-income-comparison", BriefingSection.SCOREBOARD,
                f"QBO accrual income {currency} {finance['ledger_income_total']} vs "
                f"invoice headers {currency} {finance['invoice_headers_total']} "
                "(30 days; comparison only, not financially certified)",
                entry_evidence=finance_evidence)
            if finance["status"] == "variance_detected":
                add("ledger-income-variance", BriefingSection.YELLOW_ALERTS,
                    f"QBO income minus invoice headers: {currency} "
                    f"{finance['variance_ledger_minus_invoices']}; review credits, "
                    "sales receipts, taxes, and journal entries before relying on revenue",
                    entry_evidence=finance_evidence)

    if purchasing is not None:
        quality = purchasing["source_quality"]
        purchasing_evidence = (EvidenceRef(
            source_system="tenant_purchasing_database",
            source_record_id=f"{company_id}:purchasing_headers:{observed.isoformat()}",
            fetched_at=observed,
            quality=quality,
            confidence=40 if quality == "partial" else 0,
        ),)
        if purchasing["status"] == "unavailable":
            add("purchasing-source-unavailable", BriefingSection.YELLOW_ALERTS,
                "Purchasing and receiving database evidence is unavailable; "
                "no zero-activity conclusion can be drawn",
                entry_evidence=purchasing_evidence, status="source_unavailable")
        else:
            by_state = purchasing["purchase_orders_by_status"]
            add("purchasing-status", BriefingSection.SCOREBOARD,
                f"Purchasing database: {purchasing['purchase_orders_total']} recorded "
                f"orders ({by_state['draft']} draft, {by_state['approved']} approved, "
                f"{by_state['partially_received']} partially received, "
                f"{by_state['received']} received); "
                f"{purchasing['pending_receipts']} staged receipts pending "
                "(tenant database only)",
                entry_evidence=purchasing_evidence)
            if purchasing["pending_receipts"]:
                add("purchasing-pending-receipts", BriefingSection.YELLOW_ALERTS,
                    f"{purchasing['pending_receipts']} staged warehouse receipts "
                    "await review; approval eligibility not assessed",
                    entry_evidence=purchasing_evidence)
        add("logistics-unassessed", BriefingSection.YELLOW_ALERTS,
            "Freight, customs, vendor ETA, supplier claims and full "
            "logistics reconciliation have not been assessed",
            entry_evidence=purchasing_evidence,
            status="source_unavailable" if quality == "unavailable" else "needs_review")

    if finance_documents is not None:
        for kind, name, source_name in (
            ("ar", "Accounts receivable", "qbo_invoice_headers"),
            ("ap", "Accounts payable", "qbo_bill_headers"),
        ):
            source = finance_documents[kind]
            quality = source["source_quality"]
            header_label = quickbooks_label(get_settings()).replace("QuickBooks sandbox", "QBO sandbox")
            document_evidence = (EvidenceRef(
                source_system=source_name,
                source_record_id=(f"{company_id}:{source_name}:"
                                  f"{finance_documents['as_of']}"),
                fetched_at=observed, quality=quality,
                confidence=40 if quality == "partial" else 0,
            ),)
            if source["status"] == "unavailable":
                add(f"{kind}-document-unavailable", BriefingSection.YELLOW_ALERTS,
                    f"{name} {quickbooks_label(get_settings())} document source unavailable; "
                    "no open-balance conclusion can be drawn",
                    entry_evidence=document_evidence, status="source_unavailable")
            else:
                add(f"{kind}-document-counts", BriefingSection.SCOREBOARD,
                    f"{name} {header_label} headers: {source['open_count']} open, "
                    f"{source['overdue_count']} past due, "
                    f"{source['due_date_missing_count']} open without due date "
                    f"({source['headers_examined']} headers examined; counts only)",
                    entry_evidence=document_evidence)
        # Each source may be readable independently. The note uses the
        # trusted snapshot itself, not any unverified monetary inference.
        add("finance-documents-uncertified", BriefingSection.YELLOW_ALERTS,
            f"AR/AP document counts are {quickbooks_label(get_settings())} observations only; currency, "
            "payment application and ledger reconciliation are not verified",
            entry_evidence=evidence)

    if cash_alert:
        # Stored by /api/finance/planning/cash-forecast (13-week estimate).
        try:
            alert_time = _snapshot_time(cash_alert.get("generated_at"))
            cash_evidence = (EvidenceRef(
                source_system=str(cash_alert.get("source_system") or "quickbooks"),
                source_record_id=f"{company_id}:cash_forecast:{cash_alert.get('as_of')}",
                fetched_at=alert_time, quality="partial", confidence=40,
            ),)
            add("cash-forecast-low",
                BriefingSection.RED_ALERTS if cash_alert.get("severity") == "high"
                else BriefingSection.YELLOW_ALERTS,
                f"Cash forecast: projected {cash_alert.get('currency')} "
                f"{cash_alert.get('projected_closing')} in week {cash_alert.get('week')} "
                f"(starting {cash_alert.get('week_start')}), below the "
                f"{cash_alert.get('currency')} {cash_alert.get('threshold')} threshold "
                "(estimate from QuickBooks; not reconciled)",
                entry_evidence=cash_evidence)
        except Exception:
            pass  # A malformed optional alert never blocks the briefing.

    briefing = RoleBriefing.project(
        company_id=company_id, audience_role=role, created_at=current,
        entries=entries,
    )
    response = briefing.to_payload()
    response.update({
        "source_coverage": (
            "dashboard_snapshot_plus_purchasing_and_finance_docs"
            if purchasing is not None and finance_documents is not None else
            "dashboard_snapshot_plus_purchasing" if purchasing is not None else
            "dashboard_snapshot_plus_finance_docs" if finance_documents is not None else
            "dashboard_snapshot_only"
        ),
        "complete_digest": False,
        "source_quality": "partial",
        "snapshot_generated_at": observed.isoformat(),
        "snapshot_age_seconds": freshness["age_seconds"],
    })
    return response


@router.get("/today", response_model=BriefingTodayResponseV1)
async def get_today_briefing(
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    """Returns partial executive briefing; no provider access or side effects."""
    if user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Executive briefing not authorized")
    company_id = user.get("company_id", "")
    if not company_id:
        raise HTTPException(status_code=403, detail="Invalid company session")
    try:
        snapshot = read_snapshot(db, company_id, "dashboard_summary")
    except SnapshotReadUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Company briefing cache unavailable"
        ) from exc
    try:
        from app.api.finance_planning import read_cash_alert
        return build_owner_briefing(
            company_id=company_id, role=user["role"], snapshot=snapshot,
            cash_alert=read_cash_alert(db, company_id),
        )
    except BriefingSourceUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Company briefing source unavailable or stale",
        ) from exc


@router.get("/weekly", response_model=WeeklyReportResponseV1)
async def get_weekly_report(
    user: dict = Depends(require_permission("view_financials")),
    db=Depends(get_db),
):
    """Latest stored weekly report for the caller's company; owner/manager only."""
    if user.get("role") not in ("owner", "manager"):
        raise HTTPException(status_code=403, detail="Weekly report not authorized")
    company_id = user.get("company_id", "")
    if not company_id:
        raise HTTPException(status_code=403, detail="Invalid company session")
    try:
        return read_weekly_report(db, company_id)
    except SnapshotReadUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Weekly report storage unavailable"
        ) from exc
    except WeeklyReportInvalid as exc:
        raise HTTPException(
            status_code=503, detail="Weekly report unavailable"
        ) from exc
