"""One press makes one QuickBooks estimate: never two, never without a person, never when switched off."""
from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

import app.config as config
from app.connectors.qb_online import QBOnlineAdapter
from app.order_entry import enter as entering
from app.safety import kill_switch

from .test_api import A, auth, env  # noqa: F401
from .test_order_entry import URL, desk  # noqa: F401

TEXT = "bergen crown 2 malta real can 1 CN-GIN"


class Books:
    """A stand-in QuickBooks that remembers estimates and answers repeats like the real one."""

    def __init__(self):
        self.made, self.asked, self.fail, self.change = [], [], None, None

    async def create(self, values, *, request_id):
        self.asked.append(request_id)
        if self.fail == "before":
            raise httpx.ConnectTimeout("slow")
        if self.fail == "refuse":
            raise httpx.HTTPStatusError("no", request=httpx.Request("POST", "https://x"), response=httpx.Response(
                400, json={"Fault": {"Error": [{"Message": "Invalid", "Detail": "Customer is inactive"}]}}))
        saved = {"id": str(900 + len(self.made)), "number": str(1000 + len(self.made)), "customer_id": values["customer_id"],
                 "lines": [(x["item_id"], Decimal(x["qty"]), Decimal(x["amount"])) for x in values["lines"]],
                 "total": sum(Decimal(x["amount"]) for x in values["lines"]) + (self.change or 0), "note": values["private_note"]}
        self.made.append(saved)
        if self.fail == "after":
            raise httpx.ReadTimeout("lost")
        return saved

    async def find(self, marker, since):
        return next((e for e in self.made if marker in e["note"]), None)


@pytest.fixture
def ready(desk, monkeypatch):  # noqa: F811
    client, db, adapter = desk
    books = Books()
    adapter.create_estimate, adapter.find_estimate, adapter.can_create_estimates = books.create, books.find, lambda: True
    settings = config.get_settings()
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(**{**settings.model_dump(), "quickbooks_order_entry_enabled": True}))
    monkeypatch.setattr(kill_switch.KillSwitch, "is_paused", lambda self, company_id: False)
    db.tables["order_entry_settings"] = [{"company_id": A, "send_desk_orders": True, "send_rep_orders": False}]
    client.post(f"{URL}/request", json={"text": TEXT, "source_ref": "call-000001", "source": "phone", "send": True}, headers=auth("back_office"))
    return client, db, books, db.tables["order_queue"][0]["id"]


def press(client, oid, role="back_office", total="150.00"):
    return client.post(f"{URL}/{oid}/enter", json={"total": total}, headers=auth(role))


def test_one_press_makes_one_estimate(ready):
    client, db, books, oid = ready
    done = press(client, oid)
    assert done.status_code == 200, done.text
    order = db.tables["order_queue"][0]
    assert (order["entry_state"], order["qb_estimate_number"], order["entered_by"], order["entry_note"]) == ("entered", "1000", "user-back_office", "")
    assert books.made[0]["total"] == Decimal("150.00") and f"Lion BI order {oid}" in books.made[0]["note"]
    assert press(client, oid).json()["already"] is True and len(books.made) == 1
    page = client.get(URL, headers=auth("owner")).json()
    assert page["orders"] == [] and page["entered"][0]["qb_estimate_number"] == "1000"


def test_reps_and_warehouse_can_never_press(ready):
    client, _, books, oid = ready
    for role in ("sales_rep", "warehouse", "viewer"):
        assert press(client, oid, role).status_code == 403
    assert books.made == []


def test_each_switch_stops_it(ready, monkeypatch):
    client, db, books, oid = ready
    monkeypatch.setattr(kill_switch.KillSwitch, "is_paused", lambda self, company_id: True)
    assert "paused" in press(client, oid).json()["detail"]
    monkeypatch.setattr(kill_switch.KillSwitch, "is_paused", lambda self, company_id: False)
    db.tables["order_entry_settings"][0]["send_desk_orders"] = False
    assert "switched off" in press(client, oid).json()["detail"]
    # The rep switch is separate from the order entry switch.
    db.tables["order_entry_settings"][0].update(send_desk_orders=True)
    db.tables["order_queue"][0]["assigned_rep_id"] = "user-sales_rep"
    assert "sales rep" in press(client, oid).json()["detail"]
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(quickbooks_order_entry_enabled=False))
    assert "on the server" in press(client, oid).json()["detail"]
    assert books.made == []


def test_open_questions_and_changed_prices_stop_it(ready):
    client, db, books, oid = ready
    assert press(client, oid, total="149.00").status_code == 409
    db.tables["order_queue"][0]["asked"]["lines"][0]["unit_price"] = "17"
    assert press(client, oid).status_code == 409 and books.made == []


def test_an_answer_lost_on_the_way_never_makes_a_second_estimate(ready):
    client, db, books, oid = ready
    books.fail = "after"
    lost = press(client, oid)
    assert lost.status_code == 502 and "cannot be entered twice" in lost.json()["detail"]
    assert db.tables["order_queue"][0]["entry_state"] == "failed"
    books.fail = None
    assert press(client, oid).status_code == 200
    assert len(books.made) == 1 and db.tables["order_queue"][0]["qb_estimate_id"] == "900"


def test_a_lost_estimate_that_no_longer_matches_is_pointed_out(ready):
    client, db, books, oid = ready
    books.fail = "after"
    press(client, oid)
    books.fail = None
    client.post(f"{URL}/{oid}/review", json={"lines": {"0": {"qty": "3"}}}, headers=auth("back_office"))
    done = press(client, oid, total="168.00").json()
    assert len(books.made) == 1 and "something different" in done["entry_note"]


def test_a_refusal_is_explained_and_can_be_tried_again(ready):
    client, db, books, oid = ready
    books.fail = "refuse"
    assert "Customer is inactive" in press(client, oid).json()["detail"]
    books.fail = None
    assert press(client, oid).status_code == 200 and len(books.made) == 1


def test_only_one_press_can_claim_an_order(ready):
    client, db, books, oid = ready
    order = dict(db.tables["order_queue"][0])
    assert entering._claim(db, A, order, "u1") is True
    assert entering._claim(db, A, order, "u2") is False                               # both saw the same screen
    assert press(client, oid).status_code == 502 and books.made == []                  # still being sent
    db.tables["order_queue"][0]["entry_started_at"] = "2026-01-01T00:00:00+00:00"      # that server died
    assert press(client, oid).status_code == 200 and len(books.made) == 1


def test_cancelling_while_quickbooks_answers_is_kept_and_said(ready):
    client, db, books, oid = ready
    create = books.create

    async def slow(values, *, request_id):
        db.tables["order_queue"][0]["status"] = "cancelled"
        return await create(values, request_id=request_id)
    from app.main import app
    from app.api.deps import get_adapter
    app.dependency_overrides[get_adapter]().create_estimate = slow
    done = press(client, oid).json()
    assert db.tables["order_queue"][0]["status"] == "cancelled" and "Delete estimate 1000" in done["entry_note"]


def test_quickbooks_saving_something_else_is_shown(ready):
    client, _, books, oid = ready
    books.change = Decimal("5")
    assert "something different" in press(client, oid).json()["entry_note"]


def test_the_quickbooks_request_is_an_estimate_with_exact_lines(monkeypatch):
    qb = QBOnlineAdapter.__new__(QBOnlineAdapter)
    sent = {}

    async def post(entity, payload, *, request_id=None):
        sent.update(entity=entity, payload=payload, request_id=request_id)
        return {"Estimate": {**payload, "Id": "77", "DocNumber": "1001", "TotalAmt": 163.31, "TxnTaxDetail": {"TotalTax": 13.31}}}
    qb._post = post
    values = {"customer_id": "5", "date": "2026-12-30", "private_note": "Lion BI order x", "customer_note": "PO 77-A",
              "lines": [{"item_id": "9", "qty": "3", "price": "50.00", "amount": "150.00"}]}
    saved = asyncio.run(qb.create_estimate(values, request_id="r"))
    assert sent["entity"] == "estimate" and sent["request_id"] == "r" and sent["payload"]["CustomerMemo"] == {"value": "PO 77-A"}
    assert sent["payload"]["Line"][0]["SalesItemLineDetail"] == {"ItemRef": {"value": "9"}, "Qty": 3.0, "UnitPrice": 50.0}
    assert saved["total"] == Decimal("150.00") and entering.differences(values, saved) is False
    with pytest.raises(ValueError):
        asyncio.run(qb.create_estimate({**values, "customer_id": "5' OR"}, request_id="r"))


def test_it_is_off_by_default():
    assert config.Settings.model_fields["quickbooks_order_entry_enabled"].default is False
