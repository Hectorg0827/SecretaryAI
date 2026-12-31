"""Landed cost per case/bottle and state price ladder with company-supplied rates."""
from decimal import Decimal

from app.intelligence.pricing.price_builder import (
    StateInputs, build_price_ladder, landed_costs, public_landed, state_inputs_from_row,
)

SNAPS = [
    {"id": "old", "sku": "RUM", "shipment_ref": "S1", "cost_as_of": "2026-01-01", "created_at": "1",
     "currency": "USD", "evidence_status": "reconciled"},
    {"id": "new", "sku": "RUM", "shipment_ref": "S2", "cost_as_of": "2026-06-01", "created_at": "2",
     "currency": "USD", "evidence_status": "reconciled"},
]
FULL = {"product": "60", "international_freight": "4", "insurance": "0.5", "duty": "1.5",
        "customs_brokerage": "0.75", "port_fees": "0.25", "domestic_freight": "1", "excise": "2",
        "other_taxes": "0"}


def lines(snap_id, parts):
    return [{"cost_snapshot_id": snap_id, "component": k, "cost_per_case": v} for k, v in parts.items()]


def test_latest_snapshot_landed_cost_per_case_and_bottle_is_final_when_complete():
    data = landed_costs(SNAPS, lines("old", {"product": "1"}) + lines("new", FULL)
                        + lines("new", {"warehouse_storage": "1.5"}), {"RUM": 12})
    rum = public_landed(data["RUM"])
    assert rum["cost_snapshot_id"] == "new"
    assert rum["landed_per_case"] == "70.0000"
    assert rum["fully_loaded_per_case"] == "71.5000"
    assert rum["landed_per_bottle"] == "5.8333"
    assert rum["fob_per_case"] == "60.0000"
    assert rum["status"] == "final" and rum["missing_components"] == []
    assert "_landed" not in rum


def test_missing_component_or_pack_size_is_estimated_not_invented():
    data = landed_costs(SNAPS[1:], lines("new", {"product": "60", "duty": "1"}), {})
    rum = data["RUM"]
    assert rum["status"] == "estimated"
    assert "international_freight" in rum["missing_components"]
    assert rum["landed_per_bottle"] is None


def test_full_ladder_uses_only_company_inputs():
    data = landed_costs(SNAPS[1:], lines("new", FULL), {"RUM": 12})["RUM"]
    inputs = StateInputs("FL", importer_margin_pct=Decimal("30"), state_excise_per_case=Decimal("6"),
                         wholesaler_markup_pct=Decimal("25"), retailer_markup_pct=Decimal("33"),
                         sales_tax_pct=Decimal("6"), source_note="Entered by owner from distributor sheet")
    ladder = build_price_ladder(data, inputs, "FL")
    by = {s["step"]: s for s in ladder["steps"]}
    assert by["landed"]["per_case"] == "70.00"
    assert by["importer_price"]["per_case"] == "100.00"          # 70 / 0.70
    assert by["wholesale_price"]["per_case"] == "132.50"         # (100 + 6) x 1.25
    assert by["retail_shelf_price"]["per_case"] == "176.23"      # 132.5 x 1.33 = 176.225
    assert by["retail_shelf_price"]["per_bottle"] == "14.69"
    assert by["retail_shelf_price_with_tax"]["per_case"] == "186.80"
    assert ladder["complete"] is True and ladder["legal_rates_supplied_by_lion_bi"] is False


def test_missing_state_rates_show_rate_needed_and_stop_the_chain():
    data = landed_costs(SNAPS[1:], lines("new", FULL), {"RUM": 12})["RUM"]
    ladder = build_price_ladder(data, StateInputs("TX", importer_margin_pct=Decimal("30")), "TX")
    by = {s["step"]: s for s in ladder["steps"]}
    assert by["importer_price"]["status"] == "calculated"
    assert by["wholesale_price"]["status"] == "rate_needed"
    assert by["wholesale_price"]["missing_inputs"] == ["state_excise_per_case", "wholesaler_markup_pct"]
    assert by["retail_shelf_price"]["per_case"] is None
    assert ladder["complete"] is False
    unknown = build_price_ladder(data, None, "GA")
    assert unknown["rates_supplied_by"] is None
    assert unknown["inputs_missing"][0] == "importer_margin_pct"


def test_state_row_parser():
    assert state_inputs_from_row({"state_code": "fla"}) is None
    row = state_inputs_from_row({"state_code": "fl", "wholesaler_markup_pct": "25", "sales_tax_pct": None})
    assert row.state_code == "FL" and row.wholesaler_markup_pct == Decimal("25") and row.sales_tax_pct is None
