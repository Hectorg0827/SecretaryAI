"""Container fill / MOQ planning, safety stock, horizon incl. on-water, slow/aging flags."""
from datetime import date
from decimal import Decimal as D

from app.intelligence.wholesale_distribution.logistics.inventory_planning import (
    PlanningInput, SupplyProfile, inbound_quantities, plan_container, plan_sku, plan_supplier_container,
)
from app.intelligence.wholesale_distribution.logistics.journey import (
    LogisticsEvent, ShipmentLedger, SourceType,
)

AS_OF = date(2026, 12, 21)
PROFILE = SupplyProfile(cases_per_pallet=60, pallets_per_20ft=10, pallets_per_40ft=20,
                        moq_cases=D(300), lead_time_days=60, service_level=D("0.950"))


def test_reorder_point_safety_stock_and_container_fill():
    plan = plan_sku(PlanningInput("RIOJA", on_hand=D(500), avg_daily_demand=D(10),
                                  daily_demand_std=D(4), profile=PROFILE), AS_OF)
    # SS = ceil(1.645 * 4 * sqrt(60)) = ceil(50.97) = 51 ; ROP = 600 + 51
    assert plan.safety_stock == D(51)
    assert plan.reorder_point == D(651)
    assert plan.status == "order_now"
    # 651 + 600 - 500 = 751 -> 13 pallets = 780 cases
    assert plan.suggested_order_cases == D(780)
    cp = plan.container_plan
    assert (cp.container, cp.count, cp.pallets, cp.capacity_pallets) == ("40ft", 1, 13, 20)
    assert cp.fill_pct == D("65.0")
    assert cp.top_up_cases == D(420)
    assert all(isinstance(v, D) for v in (plan.safety_stock, plan.reorder_point, plan.suggested_order_cases))


def test_on_water_extends_horizon_and_suppresses_order():
    base = PlanningInput("RIOJA", on_hand=D(200), avg_daily_demand=D(10), daily_demand_std=D(4),
                         profile=PROFILE)
    without = plan_sku(base, AS_OF)
    base.on_water = D(1200)
    withw = plan_sku(base, AS_OF)
    assert without.days_cover_on_hand == D("20.0") == withw.days_cover_on_hand
    assert withw.days_cover_with_inbound == D("140.0")
    assert withw.status == "ok" and withw.suggested_order_cases == 0


def test_moq_raises_small_orders():
    p = SupplyProfile(cases_per_pallet=50, pallets_per_20ft=10, moq_cases=D(500), lead_time_days=10)
    plan = plan_sku(PlanningInput("X", on_hand=D(5), avg_daily_demand=D(2), daily_demand_std=D(1), profile=p), AS_OF)
    assert plan.suggested_order_cases == D(500)
    assert any("minimum order" in n for n in plan.notes)


def test_unmeasured_demand_is_unassessed_not_guessed():
    plan = plan_sku(PlanningInput("X", on_hand=D(10), profile=PROFILE), AS_OF)
    assert plan.status == "unassessed"
    assert plan.reorder_point is None and plan.suggested_order_cases == 0


def test_estimated_safety_stock_is_labelled():
    plan = plan_sku(PlanningInput("X", on_hand=D(10000), avg_daily_demand=D(16), profile=PROFILE), AS_OF)
    assert plan.safety_stock_basis.startswith("estimated_poisson")
    assert plan.safety_stock == D(51)  # ceil(1.645*4*sqrt(60))


def test_override_safety_stock_wins():
    p = SupplyProfile(lead_time_days=30, safety_stock_override=D(100))
    plan = plan_sku(PlanningInput("X", on_hand=D(1000), avg_daily_demand=D(5), profile=p), AS_OF)
    assert plan.safety_stock == D(100) and plan.reorder_point == D(250)


def test_slow_mover_dead_stock_aging_and_expiry_flags():
    slow = plan_sku(PlanningInput("S", on_hand=D(5000), avg_daily_demand=D(10), daily_demand_std=D(2),
                                  profile=PROFILE, last_sale_date=date(2026, 8, 1),
                                  lots=[{"lot_code": "OLD", "age_days": 400, "expiry_date": date(2027, 1, 10)}]),
                    AS_OF)
    assert slow.status == "overstock"
    assert {"slow_mover", "no_sale_90_days", "aging_stock:OLD", "expiring_soon:OLD"} <= set(slow.flags)
    dead = plan_sku(PlanningInput("D", on_hand=D(10), avg_daily_demand=D(0), profile=PROFILE), AS_OF)
    assert "dead_stock" in dead.flags


def test_container_plan_needs_pack_data():
    assert plan_container(D(100), SupplyProfile()).container == "unknown"
    assert plan_container(D(100), SupplyProfile(cases_per_pallet=50)).container == "pallets_only"
    # 25 pallets: one 40ft (20) is too small -> 2x20ft(30) vs 2x40ft(40): pick 2x20ft? 1x40+... least unused
    cp = plan_container(D(1500), SupplyProfile(cases_per_pallet=60, pallets_per_20ft=10, pallets_per_40ft=20))
    assert (cp.container, cp.count, cp.capacity_pallets) == ("20ft", 3, 30)


def test_supplier_consolidation():
    p = {"A": PROFILE, "B": PROFILE}
    a = plan_sku(PlanningInput("A", on_hand=D(500), avg_daily_demand=D(10), daily_demand_std=D(4), profile=PROFILE), AS_OF)
    b = plan_sku(PlanningInput("B", on_hand=D(500), avg_daily_demand=D(10), daily_demand_std=D(4), profile=PROFILE), AS_OF)
    cp = plan_supplier_container([a, b], p)
    assert cp.pallets == 26 and cp.container == "20ft" and cp.count == 3


def test_inbound_quantities_from_ledger():
    cid = "11111111-1111-4111-8111-111111111111"
    led = ShipmentLedger(cid)
    for sid in ("S1", "S2"):
        led.ingest(LogisticsEvent(company_id=cid, shipment_id=sid, kind="shipment_created", source=SourceType.ERP,
                                  payload={"mode": "ocean", "lines": [{"sku": "rioja", "qty_cases": 800}]}))
    led.ingest(LogisticsEvent(company_id=cid, shipment_id="S1", kind="milestone", code="vessel_departed",
                              source=SourceType.CARRIER_API, occurred_at="2026-12-01"))
    q = inbound_quantities(led.shipments())
    assert q == {"RIOJA": {"on_water": D(800), "on_order": D(800)}}
