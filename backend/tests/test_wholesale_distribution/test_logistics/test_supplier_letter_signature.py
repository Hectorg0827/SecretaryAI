"""Letters to a supplier are signed by the company that is buying."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.logistics import _get_logistics_module
from app.intelligence.wholesale_distribution.logistics.logistics_module import LogisticsModule

THANKS = {"en": "Thank you", "es": "racias"}


def letters(module, language):
    po = SimpleNamespace(
        po_number="PO-1", supplier_name="Bodega", supplier_email="b@x.example", language=language, line_items=[],
        total_value=100.0, total_cases=10, payment_terms="Net 30", requested_ship_date="2027-01-15",
        special_instructions="")
    sent = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
    overdue = module.check_overdue_vendors([
        {"po": po, "sent_at": sent, "supply_chain_type": "overseas", "follow_up_count": n} for n in (0, 1)])
    return [module._po_gen.render_po_email_body(po), *(item["body"] for item in overdue)]


@pytest.mark.parametrize("language", ["en", "es"])
def test_every_letter_ends_with_the_buyers_name(language):
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {"id": "c1", "name": " FT Liquors "}]
    written = letters(_get_logistics_module({"company_id": "c1"}, db), language)
    assert len(written) == 3
    for body in written:
        assert body.endswith("\nFT Liquors")
        assert "SecretaryAI" not in body and "Lion BI" not in body


@pytest.mark.parametrize("language", ["en", "es"])
def test_without_a_name_the_letter_just_ends(language):
    for body in letters(LogisticsModule("c1"), language):
        last = body.splitlines()[-1]
        assert THANKS[language] in last and last.endswith(".")
        assert "SecretaryAI" not in body
