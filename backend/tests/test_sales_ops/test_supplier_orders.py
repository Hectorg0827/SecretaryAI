"""Orders to suppliers: the right supplier and products, one purchase order, one email, one person's yes."""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import app.config as config
from app.api.deps import get_adapter, get_db
from app.connectors.qb_online import QBOnlineAdapter
from app.intelligence.sales_ops.order_match import Catalog
from app.main import app
from app.safety import kill_switch
from app.supplier_orders import build
from app.utils.company_date import company_today
from .fakes import FakeAdapter, FakeDB
from .test_api import auth as _auth

A, B, URL = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "/api/supplier-orders"
ITEMS = [{"id": str(i), "name": n, "sku": s, "price": "100", "cost": Decimal(c) if c else None} for i, (n, s, c) in enumerate([
    ("Santo Faro Rum Gold 6x1.75L", "SF-G175", "62.50"), ("Santo Faro Rum Gold 12x750ml", "SF-G750", "80"), ("Santo Faro Rum Blanco 12x750ml", "SF-B750", "70"),
    ("La Fuerza Vermouth Rojo 12x750ml", "LF-750", "55"), ("Santo Faro Rum Anejo 6x750ml", "SF-A750", None)])]
SOURCES = {"0": ["Destileria Santo Faro SRL"], "1": ["Destileria Santo Faro SRL"], "2": ["Destileria Santo Faro SRL"], "3": ["Vinicola Norte"], "4": ["Destileria Santo Faro SRL"]}
SUPPLIERS = [{"id": "31", "name": "Destileria Santo Faro SRL", "email": "", "currency": "USD"}, {"id": "32", "name": "Vinicola Norte", "email": "ventas@norte.example", "currency": "EUR"}]


def check(text, **choices):
    return build.build(build.read(text), catalog=Catalog(ITEMS), suppliers=SUPPLIERS, sources=SOURCES, emails={}, choices=choices, ship_to="Dock 4, Queens, NY")


@pytest.mark.parametrize("text", ["order from santo faro 120 gold 1.75, 60 blanco 750", "Pedido para Destileria Santo Faro: 120 cs Santo Faro Gold 1.75 and 60 cs santo faro blanco",
                                  "120 santo faro gold 1.75, 60 santo faro blanco 750"])
def test_short_orders_find_supplier_products_and_cost(text):
    found = check(text)
    assert found["ready"], found["problems"]
    assert (found["supplier"]["id"], found["total"]) == ("31", "11700.00")
    assert [(x["item_id"], x["qty"], x["cost"]) for x in found["lines"]] == [("0", "120", "62.50"), ("2", "60", "70")]


def test_large_numbers_are_whole():
    assert check("order from santo faro 1,200 cs gold 1.75")["lines"][0]["qty"] == "1200"


def test_unclear_things_wait_for_a_person():
    assert not check("10 santo faro gold 1.75, 5 la fuerza 750")["ready"]                 # two suppliers
    other = check("order from santo faro 5 la fuerza 750")
    assert "We buy this from Vinicola Norte" in str(other["problems"]) and other["lines"][0]["can_confirm"]
    assert check("order from santo faro 5 la fuerza 750", lines={"0": {"ok": True}})["ready"]
    assert "No cost in QuickBooks" in str(check("order from santo faro 5 anejo")["problems"])
    assert check("order from santo faro 5 anejo", lines={"0": {"cost": "90"}})["total"] == "450.00"
    twice = check("order from santo faro 5 gold 1.75, 7 gold 1.75")
    assert "already on the order" in str(twice["problems"])
    assert not check("order from acme 5 santo faro gold 1.75")["ready"]                   # a name nobody knows
    assert not check("hello")["ready"] and not check("10 btls santo faro gold 1.75")["ready"]


def test_a_supplier_paid_in_other_money_never_gets_a_dollar_cost():
    assert not check("order from vinicola norte 5 la fuerza 750 at $55")["ready"]
    assert not check("order from vinicola norte 5 la fuerza 750", lines={"0": {"cost": "55", "cost_in": "USD"}})["ready"]
    assert check("order from vinicola norte 5 la fuerza 750", lines={"0": {"cost": "55", "cost_in": "EUR"}})["total"] == "275.00"
    found = check("order from vinicola norte 5 la fuerza 750")
    assert found["supplier"]["currency"] == "EUR" and "Enter the cost in EUR" in str(found["problems"]) and found["lines"][0]["cost"] is None


class QuickBooks:
    def __init__(self): self.orders, self.emails, self.fail = [], [], None

    def _step(self, name):
        if self.fail == name:
            raise httpx.ReadTimeout("lost")

    async def create_supplier_order(self, values, *, request_id):
        if self.fail == "refuse":
            request = httpx.Request("POST", "https://qb.example")
            raise httpx.HTTPStatusError("no", request=request, response=httpx.Response(400, request=request, json={"Fault": {"Error": [{"Detail": "Invalid account"}]}}))
        self.orders.append({"id": str(800 + len(self.orders)), "number": values["number"], "vendor_id": values["vendor_id"], "emailed": False, "values": values,
                            "lines": [(x["item_id"], Decimal(x["qty"]), Decimal(x["amount"])) for x in values["lines"]], "total": Decimal(values["total"])})
        self._step("create")
        return self.orders[-1]

    async def find_supplier_order(self, number, since): return next((o for o in self.orders if o["number"] == number), None)
    async def read_supplier_order(self, oid): return next(o for o in self.orders if o["id"] == oid)

    async def email_document(self, entity, oid, to):
        self._step("email")
        self.emails.append((entity, oid, to))
        next(o for o in self.orders if o["id"] == oid)["emailed"] = True


@pytest.fixture
def desk(monkeypatch):
    db, qb, adapter, drafts = FakeDB({"companies": [{"id": A, "name": "Isla Verde"}], "users": [
        {"company_id": A, "id": "user-owner", "email": "o@isla.example", "role": "owner", "is_active": True}]}), QuickBooks(), FakeAdapter(), []
    db.tables["supplier_order_settings"] = [{"company_id": A, "send_on": True, "proforma_days": 5}]
    adapter.products = ITEMS

    async def answer(value): return value
    adapter.get_suppliers, adapter.get_item_suppliers, adapter.supplier_invoices = lambda: answer(SUPPLIERS), lambda: answer(SOURCES), lambda: qb
    settings = config.get_settings()
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(**{**settings.model_dump(), "quickbooks_supplier_orders_enabled": True}))
    monkeypatch.setattr(kill_switch.KillSwitch, "is_paused", lambda self, company_id: False)
    app.dependency_overrides[get_db], app.dependency_overrides[get_adapter] = lambda: db, lambda: adapter

    async def process(self, action, payload, company_id, user_id):
        drafts.append((action, payload))
        return {"draft_id": "d1"}
    monkeypatch.setattr("app.actions.engine.ActionEngine.process", process)
    yield SimpleNamespace(web=TestClient(app), db=db, qb=qb, drafts=drafts, patch=monkeypatch, auth=_auth("owner", company=A))
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_adapter, None)


def write(desk, text="order from santo faro 120 gold 1.75, 60 blanco 750", ref="typed-0001"):
    got = desk.web.post(URL, json={"text": text, "source_ref": ref}, headers=desk.auth)
    assert got.status_code == 200, got.text
    assert build.NO_ADDRESS in got.json()["result"]["problems"] or got.json()["result"]["ship_to"]
    return desk.web.post(f"{URL}/{got.json()['id']}/review", json={"ship_to": "Dock 4, Queens, NY"}, headers=desk.auth).json()


def listed(desk): return desk.web.get(URL, headers=desk.auth).json()["orders"][0]


def approve(desk, order, **over):
    return desk.web.post(f"{URL}/{order['id']}/approve", headers=desk.auth, json={"version": order["version"], "send_to": "ventas@faro.example", **over})


def test_one_yes_makes_one_purchase_order_and_one_email(desk):
    order = write(desk)
    assert not desk.qb.orders and not desk.qb.emails                                      # nothing before the yes
    done = approve(desk, order).json()
    assert done["sent"] and desk.qb.emails == [("purchaseorder", "800", "ventas@faro.example")]
    memo = desk.qb.orders[0]["values"]["memo"]
    assert "proforma" in memo and done["number"] in memo
    row = desk.db.tables["supplier_orders"][0]
    today = company_today(desk.db, A)
    assert (row["status"], row["sent_on"], row["expected_by"]) == ("sent", today.isoformat(), (today + timedelta(days=5)).isoformat())
    assert approve(desk, order).status_code == 409 and len(desk.qb.orders) == 1
    assert "Deliver to: Dock 4, Queens, NY" in memo and "(our code SF-G175)" in desk.qb.orders[0]["values"]["lines"][0]["name"]
    second = desk.web.post(URL, json={"text": "order from santo faro 2 gold 1.75", "source_ref": "typed-0002"}, headers=desk.auth).json()["result"]
    assert (second["supplier"]["email"], second["ship_to"], second["ready"]) == ("ventas@faro.example", "Dock 4, Queens, NY", True)      # remembered


@pytest.mark.parametrize("step", ["create", "email"])
def test_a_lost_answer_never_makes_a_second_purchase_order(desk, step):
    order, desk.qb.fail = write(desk), step
    assert approve(desk, order).status_code == 409
    assert desk.db.tables["supplier_orders"][0]["status"] == "failed"
    assert desk.web.post(f"{URL}/{order['id']}/review", json={"note": "x"}, headers=desk.auth).status_code == 409      # what was approved stays fixed
    desk.qb.fail = None
    assert approve(desk, listed(desk)).json()["sent"] and len(desk.qb.orders) == 1 and len(desk.qb.emails) == 1


def test_a_corrected_address_gets_the_email_even_after_the_first_one_went_out(desk):
    order, real = write(desk), desk.qb.email_document

    async def lost(entity, oid, to):
        await real(entity, oid, to)
        raise httpx.ReadTimeout("lost")
    desk.qb.email_document = lost
    assert approve(desk, order, send_to="wrong@faro.example").status_code == 409
    desk.qb.email_document = real
    assert approve(desk, listed(desk)).json()["to"] == "ventas@faro.example"
    assert [e[2] for e in desk.qb.emails] == ["wrong@faro.example", "ventas@faro.example"] and len(desk.qb.orders) == 1


def test_a_refused_order_can_be_corrected(desk):
    order, desk.qb.fail = write(desk), "refuse"
    assert "Invalid account" in approve(desk, order).json()["detail"]
    row = desk.db.tables["supplier_orders"][0]
    assert row["status"] == "review" and row["approved"] is None and "Invalid account" in row["qb_note"]
    desk.qb.fail = None
    assert approve(desk, order).json()["sent"]


def test_a_different_purchase_order_is_not_emailed(desk):
    order, desk.qb.fail = write(desk), "create"
    approve(desk, order)
    desk.qb.fail, desk.qb.orders[0]["total"] = None, Decimal("1")
    assert "not what you approved" in approve(desk, listed(desk)).json()["detail"] and not desk.qb.emails


def test_the_yes_is_for_what_was_on_the_screen(desk):
    order = write(desk, "order from santo faro 10 blanco 750, 7 gold 1.75")
    # Somebody else swaps the quantities: other products, and even the total could be the same.
    desk.web.post(f"{URL}/{order['id']}/review", json={"lines": {"0": {"qty": "7"}, "1": {"qty": "10"}}}, headers=desk.auth)
    assert approve(desk, order).status_code == 409
    assert approve(desk, order, send_to="a@b.example,c@d.example").status_code == 422
    assert not desk.qb.orders


def test_every_switch_stops_it(desk):
    order = write(desk)
    desk.db.tables["supplier_order_settings"][0]["send_on"] = False
    assert approve(desk, order).status_code == 409
    desk.db.tables["supplier_order_settings"][0]["send_on"] = True
    desk.patch.setattr(kill_switch.KillSwitch, "is_paused", lambda self, company_id: True)
    assert approve(desk, order).status_code == 409 and not desk.qb.orders


def test_only_leaders_of_the_same_company(desk):
    order = write(desk)
    for role in ("back_office", "sales_rep", "viewer"):
        assert desk.web.get(URL, headers=_auth(role, company=A)).status_code == 403
    desk.db.tables["users"].append({"company_id": B, "id": "user-owner", "role": "owner", "is_active": True})
    assert desk.web.post(f"{URL}/{order['id']}/cancel", headers=_auth("owner", company=B)).status_code == 404


def test_answers_are_saved_and_a_new_product_drops_the_old_yes(desk):
    order = write(desk, "order from santo faro 5 la fuerza 750")
    path = f"{URL}/{order['id']}/review"
    assert desk.web.post(path, json={"lines": {"0": {"ok": True, "cost": "50"}}}, headers=desk.auth).json()["result"]["total"] == "250.00"
    changed = desk.web.post(path, json={"lines": {"0": {"item_id": "0"}}, "add": "3 santo faro blanco 750"}, headers=desk.auth).json()["result"]
    assert changed["total"] == "522.50" and changed["ready"]
    assert desk.web.post(path, json={"lines": {"0": {"qty": "-1"}}}, headers=desk.auth).status_code == 422
    assert desk.web.post(path, json={"lines": {"9": {"ok": True}}}, headers=desk.auth).status_code == 422


def test_follow_ups_wait_for_approval_and_stop_when_the_proforma_comes(desk):
    from tasks import supplier_orders as job
    order = write(desk)
    approve(desk, order)
    row, told = desk.db.tables["supplier_orders"][0], []
    desk.patch.setattr(job, "_tell", lambda *a, **k: told.append(k["kind"]) or True)
    late = date.fromisoformat(row["expected_by"]) + timedelta(days=1)
    check_all = lambda on: job.check_company(desk.db, {"id": A, "name": "Isla Verde"}, on)  # noqa: E731
    assert check_all(late - timedelta(days=1)) == 0
    assert check_all(late) == 1
    row["reminded_at"] = f"{late}T12:00:00+00:00"
    assert check_all(late + timedelta(days=3)) == 0
    action, payload = desk.drafts[0]
    assert action == "email_reply" and payload["to"] == "ventas@faro.example" and row["qb_po_number"] in payload["body"]
    row["reminders"], row["reminded_at"] = 3, "2020-01-01T00:00:00+00:00"
    drafts = len(desk.drafts)
    check_all(late)
    assert len(desk.drafts) == drafts and told[-1] == "supplier_order_late"
    assert desk.web.post(f"{URL}/{order['id']}/received", headers=desk.auth).json()["status"] == "received"
    row["reminders"] = 0
    assert check_all(late) == 0


def test_quickbooks_gets_the_payables_account_the_message_and_the_address():
    qb, sent = QBOnlineAdapter.__new__(QBOnlineAdapter), []

    async def accounts(*_a, **_k): return [{"Id": "33", "AccountType": "Accounts Payable"}, {"Id": "34", "AccountType": "Accounts Payable", "CurrencyRef": {"value": "EUR"}}]

    async def post(entity, payload, *, request_id=None):
        sent.append((entity, payload, request_id))
        return {"PurchaseOrder": {**payload, "Id": "9", "TotalAmt": 7500.0}}
    qb._query_all, qb._post = accounts, post
    order = {"id": "abcdef12-0000", "result": check("order from santo faro 120 gold 1.75", note="Pallets please", wanted_by="2027-02-01")}
    values = build.order_values(order, date(2026, 12, 30))
    saved = asyncio.run(qb.create_supplier_order({**values, "email": "v@faro.example"}, request_id="r"))
    entity, payload, request_id = sent[0]
    assert (entity, request_id, payload["APAccountRef"], payload["DocNumber"]) == ("purchaseorder", "r", {"value": "33"}, "PO-ABCDEF12")
    assert "Pallets please" in payload["Memo"] and "2027-02-01" in payload["Memo"] and "CurrencyRef" not in payload
    assert saved["lines"] == [("0", Decimal("120"), Decimal("7500.00"))] and not saved["emailed"]
