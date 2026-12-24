"""Supplier arrangements and bill backs: money, permissions, tenant limits and reminders."""
from __future__ import annotations

import itertools
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import bill_backs as api
from app.api.deps import get_adapter, get_db
from app.auth.rbac import get_current_user
from app.bill_backs import core, service
from app.connectors.base import Customer, Invoice

A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
ROLES = ("owner", "manager", "pricing_billbacks", "finance_controller", "ap_specialist", "sales_rep")
USERS = {r: f"00000000-0000-4000-9000-{i:012d}" for i, r in enumerate(ROLES)}
TODAY = service.today()
START, END = TODAY - timedelta(days=40), TODAY - timedelta(days=11)


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.tests, self.fields, self.mode, self.span = db, table, [], set(), "select", (0, None)

    def select(self, *_): return self
    def order(self, *_, **__): return self
    def limit(self, n): self.span = (0, n); return self
    def range(self, a, b): self.span = (a, b + 1); return self
    def eq(self, f, v): self.fields.add(f); self.tests.append(lambda r: str(r.get(f)) == str(v)); return self
    def is_(self, f, _): self.tests.append(lambda r: r.get(f) is None); return self
    def insert(self, row): self.mode, self.payload = "insert", [row]; return self
    def upsert(self, rows, on_conflict=""): self.mode, self.payload, self.keys = "upsert", rows, on_conflict.split(","); return self
    def update(self, values): self.mode, self.payload = "update", values; return self

    def execute(self):
        if self.table in self.db.down:
            raise RuntimeError("synthetic outage: do not leak")
        rows = self.db.tables.setdefault(self.table, [])
        if self.mode in ("insert", "upsert"):
            out = []
            for new in deepcopy(self.payload):
                assert new["company_id"]
                old = next((r for r in rows if all(r[k] == new[k] for k in self.keys)), None) if self.mode == "upsert" else None
                if self.table == "bill_back_claims":
                    if new["promotion_id"] and any(r["promotion_id"] == new["promotion_id"] and r["status"] != "cancelled" for r in rows):
                        raise RuntimeError('violates "bill_back_claims_one_per_promotion"')
                    new = {"status": "draft", "received_amount": "0", "approved_amount": None, "sent_on": None, "expected_by": None, "status_note": "",
                           "created_at": f"{len(rows):04d}", **new}
                if old is None:
                    old = {"id": f"10000000-0000-4000-8000-{next(self.db.ids):012d}"}
                    rows.append(old)
                old.update(new)
                out.append(deepcopy(old))
            return SimpleNamespace(data=out)
        assert self.fields & {"company_id"} or self.table == "companies", f"{self.table}: {self.mode} without a company filter"
        found = [r for r in rows if all(t(r) for t in self.tests)]
        if self.mode == "update":
            assert self.table != "bill_back_claims" or not {"claimed_amount", "received_amount", "evidence"} & set(self.payload)
            for r in found:
                r.update(self.payload)
        return SimpleNamespace(data=deepcopy(found[self.span[0]:self.span[1]]))


class DB:
    def __init__(self):
        self.ids, self.down = itertools.count(1), set()
        self.tables = {
            "users": [{"id": u, "company_id": A, "role": r, "is_active": True} for r, u in USERS.items()],
            "companies": [{"id": A, "name": "Mi Importadora"}],
            "brand_promotions": [promo("p1"), {**promo("p-other"), "company_id": B}],
        }

    def table(self, name): return Query(self, name)

    def rpc(self, name, args):  # the real one is tested in scripts/test_supplier_bill_backs.sql
        assert name == "settle_bill_back_claim"

        def run():
            c = next(r for r in self.tables["bill_back_claims"] if r["id"] == args["p_claim_id"] and r["company_id"] == args["p_company_id"])
            total = Decimal(c["received_amount"]) + Decimal(args["p_amount"])
            if c["status"] == "draft":
                raise RuntimeError("BILL_BACK_NOT_OPEN")
            if total > Decimal(c["claimed_amount"]):
                raise RuntimeError("BILL_BACK_TOO_MUCH")
            if args["p_source_id"]:
                used = sum(Decimal(s["amount"]) for s in self.tables.get("bill_back_settlements", []) if s["source_id"] == args["p_source_id"])
                if used + Decimal(args["p_amount"]) > Decimal(args["p_source_total"]):
                    raise RuntimeError("BILL_BACK_SOURCE_USED")
            c.update(received_amount=str(total), status="paid" if total == Decimal(c["claimed_amount"]) else "short_paid" if args["p_final"] else "part_paid")
            self.tables.setdefault("bill_back_settlements", []).append({
                "id": str(next(self.ids)), "company_id": A, "claim_id": c["id"], "method": args["p_method"], "amount": args["p_amount"],
                "reference": args["p_reference"], "source_id": args["p_source_id"], "received_on": args["p_received_on"]})
            return SimpleNamespace(data={"status": c["status"], "received_amount": str(total)})
        return SimpleNamespace(execute=run)


def promo(pid, **over):
    pid = {"p1": "aaaaaaaa-0000-4000-8000-000000000001", "p-other": "aaaaaaaa-0000-4000-8000-000000000002"}.get(pid, pid)
    return {"id": pid, "company_id": A, "name": "Fall DA", "brand": "Valley", "item_ids": [], "kind": "depletion_allowance",
            "start_date": START.isoformat(), "end_date": END.isoformat(), "allowance_per_case": "2.5", "fixed_cost": "0", "supplier_funded": True,
            "supplier_ref": "Bodega Sol", "status": "active", **over}


def invoice(num, day, cases, amount, item="I1", customer="C1"):
    return Invoice(id=num, qb_id=num, customer_id=customer, customer_name="Bar Uno", date=day, due_date=None, total=Decimal(amount), balance=Decimal(0),
                   status="paid", line_items=[{"line_id": "1", "item_id": item, "name": "Valley Red", "description": "", "quantity": Decimal(cases),
                                               "unit_price": None, "amount": Decimal(amount)}], number=f"INV-{num}")


@pytest.fixture
def world(monkeypatch):
    db, who = DB(), {"role": "owner", "company": A}
    item = SimpleNamespace(id="I1", qb_id="I1", name="Valley Red", sku="VR", quantity_on_hand=Decimal(9), unit_price=Decimal(100), purchase_cost=Decimal(60), reorder_point=None)
    adapter = SimpleNamespace(
        get_inventory_merged=AsyncMock(return_value=[item]),
        get_orders_last_n_days=AsyncMock(return_value=[
            invoice("1", START, "30", "3000"), invoice("2", END, "13", "1300", customer="C2"), invoice("3", END, "-3", "-300"),
            invoice("4", END + timedelta(days=1), "50", "5000"), invoice("5", START - timedelta(days=1), "50", "5000")]),
        get_all_customers=AsyncMock(return_value=[Customer("C1", "C1", "Bar Uno", None, None, "NY", Decimal(0)), Customer("C2", "C2", "Tienda Dos", None, None, "NY", Decimal(0))]),
        get_item_brand_hints=AsyncMock(return_value={"I1": {"brand": "Valley"}}),
        get_supplier_names=AsyncMock(return_value=["Bodega Sol", "Destilería Luna"]),
        get_supplier_money_received=AsyncMock(return_value=[]))
    app = FastAPI()
    app.include_router(api.router, prefix="/api/bill-backs")
    app.dependency_overrides.update({get_db: lambda: db, get_adapter: lambda: adapter,
                                     get_current_user: lambda: {"sub": USERS.get(who["role"], "x"), "company_id": who["company"], "role": who["role"]}})
    return SimpleNamespace(db=db, web=TestClient(app), who=who, adapter=adapter)


BASE = "/api/bill-backs"


def arrange(world, **over):
    body = {"supplier_refs": ["bodega sol"], "settlement_method": "credit", "pays_basis": "promotion_share", "pays_rate": "100", "claim_deadline_days": 30, **over}
    got = world.web.put(BASE + "/suppliers", json=body)
    assert got.status_code == 200, got.text


def make(world):
    arrange(world)
    got = world.web.post(BASE + "/claims", json={"promotion_id": promo("p1")["id"]})
    assert got.status_code == 200, got.text
    return got.json()


def test_unknown_arrangement_is_asked_never_assumed(world):
    ready = world.web.get(BASE + "/ready").json()["ready"]
    assert [r["name"] for r in ready] == ["Fall DA"] and ready[0]["amount"] is None
    assert "Does it pay by credit or by check?" in ready[0]["questions"]
    refused = world.web.post(BASE + "/claims", json={"promotion_id": promo("p1")["id"]})
    assert refused.status_code == 409 and "credit or check" in refused.json()["detail"]
    world.adapter.get_orders_last_n_days.assert_not_awaited()


def test_claim_uses_exact_invoices_inside_the_period_and_nets_returns(world):
    claim = make(world)
    # 30 + 13 - 3 cases at $2.50; invoices outside the dates are left out.
    assert (claim["cases"], claim["claimed_amount"], claim["settlement_method"], claim["status"]) == ("40", "100.00", "credit", "draft")
    full = world.web.get(f"{BASE}/claims/{claim['id']}").json()
    assert [l["invoice"] for l in full["evidence"]] == ["INV-1", "INV-3", "INV-2"]
    assert {l["account"] for l in full["evidence"]} == {"Bar Uno", "Tienda Dos"}
    assert claim["claim_number"] in full["letter"] and "a credit to our account" in full["letter"] and "$100.00" in full["letter"]
    again = world.web.post(BASE + "/claims", json={"promotion_id": promo("p1")["id"]})
    assert again.status_code == 409 and "already has" in again.json()["detail"]


@pytest.mark.parametrize("basis,rate,expected", [("per_case", "1.333", "53.32"), ("percent_of_sales", "2.5", "100.00"), ("promotion_share", "50", "50.00")])
def test_each_way_a_supplier_pays(world, basis, rate, expected):
    arrange(world, pays_basis=basis, pays_rate=rate)
    assert world.web.get(BASE + "/ready").json()["ready"][0]["amount"] == expected


def test_later_changes_to_the_arrangement_do_not_rewrite_a_claim(world):
    claim = make(world)
    arrange(world, settlement_method="check", pays_rate="10")
    after = world.web.get(f"{BASE}/claims/{claim['id']}").json()
    assert (after["settlement_method"], after["claimed_amount"], after["terms"]) == ("credit", "100.00", "100% of the promotion ($2.50 per case)")


def test_send_match_and_settle(world):
    claim = make(world)
    path = f"{BASE}/claims/{claim['id']}"
    early = world.web.post(path + "/payment", json={"method": "credit", "amount": "10", "reference": "x", "received_on": TODAY.isoformat()})
    assert early.status_code == 409 and "sent" in early.json()["detail"]
    sent = world.web.post(path + "/sent", json={"sent_on": TODAY.isoformat()}).json()
    assert sent == {"status": "sent", "expected_by": (TODAY + timedelta(days=30)).isoformat()}
    world.adapter.get_supplier_money_received.return_value = [
        {"kind": "credit", "id": "VC9", "supplier": "BODEGA SOL", "amount": Decimal("100"), "date": TODAY.isoformat(), "reference": "CM-9", "memo": ""},
        {"kind": "check", "id": "D1", "supplier": "Another", "amount": Decimal("60"), "date": TODAY.isoformat(), "reference": "77", "memo": f"for {claim['claim_number']}"},
        {"kind": "credit", "id": "VC1", "supplier": "Another", "amount": Decimal("100"), "date": TODAY.isoformat(), "reference": "", "memo": ""}]
    found = world.web.get(path + "/payments").json()["matches"]
    assert {(m["id"], m["amount"], m["strong"]) for m in found} == {("VC9", "100.00", True), ("D1", "60.00", True)}
    pay = {"method": "check", "amount": "60.00", "reference": "77", "received_on": TODAY.isoformat(), "quickbooks_id": "D1"}
    more = world.web.post(path + "/payment", json={**pay, "amount": "61.00"})
    assert more.status_code == 409 and "that much left" in more.json()["detail"]
    assert world.web.post(path + "/payment", json={**pay, "quickbooks_id": "made-up"}).status_code == 409
    assert world.web.post(path + "/payment", json=pay).json()["status"] == "part_paid"
    assert "D1" not in [m["id"] for m in world.web.get(path + "/payments").json()["matches"]]
    assert world.web.post(path + "/payment", json={**pay, "amount": "40.01", "reference": "78", "quickbooks_id": None}).status_code == 409
    assert world.web.get(BASE).json()["owed"] == "40.00"
    assert world.web.post(path + "/close", json={"reason": "They took freight off"}).json()["status"] == "short_paid"
    assert world.web.post(path + "/cancel", json={"reason": "too late"}).status_code == 409


def test_reply_rules(world):
    claim = make(world)
    path = f"{BASE}/claims/{claim['id']}"
    world.web.post(path + "/sent", json={"sent_on": TODAY.isoformat()})
    assert world.web.post(path + "/reply", json={"answer": "approved", "approved_amount": "100.01"}).status_code == 422
    assert world.web.post(path + "/reply", json={"answer": "disputed"}).status_code == 422
    assert world.web.post(path + "/reply", json={"answer": "approved", "approved_amount": "80"}).status_code == 200


def test_bulk_edit_keeps_other_details_and_adds_quickbooks_suppliers(world):
    arrange(world)
    assert world.web.put(BASE + "/suppliers", json={"supplier_refs": ["Bodega Sol", "Destilería Luna"], "settlement_method": "check"}).json() == {"saved": 2}
    rows = {r["supplier_ref"]: r for r in world.web.get(BASE + "/suppliers").json()["suppliers"]}
    assert rows["bodega sol"]["pays_rate"] == "100" and rows["bodega sol"]["settlement_method"] == "check"
    assert rows["Destilería Luna"]["ready"] is False and len(rows["Destilería Luna"]["questions"]) == 3
    assert world.web.put(BASE + "/suppliers", json={"supplier_refs": ["X"], "pays_basis": "promotion_share", "pays_rate": "150"}).status_code == 409


def test_paste_previews_then_saves_and_reports_what_it_could_not_read(world):
    text = "Proveedor\tCrédito o cheque\t$ por caja\tDías para reclamar\nBodega Sol\tCrédito\t$2,50\t45\nLuna\tefectivo\t1\t30\n"
    seen = world.web.post(BASE + "/suppliers/paste", json={"text": text}).json()
    assert seen["rows"][0] == {"supplier_ref": "Bodega Sol", "settlement_method": "credit", "pays_basis": "per_case", "pays_rate": "2.50", "claim_deadline_days": 45}
    assert "settlement_method" not in seen["rows"][1] and "credit or check" in seen["problems"][0]["reason"]
    assert not world.db.tables.get("supplier_arrangements")
    assert world.web.post(BASE + "/suppliers/paste", json={"text": text, "save": True}).json()["saved"] == 2
    assert world.web.post(BASE + "/suppliers/paste", json={"text": "Name only\nx"}).status_code == 422


@pytest.mark.parametrize("role,view,edit", [("pricing_billbacks", 200, 200), ("ap_specialist", 200, 403), ("finance_controller", 200, 403), ("sales_rep", 403, 403)])
def test_roles(world, role, view, edit):
    world.who["role"] = role
    assert world.web.get(BASE).status_code == view
    assert world.web.put(BASE + "/suppliers", json={"supplier_refs": ["X"], "settlement_method": "credit"}).status_code == edit


def test_another_company_and_outages(world):
    assert world.web.post(BASE + "/claims", json={"promotion_id": promo("p-other")["id"]}).status_code == 404
    claim = make(world)
    world.who["company"] = B
    assert world.web.get(f"{BASE}/claims/{claim['id']}").status_code == 403  # no such user in that company
    world.who["company"] = A
    world.db.down.add("bill_back_claims")
    down = world.web.get(BASE)
    assert down.status_code == 503 and "synthetic" not in down.text


def test_open_period_is_not_billed(world):
    arrange(world)
    world.db.tables["brand_promotions"][0]["end_date"] = TODAY.isoformat()
    assert world.web.post(BASE + "/claims", json={"promotion_id": promo("p1")["id"]}).status_code == 409


def test_brand_period_without_a_promotion(world):
    arrange(world, pays_basis="per_case", pays_rate="2")
    body = {"supplier_ref": "Bodega Sol", "brand": "valley", "start_date": START.isoformat(), "end_date": END.isoformat(), "title": "Q4 program"}
    assert world.web.post(BASE + "/claims", json=body).json()["claimed_amount"] == "80.00"
    assert "already bills" in world.web.post(BASE + "/claims", json=body).json()["detail"]
    assert "nothing to bill" in world.web.post(BASE + "/claims", json={**body, "brand": "Unknown", "title": "u"}).json()["detail"]


def test_daily_check_tells_once_and_changes_nothing(world, monkeypatch):
    from tasks import bill_backs as job
    company = {"id": A, "qb_connection_status": "connected"}
    assert job.check_company(world.db, company, lambda _: world.adapter)["question"] == 1
    arrange(world, claim_deadline_days=15)
    assert job.check_company(world.db, company, lambda _: world.adapter)["deadline"] == 1
    claim = make(world)
    row = world.db.tables["bill_back_claims"][0]
    row.update(status="sent", sent_on=(TODAY - timedelta(days=40)).isoformat(), expected_by=(TODAY - timedelta(days=10)).isoformat())
    before = deepcopy(row)
    world.adapter.get_supplier_money_received.return_value = [
        {"kind": "credit", "id": "V", "supplier": "Bodega Sol", "amount": Decimal("100"), "date": TODAY.isoformat(), "reference": "CM", "memo": ""}]
    told = job.check_company(world.db, company, lambda _: world.adapter)
    assert (told["late"], told["payment"], told["deadline"]) == (1, 1, 0) and row == before
    assert not any(job.check_company(world.db, company, lambda _: world.adapter).values())
    assert claim["claim_number"] in " ".join(f["title"] for f in world.db.tables["feed_events"])


def test_lola_reads_the_arrangement_and_asks_for_what_is_missing(world):
    from app.ai import bill_back_tools as tool
    arrange(world, claim_deadline_days=None)
    text = tool.execute({"supplier": "bodega"}, user={"company_id": A}, db=world.db)
    assert '"settles_by":"credit"' in text and "How many days after a promotion ends" in text
    assert tool.authorized("sales_rep", world.db) == []
    world.db.down.add("supplier_arrangements")
    assert text != tool.execute({}, user={"company_id": A}, db=world.db) and "SOURCE UNAVAILABLE" in tool.execute({}, user={"company_id": A}, db=world.db)


def test_core_never_invents_a_deadline():
    assert core.claim_by({"claim_deadline_days": None}, date(2026, 1, 1)) is None
    assert core.missing({"no_bill_backs": True}) == []


def test_quickbooks_online_reads_supplier_checks_and_credits():
    import asyncio
    from app.connectors.qb_online import QBOnlineAdapter
    qb = QBOnlineAdapter.__new__(QBOnlineAdapter)
    asked = []

    async def query(entity, where="", **_):
        asked.append((entity, where))
        return [{"Id": "7", "TxnDate": "2026-12-01", "Line": [
            {"Id": "1", "Amount": 55.10, "DepositLineDetail": {"Entity": {"name": "Bodega", "type": "VENDOR"}, "CheckNum": "901"}},
            {"Id": "2", "Amount": 9, "DepositLineDetail": {"Entity": {"name": "Bar", "type": "CUSTOMER"}}}, {"Id": "3", "Amount": 1}]}]
    qb._query_all = query
    rows = asyncio.run(qb.get_vendor_deposits_read_only(date(2026, 11, 1)))
    assert [(r["source_id"], r["vendor_name"], r["total"], r["reference"]) for r in rows] == [("7-1", "Bodega", Decimal("55.1"), "901")]
    assert asked == [("Deposit", "TxnDate >= '2026-11-01'")]


def test_no_claim_is_made_while_brand_lists_cannot_be_read(world):
    arrange(world)
    world.adapter.get_item_brand_hints = AsyncMock(side_effect=RuntimeError("down"))
    refused = world.web.post(BASE + "/claims", json={"promotion_id": promo("p1")["id"]})
    assert refused.status_code == 409 and "too low" in refused.json()["detail"] and not world.db.tables.get("bill_back_claims")
    world.db.tables["brand_promotions"][0].update(brand=None, item_ids=["I1"])  # exact products need no brand list
    assert world.web.post(BASE + "/claims", json={"promotion_id": promo("p1")["id"]}).status_code == 200
