"""What-if scenario engine: exact Decimal margin impact with stated assumptions."""
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.leadership import what_if as wi
from leadership_fakes import FakeDB

CO = "co-a"


def prod(sku, brand, price, comps, cases=None):
    return wi.ProductEconomics(sku=sku, name=sku, brand=brand,
                               price_per_case=Decimal(price) if price is not None else None,
                               cost_components={k: Decimal(v) for k, v in comps.items()},
                               price_source="price book", cost_source="landed", cases_sold=cases)


PRODUCTS = [
    prod("CAN-750", "Cañita", "100", {"product": "50", "international_freight": "10", "duty": "5"}, Decimal("10")),
    prod("CAN-375", "Cañita", "60", {"product": "30", "domestic_freight": "2.50"}, Decimal("4")),
    prod("RUM-1", "Ron", "80", {"product": "40"}, Decimal("1")),
    prod("NOPRICE", "Ron", None, {"product": "1"}),
]


def test_freight_plus_ten_percent_by_brand_exact():
    out = wi.run_scenario(PRODUCTS, wi.Scenario(kind="freight_change", percent_change=Decimal("10")))
    can750 = next(p for p in out["products"] if p["sku"] == "CAN-750")
    assert can750["new_cost_per_case"] == "66.00" and can750["change_per_case"] == "-1.00"
    assert can750["margin_pct"] == "35.0" and can750["new_margin_pct"] == "34.0"
    assert can750["profit_change_90d"] == "-10.00"
    brand = out["by_brand"][0]
    assert brand["brand"] == "Cañita"
    # profit 35*10 + 27.5*4 = 460 ; change -1*10 + -0.25*4 = -11
    assert brand["gross_profit_90d"] == "460.00" and brand["profit_change_90d"] == "-11.00"
    reasons = {s["sku"]: s["reason"] for s in out["skipped"]}
    assert "freight" in reasons["RUM-1"] and "price" in reasons["NOPRICE"]
    assert out["assumptions"] and out["data_sources"] == ["landed", "price book"]


def test_price_change_and_brand_filter():
    out = wi.run_scenario(PRODUCTS, wi.Scenario(kind="price_change", percent_change=Decimal("-5"),
                                                brands=["ron"]))
    assert [p["sku"] for p in out["products"]] == ["RUM-1"]
    assert out["products"][0]["new_price_per_case"] == "76.00"
    assert out["products"][0]["new_margin_pct"] == "47.4"


def test_component_validation_and_bounds():
    with pytest.raises(ValueError):
        wi.run_scenario(PRODUCTS, wi.Scenario(kind="cost_component_change", percent_change=Decimal("1"),
                                              component="magic"))
    with pytest.raises(ValidationError):
        wi.Scenario(kind="price_change", percent_change=Decimal("-95"))
    duty = wi.run_scenario(PRODUCTS, wi.Scenario(kind="cost_component_change",
                                                 percent_change=Decimal("100"), component="duty"))
    assert [p["sku"] for p in duty["products"]] == ["CAN-750"]
    assert "Cañita" in wi.scenario_summary_text(duty)


async def test_loader_prefers_landed_cost_and_single_approved_price():
    db = FakeDB(
        pricing_cost_snapshots=[
            {"id": "s1", "company_id": CO, "sku": "CAN-750", "cost_as_of": "2026-01-01", "evidence_status": "provisional", "currency": "USD"},
            {"id": "s2", "company_id": CO, "sku": "CAN-750", "cost_as_of": "2026-06-01", "evidence_status": "reconciled", "currency": "USD"},
            {"id": "sx", "company_id": "other", "sku": "CAN-750", "cost_as_of": "2026-09-01", "evidence_status": "reconciled", "currency": "USD"},
        ],
        pricing_cost_lines=[
            {"company_id": CO, "cost_snapshot_id": "s2", "component": "product", "cost_per_case": "50.000001"},
            {"company_id": CO, "cost_snapshot_id": "s2", "component": "international_freight", "cost_per_case": "9"},
            {"company_id": CO, "cost_snapshot_id": "s1", "component": "product", "cost_per_case": "99"},
        ],
        pricing_price_book=[
            {"company_id": CO, "sku": "CAN-750", "list_price_per_case": "120", "status": "approved",
             "effective_from": "2026-01-01", "effective_to": None, "currency": "USD"},
            {"company_id": CO, "sku": "RUM-1", "list_price_per_case": "70", "status": "approved",
             "effective_from": "2026-01-01", "effective_to": None, "currency": "USD"},
            {"company_id": CO, "sku": "RUM-1", "list_price_per_case": "75", "status": "approved",
             "effective_from": "2026-01-01", "effective_to": None, "currency": "USD"},
        ],
        product_brand_overrides=[{"company_id": CO, "item_id": "1", "brand": "Cañita"}],
    )

    class Adapter:
        async def get_inventory_merged(self):
            return [{"qb_id": "1", "sku": "CAN-750", "product_name": "Cañita 750", "unit_price": 99, "purchase_cost": 1},
                    {"qb_id": "2", "sku": "RUM-1", "product_name": "Ron", "unit_price": 80, "purchase_cost": 40}]

        async def get_orders_last_n_days(self, days):
            return [{"status": "paid", "line_items": [{"item_id": "1", "quantity": 3}]}]

    products, warnings = await wi.load_economics(Adapter(), db, CO, today=date(2026, 12, 1))
    can, rum = products
    assert can.cost_components == {"product": Decimal("50.000001"), "international_freight": Decimal("9")}
    assert can.price_per_case == Decimal("120") and can.brand == "Cañita" and can.cases_sold == Decimal("3")
    assert rum.price_per_case == Decimal("80") and rum.price_source == "QuickBooks item list price"
    assert rum.notes and rum.cost_components == {"product": Decimal("40")}
    assert warnings == []


async def test_non_usd_landed_cost_is_not_mixed_with_usd_prices():
    db = FakeDB(
        pricing_cost_snapshots=[
            {"id": "u1", "company_id": CO, "sku": "CAN-750", "cost_as_of": "2026-01-01",
             "evidence_status": "reconciled", "currency": "USD"},
            {"id": "e1", "company_id": CO, "sku": "CAN-750", "cost_as_of": "2026-06-01",
             "evidence_status": "reconciled", "currency": "EUR"},
        ],
        pricing_cost_lines=[
            {"company_id": CO, "cost_snapshot_id": "u1", "component": "product", "cost_per_case": "70"},
            {"company_id": CO, "cost_snapshot_id": "e1", "component": "product", "cost_per_case": "40"},
        ],
        pricing_price_book=[], product_brand_overrides=[],
    )

    class Adapter:
        async def get_inventory_merged(self):
            return [{"qb_id": "1", "sku": "CAN-750", "product_name": "Cañita", "unit_price": 100, "purchase_cost": 55}]

        async def get_orders_last_n_days(self, days):
            return []

    products, warnings = await wi.load_economics(Adapter(), db, CO, today=date(2026, 12, 1))
    # Neither the EUR amount nor the stale older USD snapshot is used.
    assert products[0].cost_components == {"product": Decimal("55")}
    assert products[0].cost_source.startswith("QuickBooks")
    assert any("currency other than USD" in w and "CAN-750" in w for w in warnings)
