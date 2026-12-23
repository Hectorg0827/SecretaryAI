"""Recalls name the customers recorded for a lot, and track the work people do."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.intelligence.wholesale_distribution.logistics.lot_traceability import (
    LotLedger, LotMovement, LotStoreUnavailable, SupabaseLotStore,
)
from test_compliance_department_api import A, B, OWNER_B, env  # noqa: F401 - shared fixture

BODY = {"sku": "GIN", "lot_code": "L7", "reason": "Broken seals"}


def _move(kind, **extra):
    return LotMovement(company_id=A, movement_type=kind, sku="GIN", lot_code="L7",
                       quantity_cases=Decimal("5"), occurred_on=date(2026, 12, 1),
                       source_system="user_confirmed", **extra)


@pytest.fixture
def ledger(monkeypatch):
    seen = []

    def load(_self, company_id):
        seen.append(company_id)
        return LotLedger(company_id, [
            _move("receipt", supplier_id="s", receipt_ref="R1"),
            _move("sale_allocation", customer_id="c1", customer_name="Test Bar", invoice_ref="INV-1",
                  invoice_line_ref="1")])

    monkeypatch.setattr(SupabaseLotStore, "load", load)
    return seen


def test_recall_lists_customers_from_the_companys_own_lot_records(env, ledger):  # noqa: F811
    client, _, _ = env
    affected = client.post("/d/recalls", json=BODY).json()["affected"]
    assert affected["traceability_connected"] is True
    assert [(s["customer_name"], s["invoice_ref"]) for s in affected["shipments"]] == [("Test Bar", "INV-1")]
    assert ledger == [A]


def test_unknown_lot_or_unavailable_records_never_mean_nobody_is_affected(env, ledger, monkeypatch):  # noqa: F811
    client, _, _ = env
    unknown = client.post("/d/recalls", json={**BODY, "lot_code": "OTHER"}).json()
    assert unknown["affected"]["traceability_connected"] is False

    def down(*_a):
        raise LotStoreUnavailable("down")

    monkeypatch.setattr(SupabaseLotStore, "load", down)
    saved = client.post("/d/recalls", json=BODY)
    assert saved.status_code == 201 and saved.json()["affected"]["traceability_connected"] is False


def test_steps_history_and_closing_summary(env, ledger):  # noqa: F811
    client, _, state = env
    url = f"/d/recalls/{client.post('/d/recalls', json=BODY).json()['id']}"
    ticked = client.post(f"{url}/steps", json={"step": 0, "done": True}).json()
    assert [s["done"] for s in ticked["steps"]][:2] == [True, False]
    assert client.post(f"{url}/steps", json={"step": 40, "done": True}).status_code == 422
    assert client.post(f"{url}/status", json={"status": "closed"}).status_code == 422
    assert client.post(f"{url}/status", json={"status": "closed", "note": "All cases returned."}).status_code == 200
    assert client.post(f"{url}/steps", json={"step": 1, "done": True}).status_code == 409
    assert [e["event_type"] for e in client.get(f"{url}/history").json()["events"]] == [
        "opened", "step_done", "status_changed"]

    state["user"] = {"sub": OWNER_B, "company_id": B, "role": "owner"}
    assert client.get(f"{url}/history").status_code == 404
    assert client.post(f"{url}/steps", json={"step": 1, "done": True}).status_code == 404
    state["user"] = {"sub": OWNER_B, "company_id": A, "role": "back_office"}
    assert client.post(f"{url}/steps", json={"step": 1, "done": True}).status_code == 403
