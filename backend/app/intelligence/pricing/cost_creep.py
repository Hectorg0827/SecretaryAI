"""Cost creep detector: per-component cost trend across recent shipments.

Example: "Freight per case rose 8% over the last 3 shipments; at 4,000 cases a
year that is $1,920 a year." Works purely from recorded cost records:

* ``pricing_cost_snapshots`` + ``pricing_cost_lines`` (per SKU, per case), and
* the append-only ``logistics_events`` ledger (shipment-level cost events),
  read directly, so it works even when the Logistics module switch is off.

Exact ``Decimal`` throughout. Yearly impact = per-case change x annual
volume; when the volume is unknown the impact is ``None``, never a guess.
Detection only: nothing is ordered, priced or sent.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Mapping, Optional

from app.intelligence.pricing.integrity import money, parse_day, qty, to_decimal

ZERO = Decimal("0")
HUNDRED = Decimal("100")
ALERT_TYPE = "cost_creep"
CRITICAL_YEARLY_IMPACT = Decimal("10000")

# Component -> reporting group. Unknown components are kept as "other".
PRICING_COMPONENT_GROUP = {
    "product": "fob",
    "international_freight": "freight", "domestic_freight": "freight",
    "fuel_surcharge": "freight", "origin_charges": "freight",
    "duty": "duty", "customs_brokerage": "broker", "insurance": "insurance",
    "port_fees": "port_fees", "demurrage": "port_fees", "exam_fees": "port_fees",
    "excise": "excise", "other_taxes": "other_taxes",
}
LOGISTICS_COMPONENT_GROUP = {
    "ocean_freight": "freight", "freight": "freight", "drayage": "freight",
    "ground_freight": "freight", "fuel_surcharge": "freight", "origin_charges": "freight",
    "customs_duty": "duty", "broker_fees": "broker", "insurance": "insurance",
    "port_charges": "port_fees", "demurrage": "port_fees", "exam_fees": "port_fees",
}
GROUP_LABELS = {
    "fob": "FOB (product cost)", "freight": "Freight", "duty": "Duty", "broker": "Customs broker",
    "insurance": "Insurance", "port_fees": "Port fees", "excise": "Excise", "other_taxes": "Other taxes",
}
VERIFIED_LOGISTICS_SOURCES = frozenset({"erp", "forwarder_api", "broker_edi", "user_confirmed", "document_validated"})
UNVERIFIED_LOGISTICS_SOURCES = frozenset({"email_parsed", "ai_inferred", "document_extracted", "manual_note"})


@dataclass(frozen=True)
class CostPoint:
    """One shipment's cost per case for one component group and scope."""
    scope: str            # SKU, or "ALL" for shipment-level ledger costs
    shipment_ref: str
    as_of: date
    group: str
    per_case: Decimal
    cases: Decimal
    source: str           # pricing_cost_lines | logistics_ledger
    verified: bool
    # Costs are only ever compared within one currency (no FX conversion).
    currency: str = "USD"


# ─── Readers (pure, over raw rows) ───────────────────────────────────────────


def points_from_cost_lines(snapshots: Iterable[Mapping], lines: Iterable[Mapping]) -> tuple[list[CostPoint], int]:
    """Points from pricing cost snapshots; latest revision per (sku, shipment) wins."""
    skipped = 0
    chosen: dict[tuple[str, str], Mapping] = {}
    for snap in snapshots:
        sku = str(snap.get("sku") or "").strip()
        ref = str(snap.get("shipment_ref") or "").strip()
        day = parse_day(snap.get("cost_as_of"))
        cases = to_decimal(snap.get("accepted_cases"))
        if not sku or not ref or day is None or cases is None or cases <= 0 or not snap.get("id"):
            skipped += 1
            continue
        key = (sku, ref)
        prior = chosen.get(key)
        if prior is None or str(snap.get("created_at") or "") > str(prior.get("created_at") or ""):
            chosen[key] = snap
    by_id = {str(s["id"]): s for s in chosen.values()}
    sums: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    for line in lines:
        snap_id = str(line.get("cost_snapshot_id") or "")
        if snap_id not in by_id:
            continue
        amount = to_decimal(line.get("cost_per_case"))
        if amount is None or amount < 0:
            skipped += 1
            continue
        group = PRICING_COMPONENT_GROUP.get(str(line.get("component") or ""))
        if group is None:
            continue  # warehouse/operating costs are not inbound cost creep
        sums[(snap_id, group)] += amount
    points = []
    for (snap_id, group), per_case in sums.items():
        snap = by_id[snap_id]
        points.append(CostPoint(
            scope=str(snap["sku"]).strip(), shipment_ref=str(snap["shipment_ref"]).strip(),
            as_of=parse_day(snap["cost_as_of"]), group=group, per_case=per_case,
            cases=to_decimal(snap["accepted_cases"]), source="pricing_cost_lines",
            verified=snap.get("evidence_status") == "reconciled",
            currency=str(snap.get("currency") or "USD").strip().upper(),
        ))
    return points, skipped


def points_from_logistics_events(events: Iterable[Mapping]) -> tuple[list[CostPoint], int]:
    """Shipment-level points from raw ledger events, without the float ledger.

    Mirrors the ledger's rules: a re-sent invoice line (same reference and
    component) replaces the earlier one; unverified sources cannot set the
    shipment's lines; cancelled shipments are ignored.
    """
    skipped = 0
    ships: dict[str, dict] = {}
    for ev in sorted(events, key=lambda e: (str(e.get("recorded_at") or ""), str(e.get("event_id") or ""))):
        sid = str(ev.get("shipment_id") or "")
        kind = ev.get("kind")
        payload = ev.get("payload") if isinstance(ev.get("payload"), Mapping) else {}
        source = str(ev.get("source") or "")
        if not sid:
            skipped += 1
            continue
        ship = ships.setdefault(sid, {"lines": [], "costs": [], "cancelled": False, "dates": []})
        if kind in ("shipment_created", "shipment_updated") and source not in UNVERIFIED_LOGISTICS_SOURCES:
            if isinstance(payload.get("lines"), list) and payload["lines"]:
                ship["lines"] = payload["lines"]
            if payload.get("cancelled") is True:
                ship["cancelled"] = True
        elif kind == "cost":
            amount = to_decimal(payload.get("amount_usd"))
            component = str(payload.get("component") or "other")
            if amount is None:
                skipped += 1
                continue
            ref = str(ev.get("source_ref") or payload.get("invoice_number") or "")
            if ref:
                ship["costs"] = [c for c in ship["costs"] if not (c[0] == ref and c[1] == component)]
            ship["costs"].append((ref, component, amount, source in VERIFIED_LOGISTICS_SOURCES))
            day = parse_day(ev.get("occurred_at")) or parse_day(ev.get("recorded_at"))
            if day:
                ship["dates"].append(day)
    points = []
    for sid, ship in ships.items():
        if ship["cancelled"] or not ship["costs"] or not ship["dates"]:
            continue
        cases = ZERO
        product = ZERO
        product_known = True
        for line in ship["lines"]:
            if not isinstance(line, Mapping):
                continue
            q = to_decimal(line.get("qty_cases"))
            unit = to_decimal(line.get("unit_cost"))
            if q is None or q <= 0:
                continue
            cases += q
            if unit is None or unit <= 0:
                product_known = False
            else:
                product += q * unit
        if cases <= 0:
            skipped += 1
            continue
        as_of = min(ship["dates"])
        groups: dict[str, list] = defaultdict(lambda: [ZERO, True])
        for _ref, component, amount, verified in ship["costs"]:
            g = groups[LOGISTICS_COMPONENT_GROUP.get(component, "other")]
            g[0] += amount
            g[1] = g[1] and verified
        for group, (total, verified) in groups.items():
            points.append(CostPoint(scope="ALL", shipment_ref=sid, as_of=as_of, group=group,
                                    per_case=total / cases, cases=cases, source="logistics_ledger",
                                    verified=verified))
        if product_known and product > 0:
            points.append(CostPoint(scope="ALL", shipment_ref=sid, as_of=as_of, group="fob",
                                    per_case=product / cases, cases=cases, source="logistics_ledger",
                                    verified=True))
    return points, skipped


# ─── Detection ───────────────────────────────────────────────────────────────


def _pct(new: Decimal, old: Decimal) -> Optional[Decimal]:
    return None if old == 0 else (new - old) / old * HUNDRED


def detect_cost_creep(
    points: Iterable[CostPoint], *, today: date, window: int = 3,
    threshold_pct: Decimal = Decimal("5"), annual_volume: Optional[Mapping[str, Decimal]] = None,
) -> dict:
    """Series per (source, scope, group, currency); flags a steady rise over ``window`` shipments.

    Shipments costed in different currencies are separate series: a USD 2.00
    then EUR 2.10 cost is never read as a 5% increase.
    """
    if window < 2:
        raise ValueError("window must be at least 2 shipments")
    series: dict[tuple[str, str, str, str], dict[str, CostPoint]] = defaultdict(dict)
    for p in points:
        key = (p.source, p.scope, p.group, p.currency)
        existing = series[key].get(p.shipment_ref)
        if existing is None or p.as_of > existing.as_of:
            series[key][p.shipment_ref] = p
    year_ago = today - timedelta(days=365)
    # Cases are currency-independent: received volume counts every shipment once.
    received_cases: dict[tuple[str, str, str], dict[str, Decimal]] = defaultdict(dict)
    for (source, scope, group, _currency), by_ship in series.items():
        for p in by_ship.values():
            if p.as_of > year_ago:
                received_cases[(source, scope, group)][p.shipment_ref] = p.cases
    trends, alerts = [], []
    for (source, scope, group, currency), by_ship in sorted(series.items()):
        ordered = sorted(by_ship.values(), key=lambda p: (p.as_of, p.shipment_ref))
        # Annual volume: company-supplied when given, else cases received in 365 days.
        received = sum(received_cases[(source, scope, group)].values(), ZERO)
        supplied = (annual_volume or {}).get(scope)
        volume = supplied if supplied is not None else (received if received > 0 else None)
        volume_basis = "company_supplied" if supplied is not None else (
            "cases_received_last_365_days" if volume is not None else "unknown")
        recent = ordered[-window:]
        entry = {
            "source": source, "scope": scope, "component": group, "currency": currency,
            "component_label": GROUP_LABELS.get(group, group.replace("_", " ").title()),
            "shipments": [{"shipment_ref": p.shipment_ref, "as_of": p.as_of.isoformat(),
                           "per_case": str(p.per_case.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
                           "verified": p.verified} for p in ordered[-12:]],
            "shipments_in_window": len(recent),
            "annual_volume_cases": qty(volume), "annual_volume_basis": volume_basis,
            "status": "insufficient_history",
        }
        if len(recent) >= window:
            first, last = recent[0].per_case, recent[-1].per_case
            delta = last - first
            pct = _pct(last, first)
            steady = all(b.per_case >= a.per_case for a, b in zip(recent, recent[1:]))
            impact = delta * volume if volume is not None else None
            entry.update({
                "first_per_case": money(first), "last_per_case": money(last),
                "per_case_change": str(delta.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
                "change_pct": str(pct.quantize(Decimal("0.1"))) if pct is not None else None,
                "yearly_impact": money(impact),
                "includes_unverified_costs": any(not p.verified for p in recent),
                "status": "stable",
            })
            if delta > 0 and steady and pct is not None and pct >= threshold_pct:
                entry["status"] = "creeping_up"
                severity = "critical" if impact is not None and impact >= CRITICAL_YEARLY_IMPACT else "alert"
                scope_text = "all products" if scope == "ALL" else scope
                cur = "$" if currency == "USD" else f"{currency} "
                impact_text = f"about {cur}{money(impact)} a year" if impact is not None else "yearly impact unknown (volume not recorded)"
                alerts.append({
                    "alert_type": ALERT_TYPE, "severity": severity,
                    "title": f"{entry['component_label']} cost creeping up for {scope_text}",
                    "message": (f"{entry['component_label']} per case rose {entry['change_pct']}% over the last "
                                f"{len(recent)} shipments ({cur}{money(first)} to {cur}{money(last)}); {impact_text}."),
                    "scope": scope, "component": group, "source": source, "currency": currency,
                    "per_case_change": entry["per_case_change"], "change_pct": entry["change_pct"],
                    "yearly_impact": entry["yearly_impact"],
                    "includes_unverified_costs": entry["includes_unverified_costs"],
                    "suggested_next_step": "Review supplier/forwarder invoices and consider a price review draft; no price is changed automatically.",
                })
            elif delta < 0 and pct is not None and -pct >= threshold_pct:
                entry["status"] = "falling"
        trends.append(entry)
    alerts.sort(key=lambda a: (-(Decimal(a["yearly_impact"]) if a["yearly_impact"] else ZERO), a["title"]))
    return {
        "window_shipments": window, "threshold_pct": str(threshold_pct),
        "series_count": len(trends), "alerts": alerts, "trends": trends,
    }
