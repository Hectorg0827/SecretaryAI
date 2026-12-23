"""A purchase order item with no known cost must never be counted as $0."""
from decimal import Decimal

import pytest

from app.actions.po_generator import generate_reorder_po


def _item(**extra):
    return {"product_name": "Fixture", "recommended_order_qty": 3, **extra}


@pytest.mark.parametrize("missing", [{}, {"purchase_cost": None}, {"purchase_cost": ""}])
def test_unknown_cost_makes_the_total_unknown(missing):
    po = generate_reorder_po("co-1", "Supplier", None, [_item(purchase_cost="2.10"), _item(**missing)])
    assert po.subtotal is None
    saved = po.to_dict()
    assert saved["subtotal"] is None
    assert saved["line_items"][0]["total_cost"] == 6.3
    assert saved["line_items"][1]["unit_cost"] is None
    assert saved["line_items"][1]["total_cost"] is None


@pytest.mark.parametrize("cost,total", [("2.10", "6.30"), (0, "0")])
def test_known_costs_including_a_real_zero_are_added_exactly(cost, total):
    assert generate_reorder_po("co-1", "S", None, [_item(purchase_cost=cost)]).subtotal == Decimal(total)
