"""
Inventory planning for importers (exact Decimal arithmetic).

Per SKU:
* safety stock and reorder point (service-level z-score × demand variability
  over the lead time; a per-SKU override wins),
* inventory horizon — days of cover from stock on hand alone and including
  stock on the water / on order (from the shipment ledger),
* suggested order quantity respecting MOQ, full pallets and container fill
  (20' / 40'), with a top-up suggestion when a container would ship part-empty,
* slow-mover, dead-stock and aging/expiry flags (aging uses the lot ledger).

Rules: nothing is invented. Without a measured sales rate the SKU is
``unassessed`` and gets no order suggestion. When demand variability is not
measured the safety stock is labelled as an estimate (Poisson assumption).
This module only proposes; any PO still goes through the approval workflow.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Optional

Z_SCORES = {
    Decimal("0.880"): Decimal("1.175"), Decimal("0.930"): Decimal("1.476"),
    Decimal("0.950"): Decimal("1.645"), Decimal("0.970"): Decimal("1.881"),
    Decimal("0.990"): Decimal("2.326"),
}
DEFAULT_SERVICE_LEVEL = Decimal("0.950")
SLOW_MOVER_COVER_DAYS = Decimal(180)
NO_SALE_DAYS = 90
AGING_DAYS = 365
EXPIRY_WARNING_DAYS = 90
CONTAINER_TOP_UP_BELOW = Decimal("0.80")
ZERO = Decimal(0)


def _ceil(x: Decimal) -> Decimal:
    return x.to_integral_value(rounding=ROUND_CEILING)


def _q(x: Decimal, places: str = "0.01") -> Decimal:
    return x.quantize(Decimal(places), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class SupplyProfile:
    cases_per_pallet: Optional[int] = None
    pallets_per_20ft: Optional[int] = None
    pallets_per_40ft: Optional[int] = None
    moq_cases: Optional[Decimal] = None
    lead_time_days: Optional[int] = None
    service_level: Optional[Decimal] = None
    safety_stock_override: Optional[Decimal] = None


@dataclass
class PlanningInput:
    sku: str
    name: str = ""
    on_hand: Decimal = ZERO
    committed: Decimal = ZERO
    on_water: Decimal = ZERO          # departed origin, not yet received
    on_order: Decimal = ZERO          # ordered/booked, not yet departed
    avg_daily_demand: Optional[Decimal] = None   # None = not measured
    daily_demand_std: Optional[Decimal] = None   # None = not measured
    last_sale_date: Optional[date] = None
    lots: list[dict] = field(default_factory=list)  # {lot_code, on_hand_cases, age_days, expiry_date}
    profile: SupplyProfile = field(default_factory=SupplyProfile)
    default_lead_time_days: int = 60


@dataclass
class ContainerPlan:
    container: str            # "20ft" | "40ft" | "pallets_only" | "unknown"
    count: int
    pallets: int
    capacity_pallets: int
    fill_pct: Optional[Decimal]
    top_up_cases: Decimal
    note: str

    def to_dict(self) -> dict:
        return {"container": self.container, "count": self.count, "pallets": self.pallets,
                "capacity_pallets": self.capacity_pallets,
                "fill_pct": str(self.fill_pct) if self.fill_pct is not None else None,
                "top_up_cases": str(self.top_up_cases), "note": self.note}


@dataclass
class SkuPlan:
    sku: str
    name: str
    status: str               # order_now | order_soon | ok | overstock | unassessed
    safety_stock: Optional[Decimal]
    safety_stock_basis: str
    reorder_point: Optional[Decimal]
    lead_time_days: int
    inventory_position: Decimal
    days_cover_on_hand: Optional[Decimal]
    days_cover_with_inbound: Optional[Decimal]
    suggested_order_cases: Decimal
    container_plan: Optional[ContainerPlan]
    flags: list[str]
    notes: list[str]
    on_hand: Decimal
    on_water: Decimal
    on_order: Decimal

    def to_dict(self) -> dict:
        def s(v):
            return None if v is None else str(v)
        return {
            "sku": self.sku, "name": self.name, "status": self.status,
            "on_hand": s(self.on_hand), "on_water": s(self.on_water), "on_order": s(self.on_order),
            "inventory_position": s(self.inventory_position),
            "safety_stock": s(self.safety_stock), "safety_stock_basis": self.safety_stock_basis,
            "reorder_point": s(self.reorder_point), "lead_time_days": self.lead_time_days,
            "days_cover_on_hand": s(self.days_cover_on_hand),
            "days_cover_with_inbound": s(self.days_cover_with_inbound),
            "suggested_order_cases": s(self.suggested_order_cases),
            "container_plan": self.container_plan.to_dict() if self.container_plan else None,
            "flags": self.flags, "notes": self.notes,
        }


def plan_container(cases: Decimal, profile: SupplyProfile) -> ContainerPlan:
    """Smallest container set that holds the order, with fill and top-up."""
    cpp = profile.cases_per_pallet
    if not cpp:
        return ContainerPlan("unknown", 0, 0, 0, None, ZERO,
                             "Cases per pallet not set; container fill cannot be planned.")
    pallets = int(_ceil(cases / Decimal(cpp))) if cases > 0 else 0
    p20, p40 = profile.pallets_per_20ft, profile.pallets_per_40ft
    options = [(n, c) for n, c in (("20ft", p20), ("40ft", p40)) if c]
    if not options:
        return ContainerPlan("pallets_only", 0, pallets, 0, None, ZERO,
                             f"{pallets} pallet(s). Pallets per container not set.")
    best = None
    for name, cap in options:
        count = max(1, -(-pallets // cap))
        capacity = count * cap
        # Prefer least unused space, then fewer containers.
        score = (capacity - pallets, count)
        if best is None or score < best[0]:
            best = (score, name, count, capacity)
    _, name, count, capacity = best
    fill = _q(Decimal(pallets) / Decimal(capacity) * 100, "0.1") if capacity else None
    top_up = ZERO
    note = f"{count} × {name} container(s), {pallets} of {capacity} pallets ({fill}% full)."
    if fill is not None and fill < CONTAINER_TOP_UP_BELOW * 100:
        top_up = Decimal((capacity - pallets) * cpp)
        note += (f" Adding about {top_up} cases (or other SKUs from the same supplier) would fill it "
                 "and lower freight cost per case.")
    return ContainerPlan(name, count, pallets, capacity, fill, top_up, note)


def plan_sku(item: PlanningInput, as_of: date) -> SkuPlan:
    p = item.profile
    lt = p.lead_time_days or item.default_lead_time_days
    notes: list[str] = []
    if not p.lead_time_days:
        notes.append(f"Lead time not set for this SKU; using {lt} days.")
    flags: list[str] = []
    position = item.on_hand - item.committed + item.on_water + item.on_order

    for lot in item.lots:
        age, expiry = lot.get("age_days"), lot.get("expiry_date")
        if age is not None and age >= AGING_DAYS:
            flags.append(f"aging_stock:{lot.get('lot_code')}")
        if expiry and (expiry - as_of).days <= EXPIRY_WARNING_DAYS:
            flags.append(f"expiring_soon:{lot.get('lot_code')}")
    if item.on_hand > 0 and item.last_sale_date and (as_of - item.last_sale_date).days >= NO_SALE_DAYS:
        flags.append("no_sale_90_days")

    rate = item.avg_daily_demand
    if rate is None:
        notes.append("Sales rate not measured; reorder point and order size not assessed.")
        return SkuPlan(item.sku, item.name, "unassessed", p.safety_stock_override,
                       "override" if p.safety_stock_override is not None else "not_assessed", None, lt,
                       position, None, None, ZERO, None, flags, notes, item.on_hand, item.on_water,
                       item.on_order)
    if rate == 0:
        if item.on_hand > 0:
            flags.append("dead_stock")
        return SkuPlan(item.sku, item.name, "overstock" if item.on_hand > 0 else "ok",
                       p.safety_stock_override or ZERO, "no_recorded_demand", ZERO, lt, position,
                       None, None, ZERO, None, flags, notes, item.on_hand, item.on_water, item.on_order)

    level = p.service_level if p.service_level in Z_SCORES else DEFAULT_SERVICE_LEVEL
    z = Z_SCORES[level]
    if p.safety_stock_override is not None:
        ss, basis = p.safety_stock_override, "override"
    else:
        if item.daily_demand_std is not None:
            sigma, basis = item.daily_demand_std, f"measured_variability_{level}"
        else:
            sigma, basis = rate.sqrt(), f"estimated_poisson_{level}"
            notes.append("Demand variability not measured; safety stock is an estimate.")
        ss = _ceil(z * sigma * Decimal(lt).sqrt())
    rop = _ceil(rate * lt + ss)
    cover_now = _q((item.on_hand - item.committed) / rate, "0.1")
    cover_all = _q(position / rate, "0.1")
    if cover_all > SLOW_MOVER_COVER_DAYS:
        flags.append("slow_mover")

    suggested = ZERO
    container = None
    if position <= rop:
        # Cover lead-time demand + safety stock + one more lead time of demand.
        suggested = _ceil(rop + rate * lt - position)
        if p.moq_cases and suggested < p.moq_cases:
            notes.append(f"Raised to supplier minimum order of {p.moq_cases} cases.")
            suggested = _ceil(p.moq_cases)
        if p.cases_per_pallet:
            suggested = _ceil(suggested / p.cases_per_pallet) * p.cases_per_pallet
        container = plan_container(suggested, p)
        status = "order_now" if position <= ss or cover_all <= lt else "order_soon"
    else:
        status = "overstock" if "slow_mover" in flags else "ok"
    return SkuPlan(item.sku, item.name, status, ss, basis, rop, lt, position, cover_now, cover_all,
                   suggested, container, flags, notes, item.on_hand, item.on_water, item.on_order)


def plan_supplier_container(plans: list[SkuPlan], profiles: dict[str, SupplyProfile]) -> Optional[ContainerPlan]:
    """Consolidate several SKUs' suggested orders from one supplier into containers."""
    pallets = 0
    caps20 = caps40 = None
    for plan in plans:
        prof = profiles.get(plan.sku)
        if not prof or not prof.cases_per_pallet or plan.suggested_order_cases <= 0:
            continue
        pallets += int(_ceil(plan.suggested_order_cases / prof.cases_per_pallet))
        caps20 = caps20 or prof.pallets_per_20ft
        caps40 = caps40 or prof.pallets_per_40ft
    if pallets == 0:
        return None
    return plan_container(Decimal(pallets), SupplyProfile(cases_per_pallet=1, pallets_per_20ft=caps20,
                                                          pallets_per_40ft=caps40))


def inbound_quantities(shipments: list) -> dict[str, dict[str, Decimal]]:
    """On-water vs on-order cases per SKU from open journey-ledger shipments."""
    out: dict[str, dict[str, Decimal]] = {}
    for s in shipments:
        if getattr(s, "cancelled", False) or s.has("warehouse_received") or s.has("inventory_reconciled"):
            continue
        bucket = "on_water" if (s.has("vessel_departed") or s.has("gate_in_origin")) else "on_order"
        for line in s.lines:
            sku = str(line.sku).strip().upper()
            qty = Decimal(str(line.qty_cases))
            if qty <= 0:
                continue
            slot = out.setdefault(sku, {"on_water": ZERO, "on_order": ZERO})
            slot[bucket] += qty
    return out
