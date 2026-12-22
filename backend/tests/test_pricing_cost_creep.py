"""Cost creep detection across shipments from stored cost records."""
from datetime import date
from decimal import Decimal

import pytest

from app.intelligence.pricing.cost_creep import (
    CostPoint, detect_cost_creep, points_from_cost_lines, points_from_logistics_events,
)

TODAY = date(2026, 12, 15)


def snap(i, sku="RUM", day="2026-0{}-01", cases="1000", created="2026-01-01", status="provisional"):
    return {"id": f"s{i}", "sku": sku, "shipment_ref": f"SH{i}", "cost_as_of": day.format(i + 1),
            "accepted_cases": cases, "created_at": created, "evidence_status": status}


def cl(i, component, amount):
    return {"cost_snapshot_id": f"s{i}", "component": component, "cost_per_case": amount}


def test_freight_up_eight_percent_over_three_shipments_with_yearly_impact():
    snaps = [snap(1), snap(2), snap(3)]
    lines = [cl(1, "international_freight", "2.00"), cl(1, "domestic_freight", "0.50"),
             cl(2, "international_freight", "2.10"), cl(2, "domestic_freight", "0.50"),
             cl(3, "international_freight", "2.20"), cl(3, "domestic_freight", "0.50"),
             cl(1, "product", "50"), cl(2, "product", "50"), cl(3, "product", "50"),
             cl(1, "warehouse_storage", "9")]
    points, skipped = points_from_cost_lines(snaps, lines)
    assert skipped == 0
    out = detect_cost_creep(points, today=TODAY)
    assert len(out["alerts"]) == 1
    alert = out["alerts"][0]
    assert alert["alert_type"] == "cost_creep" and alert["component"] == "freight"
    assert alert["change_pct"] == "8.0"
    assert alert["per_case_change"] == "0.2000"
    # 3,000 cases received in the last year x $0.20
    assert alert["yearly_impact"] == "600.00"
    fob = next(t for t in out["trends"] if t["component"] == "fob")
    assert fob["status"] == "stable"
    assert not any(t["component"] == "other" for t in out["trends"])  # warehouse excluded


def test_company_supplied_volume_and_critical_severity():
    points = [CostPoint("RUM", f"S{i}", date(2026, i, 1), "duty", Decimal(v), Decimal("10"),
                        "pricing_cost_lines", True) for i, v in ((1, "10"), (2, "11"), (3, "12"))]
    out = detect_cost_creep(points, today=TODAY, annual_volume={"RUM": Decimal("6000")})
    alert = out["alerts"][0]
    assert alert["yearly_impact"] == "12000.00" and alert["severity"] == "critical"
    assert out["trends"][0]["annual_volume_basis"] == "company_supplied"


def test_zigzag_or_small_change_is_not_creep_and_short_history_is_labelled():
    zig = [CostPoint("RUM", f"S{i}", date(2026, i, 1), "freight", Decimal(v), Decimal("1"),
                     "pricing_cost_lines", True) for i, v in ((1, "10"), (2, "9"), (3, "12"))]
    small = [CostPoint("GIN", f"S{i}", date(2026, i, 1), "freight", Decimal(v), Decimal("1"),
                       "pricing_cost_lines", True) for i, v in ((1, "10"), (2, "10.1"), (3, "10.2"))]
    short = [CostPoint("VOD", "S1", date(2026, 1, 1), "freight", Decimal("1"), Decimal("1"),
                       "pricing_cost_lines", True)]
    out = detect_cost_creep(zig + small + short, today=TODAY)
    assert out["alerts"] == []
    status = {t["scope"]: t["status"] for t in out["trends"]}
    assert status == {"RUM": "stable", "GIN": "stable", "VOD": "insufficient_history"}
    with pytest.raises(ValueError):
        detect_cost_creep([], today=TODAY, window=1)


def test_latest_snapshot_revision_wins_and_bad_rows_are_counted():
    snaps = [snap(1, created="2026-01-01"), {**snap(1, created="2026-02-01"), "id": "s1b"},
             {"id": "x", "sku": "", "shipment_ref": "Q", "cost_as_of": "2026-01-01", "accepted_cases": "1"}]
    lines = [cl(1, "duty", "1"), {"cost_snapshot_id": "s1b", "component": "duty", "cost_per_case": "2"}]
    points, skipped = points_from_cost_lines(snaps, lines)
    assert skipped == 1
    assert [p.per_case for p in points] == [Decimal("2")]


def _ev(sid, kind, payload, source="erp", at="2026-01-01", ref="", rec="1"):
    return {"shipment_id": sid, "kind": kind, "payload": payload, "source": source,
            "occurred_at": at, "source_ref": ref, "recorded_at": rec, "event_id": rec}


def test_logistics_ledger_costs_work_without_module_and_dedupe_resent_lines():
    events = []
    for n, freight in enumerate(("1000", "1100", "1200"), start=1):
        sid = f"SHIP{n}"
        events.append(_ev(sid, "shipment_created", {"lines": [{"sku": "RUM", "qty_cases": 500, "unit_cost": "40"}]},
                          at=f"2026-0{n}-01", rec=f"{n}a"))
        events.append(_ev(sid, "cost", {"component": "ocean_freight", "amount_usd": "999"},
                          at=f"2026-0{n}-02", ref=f"INV{n}", rec=f"{n}b"))
        # Same invoice line re-sent: replaces, never double counts.
        events.append(_ev(sid, "cost", {"component": "ocean_freight", "amount_usd": freight},
                          at=f"2026-0{n}-02", ref=f"INV{n}", rec=f"{n}c"))
    events.append(_ev("SHIP4", "shipment_created", {"cancelled": True}, rec="9"))
    events.append(_ev("SHIP4", "cost", {"component": "ocean_freight", "amount_usd": "5"}, rec="9b"))
    # Unverified source cannot set lines.
    events.append(_ev("SHIP1", "shipment_updated", {"lines": [{"qty_cases": 1}]}, source="email_parsed", rec="9c"))
    points, skipped = points_from_logistics_events(events)
    out = detect_cost_creep(points, today=TODAY)
    freight = next(t for t in out["trends"] if t["component"] == "freight")
    assert [s["per_case"] for s in freight["shipments"]] == ["2.0000", "2.2000", "2.4000"]
    assert out["alerts"][0]["yearly_impact"] == "600.00"   # $0.40 x 1,500 cases
    fob = next(t for t in out["trends"] if t["component"] == "fob")
    assert fob["status"] == "stable"


def test_cost_creep_alert_type_composes_ui_only_logistics_alert():
    from app.intelligence.wholesale_distribution.logistics.notifications import AlertType, NotificationRouter

    alert = {"severity": "alert", "message": "Freight per case rose 8.0%.", "scope": "RUM",
             "component": "freight", "component_label": "Freight"}
    built = NotificationRouter(company_id="c1", role_email_map={"owner": ["o@example.com"]}).build_alert(AlertType.COST_CREEP, alert)
    assert AlertType("cost_creep") is AlertType.COST_CREEP
    assert "Cost creep" in built.subject and "Freight per case rose 8.0%." in built.body
    assert built.severity == "alert"
    assert built.recipients == [] and built.digest_recipients == []   # UI only


def test_different_currencies_are_never_compared_as_one_trend():
    snaps = [snap(1), snap(2), snap(3)]
    snaps[0]["currency"], snaps[1]["currency"], snaps[2]["currency"] = "USD", "EUR", "CAD"
    lines = [cl(1, "international_freight", "2.00"), cl(2, "international_freight", "2.10"),
             cl(3, "international_freight", "2.20")]
    points, _ = points_from_cost_lines(snaps, lines)
    out = detect_cost_creep(points, today=TODAY)
    assert out["alerts"] == []   # USD 2.00 -> EUR 2.10 -> CAD 2.20 is not a 10% rise
    assert sorted(t["currency"] for t in out["trends"]) == ["CAD", "EUR", "USD"]
    assert {t["status"] for t in out["trends"]} == {"insufficient_history"}


def test_same_currency_series_still_alerts_with_its_currency_and_full_volume():
    snaps = [snap(i) for i in range(1, 5)]
    for s in snaps:
        s["currency"] = "EUR"
    snaps[3]["currency"] = "USD"   # one USD shipment must not break the EUR trend
    lines = [cl(1, "duty", "2.00"), cl(2, "duty", "2.10"), cl(3, "duty", "2.20"), cl(4, "duty", "9.00")]
    points, _ = points_from_cost_lines(snaps, lines)
    out = detect_cost_creep(points, today=TODAY)
    [alert] = out["alerts"]
    assert alert["currency"] == "EUR" and alert["change_pct"] == "10.0"
    # 4 shipments x 1,000 cases received (cases are currency-independent) x EUR 0.20
    assert alert["yearly_impact"] == "800.00"
    assert "EUR 2.00 to EUR 2.20" in alert["message"] and "$" not in alert["message"]
