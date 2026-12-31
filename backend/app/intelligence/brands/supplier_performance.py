"""Supplier scorecards from recorded purchase-order and receiving history.

Pure and deterministic. Inputs are the tenant's own purchasing ledger rows
(approved POs, posted receipts, inspected receipt lines) and QuickBooks
purchase-order unit costs. On-time needs a promised lead time the tenant set
for the supplier; without one, on-time is reported as unavailable rather
than guessed. The composite score reuses ``supplier_scorecard``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.intelligence.brands.scorecards import (
    SupplierObservation, SupplierScoreWeights, supplier_scorecard,
)

ZERO = Decimal("0")
HUNDRED = Decimal("100")
SECONDS_PER_DAY = Decimal("86400")


@dataclass(frozen=True)
class POHistory:
    po_id: str
    approved_at: datetime | None
    first_receipt_at: datetime | None
    qty_ordered: Decimal
    qty_received: Decimal
    closed: bool                 # fully received; open POs do not count against fill


@dataclass(frozen=True)
class ReceiptQuality:
    accepted: Decimal
    damaged: Decimal
    quarantined: Decimal


@dataclass(frozen=True)
class PriceObservation:
    item: str
    day: date
    unit_cost: Decimal


@dataclass
class SupplierHistory:
    supplier: str
    orders: list[POHistory] = field(default_factory=list)
    receipts: list[ReceiptQuality] = field(default_factory=list)
    prices: list[PriceObservation] = field(default_factory=list)
    promised_lead_days: int | None = None


def _median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def price_changes(prices: list[PriceObservation], *, min_change_pct: Decimal = Decimal("0.5")) -> list[dict]:
    """First vs latest unit cost per item; only real changes are listed."""
    by_item: dict[str, list[PriceObservation]] = {}
    for obs in prices:
        if obs.unit_cost > 0:
            by_item.setdefault(obs.item, []).append(obs)
    changes = []
    for item, rows in sorted(by_item.items()):
        rows.sort(key=lambda o: o.day)
        first, last = rows[0], rows[-1]
        change = HUNDRED * (last.unit_cost - first.unit_cost) / first.unit_cost
        if abs(change) >= min_change_pct:
            changes.append({"item": item, "first_date": first.day, "first_cost": first.unit_cost,
                            "latest_date": last.day, "latest_cost": last.unit_cost,
                            "change_pct": change, "observations": len(rows)})
    changes.sort(key=lambda row: (-abs(row["change_pct"]), row["item"]))
    return changes


def supplier_performance(company_id: str, history: SupplierHistory,
                         weights: SupplierScoreWeights = SupplierScoreWeights(),
                         *, as_of: datetime | None = None) -> dict:
    """Fill rate counts fully received orders and short orders that are past
    the promised lead time (the shortfall is late, so it counts against the
    supplier). Short orders still inside the promise are not judged yet; with
    no promise set they are left out and reported as a gap."""
    as_of = as_of or datetime.now(timezone.utc)
    gaps: list[str] = []
    unjudged_short = 0
    lead_days: list[Decimal] = []
    on_time = 0
    timed = 0
    ordered = filled = ZERO
    for po in history.orders:
        if po.approved_at and po.first_receipt_at and po.first_receipt_at > po.approved_at:
            days = Decimal(str((po.first_receipt_at - po.approved_at).total_seconds())) / SECONDS_PER_DAY
            lead_days.append(days)
            if history.promised_lead_days is not None:
                timed += 1
                if days <= history.promised_lead_days:
                    on_time += 1
        overdue = (po.approved_at is not None and history.promised_lead_days is not None
                   and po.approved_at + timedelta(days=history.promised_lead_days) < as_of)
        if po.closed or (po.first_receipt_at is not None and overdue):
            ordered += po.qty_ordered
            filled += po.qty_received
        elif po.first_receipt_at is not None and po.qty_received < po.qty_ordered \
                and history.promised_lead_days is None:
            unjudged_short += 1
    accepted = sum((r.accepted for r in history.receipts), ZERO)
    damaged = sum((r.damaged + r.quarantined for r in history.receipts), ZERO)
    delivered = accepted + damaged
    if history.promised_lead_days is None:
        gaps.append("promised_lead_time_not_set")
    if not lead_days:
        gaps.append("no_received_purchase_orders")
    if delivered == 0:
        gaps.append("no_inspected_receipts")
    if unjudged_short:
        gaps.append("short_orders_not_scored_without_promised_lead_time")
    card = supplier_scorecard(SupplierObservation(
        company_id=company_id, supplier_id=history.supplier,
        units_ordered=ordered, units_filled=filled,
        units_delivered=delivered, units_damaged=damaged,
        on_time_shipments=on_time, received_shipments=timed,
        source_record_id=f"purchasing_ledger:supplier:{history.supplier}",
        source_revision=f"orders={len(history.orders)};receipts={len(history.receipts)}",
    ), weights)
    median = _median(lead_days)
    spread = max(lead_days) - min(lead_days) if len(lead_days) >= 2 else None
    changes = price_changes(history.prices)
    increases = [c for c in changes if c["change_pct"] > 0]
    return {
        "supplier": history.supplier,
        "purchase_orders": len(history.orders),
        "on_time_pct": card.on_time_pct,
        "fill_rate_pct": card.fill_rate_pct,
        "damage_rate_pct": card.damage_rate_pct,
        "composite_score": card.composite_score,
        "promised_lead_days": history.promised_lead_days,
        "median_lead_days": median,
        "lead_time_spread_days": spread,
        "price_changes": changes,
        "price_increases": len(increases),
        "gaps": sorted(set(gaps) | set(card.gaps) - {"missing_source_revision"}),
    }
