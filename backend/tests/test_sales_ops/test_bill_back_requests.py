"""Emailed bill backs: the right supplier, the right documents, one invoice, one email, one person's yes."""
from __future__ import annotations

import asyncio
import io
import json
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

import app.config as config
from app.api.deps import get_adapter, get_db
from app.bill_backs import core, files, requests, send, service
from app.connectors.qb_online import QBOnlineAdapter
from app.intelligence.sales_ops.order_match import Catalog
from app.main import app
from app.order_entry import collect, mail
from app.order_entry.read import Unreadable
from app.safety import kill_switch
from app.utils.company_date import company_today
from .fakes import FakeAdapter, FakeDB
from .test_api import auth as _auth

A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
URL = "/api/bill-backs"
PDF, PHOTO = b"%PDF-1.4 signed form", b"\xff\xd8\xff" + b"x" * 20_000
ITEMS = [{"id": str(i), "name": n, "sku": s, "price": "100"} for i, (n, s) in enumerate([
    ("La Fuerza Vermouth Rojo 6x1.5L", "LF-15"), ("La Fuerza Vermouth Rojo 12x750ml", "LF-750"), ("Santo Faro Rum Blanco 12x750ml", "SF-BLA"),
    ("Cayo Norte Gin 12x1L", "CN-GIN"), ("Dulce Isla Red 12x750ml", "DI-RED")])]
SOURCES = {"0": ["Vinicola Norte"], "1": ["Vinicola Norte"], "2": ["Ron Faro SA"], "3": ["Ron Faro SA", "Gin House"]}


def auth(role, company=A):
    return _auth(role, company=company)


def sheet(*lines) -> bytes:
    book = Workbook()
    for line in lines:
        book.active.append(line)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


CLAIM = sheet(["Bill back Dec tastings"], ["Product", "Account", "Invoice #", "Date", "Cases", "Per case", "Amount"],
              ["La Fuerza 750", "Dyckman Express", "1201", "12/02/2026", 10, 5, 50], ["La Fuerza 1.5", "Bergen Crown", "1207", "12/09/2026", 4, 5, "$20.00"],
              ["Total", "", "", "", 14, "", 70])


class QuickBooks:
    """Remembers what it was asked, like the real one across an interrupted try."""

    def __init__(self):
        self.invoices, self.files, self.emails, self.customers, self.fail, self.calls = [], [], [], {}, None, []

    def _step(self, name):
        self.calls.append(name)
        if self.fail == name:
            raise httpx.ReadTimeout("lost")

    async def get_income_accounts(self): return [{"id": "79", "name": "Supplier support"}]

    async def bill_back_customer(self, supplier, email, *, request_id):
        self._step("customer")
        return self.customers.setdefault(supplier, str(500 + len(self.customers)))

    async def bill_back_item(self, account, *, request_id):
        self._step("item")
        return "900"

    async def create_bill_back_invoice(self, values, *, request_id):
        self.invoices.append({"id": str(700 + len(self.invoices)), "number": values["number"], "customer_id": values["customer_id"],
                              "total": sum(Decimal(x["amount"]) for x in values["lines"]), "balance": sum(Decimal(x["amount"]) for x in values["lines"]),
                              "tax": Decimal(0), "emailed": False, "values": values})
        self._step("invoice")
        return self.invoices[-1]

    async def find_bill_back_invoice(self, number, since): return next((i for i in self.invoices if i["number"] == number), None)
    async def read_bill_back_invoice(self, iid): return next(i for i in self.invoices if i["id"] == iid)
    async def attached_files(self, iid): return [n for i, n, _ in self.files if i == iid]

    async def attach_file(self, iid, name, mime, data):
        self.files.append((iid, name, data))
        self._step("attach")
        return f"f{len(self.files)}"

    async def email_document(self, entity, iid, to):
        self.emails.append((entity, iid, to))
        next(i for i in self.invoices if i["id"] == iid)["emailed"] = True
        self._step("email")
        return {}


class Store:
    def __init__(self): self.kept = {}
    def from_(self, bucket): assert bucket == "bill-back-documents"; return self
    def upload(self, path, file, file_options): self.kept[path] = file
    def download(self, path): return self.kept[path]


@pytest.fixture
def desk(monkeypatch):
    db, qb, adapter = FakeDB({"companies": [{"id": A, "name": "Isla Verde"}], "users": [
        {"company_id": A, "id": "user-owner", "email": "olive@isla.example", "role": "owner", "is_active": True}]}), QuickBooks(), FakeAdapter()
    db.storage = Store()
    db.tables["supplier_arrangements"] = [{"company_id": A, "supplier_ref": "Vinicola Norte", "settlement_method": "check", "usual_pay_days": 45,
                                           "proof_required": ["photos", "account_list"], "contact_email": "ap@norte.example", "no_bill_backs": False}]
    db.tables["bill_back_settings"] = [{"company_id": A, "read_email": True, "send_on": True, "qb_account_id": "79"}]
    adapter.products, adapter.customers, adapter.emails = ITEMS, [], [{"id": "x"}]

    async def answer(value): return value
    adapter.get_suppliers = lambda: answer([{"id": "1", "name": "Vinicola Norte", "email": ""}, {"id": "2", "name": "Ron Faro SA", "email": "pay@faro.example"},
                                            {"id": "3", "name": "Gin House", "email": ""}])
    adapter.get_item_suppliers = lambda: answer(SOURCES)
    adapter.supplier_invoices = lambda: qb
    settings = config.get_settings()
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(**{**settings.model_dump(), "quickbooks_bill_backs_enabled": True}))
    monkeypatch.setattr(kill_switch.KillSwitch, "is_paused", lambda self, company_id: False)
    app.dependency_overrides[get_db], app.dependency_overrides[get_adapter] = lambda: db, lambda: adapter
    drafts = []

    async def process(self, action, payload, company_id, user_id):
        drafts.append((action, payload))
        return {"draft_id": "d1"}
    monkeypatch.setattr("app.actions.engine.ActionEngine.process", process)
    yield SimpleNamespace(web=TestClient(app), db=db, qb=qb, adapter=adapter, drafts=drafts, patch=monkeypatch)
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_adapter, None)


def email(mid, body="", subject="Bill back Dec tastings", attached=(), sender="rosa@dyckman.example", thread=""):
    def one(name, data):
        async def load(): return data
        return mail.File(name, len(data), load)
    return mail.Message(mid, sender, "Rosa Diaz", subject, body, thread or f"t-{mid}", [one(*f) for f in attached])


def gather(desk, *messages, ask=None):
    async def recent(_adapter, since): return list(messages)
    desk.patch.setattr(mail, "recent", recent)
    return asyncio.run(collect.collect(desk.db, A, desk.adapter, ask=ask))


def rows(desk, table="bill_back_requests"):
    return desk.db.tables.get(table, [])


def arrived(desk, photo=True):
    gather(desk, email("m1", "Please see attached", attached=[("claim.xlsx", CLAIM), *([("shelf.jpg", PHOTO)] if photo else [])]))
    return rows(desk)[0]


def approve(desk, rid, role="owner", total="70.00", supplier="Vinicola Norte", to="ap@norte.example"):
    return desk.web.post(f"{URL}/requests/{rid}/approve", json={"supplier": supplier, "total": total, "send_to": to}, headers=auth(role))


# ── reading and matching ─────────────────────────────────────────────────────

def test_an_emailed_bill_back_finds_the_supplier_from_the_product(desk):
    request = arrived(desk)
    group = request["result"]["groups"][0]
    assert (group["supplier"], group["amount"], group["missing"], group["ready"]) == ("Vinicola Norte", "70.00", [], True)
    assert (request["result"]["start"], request["result"]["end"]) == ("2026-12-02", "2026-12-09")
    assert [d["kind"] for d in rows(desk, "bill_back_documents")] == ["request", "photos"]
    assert rows(desk, "order_queue") == []            # never read as an order
    assert desk.qb.invoices == [] and desk.qb.emails == []
    gather(desk, email("m1", "Please see attached", attached=[("claim.xlsx", CLAIM)]))
    assert len(rows(desk)) == 1


def build(lines, **kw):
    asked = {"program": "P", "start": "2026-12-01", "end": "2026-12-20", "total": "", "lines": lines, **kw.pop("asked", {})}
    return requests.build(asked, catalog=Catalog(ITEMS), sources=SOURCES, known=kw.pop("known", {"vinicola norte": {"settlement_method": "check"}}),
                          emails={}, documents=kw.pop("documents", [{"kind": "other"}]), **kw)


def line(text, **kw):
    return {"text": text, "sku": "", "cases": "", "rate": "", "amount": "25", "account": "", "invoice": "", "date": "", **kw}


def test_a_product_without_its_size_still_leads_to_its_supplier():
    assert build([line("la fuerza")])["groups"][0]["supplier"] == "Vinicola Norte"


@pytest.mark.parametrize("text,why", [("cayo norte gin", "more than one supplier"), ("dulce isla red", "does not show who sells"), ("purple rain", "No product")])
def test_an_unclear_supplier_is_never_guessed(text, why):
    result = build([line(text)])
    assert result["groups"] == [] and why in result["problems"][0]
    assert build([line(text)], choices={"lines": {"0": {"supplier": "Vinicola Norte"}}})["groups"][0]["ready"] is True


def test_products_of_two_suppliers_become_two_bill_backs():
    result = build([line("la fuerza 750"), line("santo faro blanco", amount="40")])
    assert [(g["supplier"], g["amount"]) for g in result["groups"]] == [("Vinicola Norte", "25.00"), ("Ron Faro SA", "40.00")]
    assert result["groups"][1]["questions"] == ["Does it pay by credit or by check?"]


def test_a_cost_with_no_product_goes_with_the_product_beside_it_after_a_yes():
    lines = [line("la fuerza 750"), line("tasting staff", amount="150")]
    asked = build(lines)
    assert "rest of this request is for Vinicola Norte" in asked["problems"][0] and asked["groups"][0]["ready"] is False
    assert build(lines, choices={"lines": {"1": {"ok": True}}})["groups"][0]["amount"] == "175.00"


def test_money_that_does_not_add_up_waits_for_a_person():
    wrong = build([line("la fuerza", cases="10", rate="5", amount="60")])
    assert "says $60.00" in wrong["problems"][0] and wrong["groups"][0]["ready"] is False
    assert build([line("la fuerza", cases="10", rate="5", amount="60")], choices={"lines": {"0": {"amount": "50"}}})["groups"][0]["amount"] == "50.00"
    assert "says $99.00 in total" in build([line("la fuerza")], asked={"total": "99"})["problems"][0]
    assert "Enter the amount" in build([line("la fuerza", amount="")])["problems"][0]
    assert "dates" in build([line("la fuerza")], asked={"start": "", "end": ""})["problems"][0]


def test_the_ai_only_copies_and_proof_never_adds_money():
    reply = {"is_bill_back": True, "kind": "request", "lines": [{"product": "la fuerza", "amount": "50", "cases": "77"}]}
    found = requests.parse_reply(json.dumps(reply), "tasting la fuerza $50")
    assert found["lines"][0]["amount"] == "50" and found["lines"][0]["cases"] == ""
    proof = {"name": "inv.pdf", "found": {**found, "kind": "invoice_list"}}
    assert requests.combine(found, [proof])["asked"]["lines"] == found["lines"]
    claim = {"name": "c.pdf", "found": found}
    assert "email text also has amounts" in " ".join(requests.combine(found, [claim])["warnings"])


def test_a_sales_report_is_proof_and_never_becomes_the_charge(desk):
    report = sheet(["Product", "Customer", "Invoice", "Amount"], ["La Fuerza 750", "Dyckman", "1201", 1000])

    async def ask(content):
        text = content[0]["text"]
        if "1201" in text:
            return json.dumps({"is_bill_back": False, "kind": "invoice_list", "lines": []})
        return json.dumps({"is_bill_back": True, "kind": "request", "start": "2026-12-01", "end": "2026-12-05", "lines": [{"product": "la fuerza 750", "amount": "50"}]})
    gather(desk, email("m1", "Please bill back $50 for la fuerza 750", attached=[("december.xlsx", report)]), ask=ask)
    assert rows(desk)[0]["result"]["total"] == "50.00" and rows(desk, "bill_back_documents")[0]["kind"] == "invoice_list"
    # The same without AI: the amounts are not used.
    found = asyncio.run(requests.read_file("december.xlsx", report, None))
    assert found["lines"] == [] and "not as charges" in found["warnings"][0]


def test_after_one_supplier_is_billed_the_other_can_still_be_finished(desk):
    two = sheet(["Bill back"], ["Product", "Account", "Date", "Per case", "Cases"], ["La Fuerza 750", "D", "12/02/2026", 5, 10], ["Santo Faro Blanco", "D", "12/02/2026", 2, 10])
    gather(desk, email("m1", "x", attached=[("claim.xlsx", two), ("shelf.jpg", PHOTO)]))
    rid = rows(desk)[0]["id"]
    # The sheet shows both suppliers' money, so it goes to nobody until a person says so.
    assert rows(desk)[0]["result"]["groups"][0]["missing"] == ["Photos"]
    photo = next(d["id"] for d in rows(desk, "bill_back_documents") if d["kind"] == "photos")
    put = lambda who: desk.web.put(f"{URL}/requests/{rid}/files/{photo}", json={"goes_to": who}, headers=auth("owner"))  # noqa: E731
    assert put("Zed").status_code == 422 and put("Vinicola Norte").status_code == 200
    assert approve(desk, rid, total="50.00").json()["sent"] is True and rows(desk)[0]["status"] == "review"
    assert [n for _, n, _ in desk.qb.files][1:] == ["shelf.jpg"]
    say = lambda body: desk.web.post(f"{URL}/requests/{rid}/review", json=body, headers=auth("owner"))  # noqa: E731
    assert say({"lines": {"0": {"amount": "99"}}}).status_code == 409
    assert say({"documents_ok": "Vinicola Norte"}).status_code == 409
    assert say({"method": "credit", "method_for": "Ron Faro SA"}).status_code == 200
    # QuickBooks now names another supplier for the billed product: it is not billed again.
    desk.patch.setitem(SOURCES, "1", ["Ron Faro SA"])
    faro = next(a for a in rows(desk, "supplier_arrangements") if a["supplier_ref"] == "Ron Faro SA")
    faro["no_bill_backs"] = True
    assert approve(desk, rid, total="20.00", supplier="Ron Faro SA", to="pay@faro.example").status_code == 409
    faro["no_bill_backs"] = False
    assert say({"documents_ok": "Ron Faro SA"}).status_code == 200
    assert approve(desk, rid, total="20.00", supplier="Ron Faro SA", to="pay@faro.example").json()["sent"] is True
    assert rows(desk)[0]["status"] == "billed" and [i["total"] for i in desk.qb.invoices] == [Decimal("50.00"), Decimal("20.00")]
    assert len(desk.qb.files) == 3 and desk.qb.files[2][1].endswith("details.xlsx")


def test_a_sheet_total_that_does_not_match_and_an_unread_file_wait_for_a_person(desk):
    wrong = sheet(["Bill back"], ["Product", "Date", "Per case", "Cases"], ["La Fuerza 750", "12/02/2026", 5, 10], ["Total", "", "", 100])
    gather(desk, email("m1", "x", attached=[("claim.xlsx", wrong), ("shelf.jpg", PHOTO), ("more.zip", b"PK")]))
    problems = " ".join(rows(desk)[0]["result"]["problems"])
    assert "says $100.00 in total" in problems and "may be missing" in problems
    say = desk.web.post(f"{URL}/requests/{rows(desk)[0]['id']}/review", json={"total_ok": True, "complete_ok": True}, headers=auth("owner")).json()
    assert say["result"]["problems"] == []


def test_a_charge_without_its_amount_and_a_second_sheet_are_not_lost(desk):
    book = load_workbook(io.BytesIO(sheet(["Bill back"], ["Product", "Date", "Per case", "Cases"], ["La Fuerza 750", "12/02/2026", 5, 10],
                                          ["Tasting staff", "", "", ""], ["Total", "", "", ""], ["Thank you", "", "", ""])))
    book.create_sheet("More").append(["Santo Faro Blanco", 80])
    out = io.BytesIO()
    book.save(out)
    gather(desk, email("m1", "x", attached=[("claim.xlsx", out.getvalue()), ("shelf.jpg", PHOTO)]))
    result = rows(desk)[0]["result"]
    assert [x["text"] for x in result["lines"]] == ["La Fuerza 750", "Tasting staff"]
    assert "Tasting staff: Enter the amount" in result["problems"] and "may be missing" in " ".join(result["problems"])


def test_a_long_pdf_is_never_called_complete(monkeypatch):
    from pypdf import PdfWriter
    from app.order_entry import read
    writer = PdfWriter()
    for _ in range(16):
        writer.add_blank_page(100, 100)
    out = io.BytesIO()
    writer.write(out)
    monkeypatch.setattr(read, "pdf_text", lambda data: "La Fuerza tasting at Dyckman Express on December 2 for $50 please bill")

    async def ask(_content): return json.dumps({"is_bill_back": True, "kind": "request", "lines": [{"product": "la fuerza", "amount": "50"}]})
    assert asyncio.run(requests.read_file("a.pdf", out.getvalue(), ask))["incomplete"] is True


def test_a_word_file_or_a_very_large_photo_must_be_opened_by_a_person():
    for name, data in (("terms.docx", b"PK12"), ("photo.jpg", b"\xff\xd8\xff" + b"x" * 4_000_000)):
        found = asyncio.run(requests.read_file(name, data, None))
        assert found["incomplete"] is True and "not read" in found["warnings"][0]


def test_bill_back_staff_can_gather(desk):
    from tasks import order_collection
    started = []
    rows(desk, "users").append({"company_id": A, "id": "user-pricing_billbacks", "email": "p@isla.example", "role": "pricing_billbacks", "is_active": True})
    desk.patch.setattr(order_collection.run, "apply_async", lambda args, **_k: started.append(args[0]))
    assert desk.web.post(f"{URL}/requests/gather", headers=auth("pricing_billbacks")).status_code == 200 and started == [A]
    assert desk.web.post(f"{URL}/requests/gather", headers=auth("sales_rep")).status_code == 403


def test_what_was_cut_off_is_never_called_complete():
    many = json.dumps({"is_bill_back": True, "kind": "request", "lines": [{"product": "la fuerza", "amount": "5"}] * 201})
    assert requests.parse_reply(many, "la fuerza 5")["incomplete"] is True

    async def ask(_content): return json.dumps({"is_bill_back": True, "kind": "request", "lines": [{"product": "la fuerza", "amount": "5"}]})
    long = asyncio.run(requests.read_text("la fuerza $5 " + "x " * 20_000, ask))
    asked = requests.combine(long, [])["asked"]
    assert asked["incomplete"] is True and "may be missing" in " ".join(build(asked["lines"], asked=asked)["problems"])


def test_the_same_claim_file_twice_is_held(desk):
    arrived(desk)
    gather(desk, email("m2", "again", attached=[("copy.xlsx", CLAIM)]))
    assert "Possible repeat" in rows(desk)[1]["result"]["problems"][0]


def test_only_real_documents_are_kept():
    for name, data in (("a.exe", b"MZ"), ("a.pdf", b"MZ"), ("a.jpg", b"%PDF"), ("a.pdf", b""), ("a.csv", b"a\x00b"), ("a.pdf", b"%PDF" + b"x" * (8 * 1024 * 1024))):
        with pytest.raises(Unreadable):
            files.inspect(name, data)


# ── missing documents ────────────────────────────────────────────────────────

def test_missing_documents_are_asked_for_and_the_answer_completes_the_request(desk):
    request = arrived(desk, photo=False)
    assert request["result"]["groups"][0]["missing"] == ["Photos"]       # the account list is made from the lines
    assert approve(desk, request["id"]).status_code == 409
    asked = desk.web.post(f"{URL}/requests/{request['id']}/ask-documents", json={"supplier": "Vinicola Norte"}, headers=auth("owner"))
    assert asked.json()["status"] == "waiting"
    action, content = desk.drafts[0]
    assert action == "email_reply" and content["to"] == "rosa@dyckman.example" and "- Photos" in content["body"]
    code = requests.code_of(request["id"])
    assert code in content["subject"]
    # A stranger who quotes the code cannot add files.
    gather(desk, email("m8", "here", subject=f"Re: {code}", attached=[("x.jpg", PHOTO + b"1")], sender="evil@example.com"))
    assert len(rows(desk, "bill_back_documents")) == 1
    gather(desk, email("m9", "here", subject=f"Re: Documents needed for bill back {code}", attached=[("shelf.jpg", PHOTO)]))
    after = next(r for r in rows(desk) if r["id"] == request["id"])
    assert after["status"] == "review" and after["result"]["groups"][0]["ready"] is True


def test_a_person_can_add_a_document_or_send_without_it(desk):
    request = arrived(desk, photo=False)
    up = desk.web.post(f"{URL}/requests/{request['id']}/files", files={"file": ("photo.jpg", PHOTO, "image/jpeg")}, data={"kind": "photos"}, headers=auth("owner"))
    assert up.status_code == 200 and up.json()["result"]["groups"][0]["ready"] is True
    document = up.json()["documents"][1]
    got = desk.web.get(f"{URL}/requests/{request['id']}/files/{document['id']}", headers=auth("owner"))
    assert got.content == PHOTO and got.headers["content-disposition"].startswith("attachment")
    assert desk.web.get(f"{URL}/requests/{request['id']}/files/{document['id']}", headers=auth("owner", B)).status_code in (403, 404)
    other = build([line("la fuerza")], known={"vinicola norte": {"settlement_method": "check", "proof_required": ["photos"]}},
                  choices={"suppliers": {"vinicola norte": {"documents_ok": True}}})
    assert other["groups"][0]["ready"] is True and other["groups"][0]["waived"] == ["Photos"]


# ── approve and send ─────────────────────────────────────────────────────────

def test_one_yes_makes_the_invoice_with_its_documents_and_sends_it(desk):
    request = arrived(desk)
    done = approve(desk, request["id"])
    assert done.status_code == 200 and done.json()["sent"] is True, done.text
    invoice = desk.qb.invoices[0]
    assert invoice["total"] == Decimal("70.00") and invoice["values"]["email"] == "ap@norte.example"
    assert date.fromisoformat(invoice["values"]["due"]) - date.fromisoformat(invoice["values"]["date"]) == timedelta(days=45)
    names = [n for _, n, _ in desk.qb.files]
    assert names[0].endswith("details.xlsx") and names[1:] == ["claim.xlsx", "shelf.jpg"]
    details = load_workbook(io.BytesIO(desk.qb.files[0][2])).active
    assert [c.value for c in details[2]][:4] == ["Dyckman Express", "1201", "2026-12-02", "La Fuerza Vermouth Rojo 12x750ml"]
    assert desk.qb.emails == [("invoice", "700", "ap@norte.example")]
    claim = rows(desk, "bill_back_claims")[0]
    assert claim["status"] == "sent" and claim["qb_state"] == "sent" and rows(desk)[0]["status"] == "billed"
    assert core.day(claim["expected_by"]) == company_today(desk.db, A) + timedelta(days=45)
    assert approve(desk, request["id"]).status_code == 409 and len(desk.qb.invoices) == 1


@pytest.mark.parametrize("step", ["customer", "item", "invoice", "attach", "email"])
def test_a_stop_at_any_step_continues_without_doing_anything_twice(desk, step):
    request = arrived(desk)
    desk.qb.fail = step
    first = approve(desk, request["id"]).json()
    assert first["sent"] is False and "continues where it stopped" in first["note"]
    claim = rows(desk, "bill_back_claims")[0]
    assert claim["qb_state"] == "failed" and claim["status"] == "draft"
    desk.qb.fail = None
    again = desk.web.post(f"{URL}/claims/{claim['id']}/send", json={"total": "70.00", "send_to": "ap@norte.example"}, headers=auth("owner"))
    assert again.json()["sent"] is True, again.text
    assert len(desk.qb.invoices) == 1 and len(desk.qb.files) == 3 and len(desk.qb.emails) == 1


def test_who_and_what_stops_it(desk):
    request = arrived(desk)
    for role in ("sales_rep", "warehouse", "viewer", "back_office"):
        assert approve(desk, request["id"], role).status_code == 403
    assert approve(desk, request["id"], total="69.00").status_code == 409
    assert desk.web.post(f"{URL}/requests/{request['id']}/approve", json={"supplier": "Vinicola Norte", "total": "70.00", "send_to": "a@b.co,c@d.co"},
                         headers=auth("owner")).status_code == 422
    assert approve(desk, request["id"], "owner").status_code == 200
    ok = lambda **kw: send.allowed(desk.db, A, {"send_on": True, "qb_account_id": "79", **kw})  # noqa: E731
    assert ok() == (True, "") and "account" in ok(qb_account_id=None)[1] and "switched off" in ok(send_on=False)[1]
    desk.patch.setattr(kill_switch.KillSwitch, "is_paused", lambda self, company_id: True)
    assert "paused" in ok()[1]
    desk.patch.setattr(config, "get_settings", lambda: SimpleNamespace(quickbooks_bill_backs_enabled=False))
    assert "on the server" in ok()[1]


def test_with_sending_off_the_bill_back_is_only_prepared(desk):
    desk.db.tables["bill_back_settings"][0]["send_on"] = False
    request = arrived(desk)
    done = approve(desk, request["id"], to=None).json()
    assert done["sent"] is False and desk.qb.calls == [] and rows(desk, "bill_back_claims")[0]["status"] == "draft"


def test_an_invoice_that_does_not_match_is_never_emailed(desk):
    request = arrived(desk)
    create = desk.qb.create_bill_back_invoice

    async def wrong(values, *, request_id):
        made = await create(values, request_id=request_id)
        made["total"] += 5
        return made
    desk.qb.create_bill_back_invoice = wrong
    done = approve(desk, request["id"]).json()
    assert done["sent"] is False and "was not emailed" in done["note"] and desk.qb.emails == []


def test_payment_on_the_invoice_is_offered_for_confirmation(desk):
    request = arrived(desk)
    claim_id = approve(desk, request["id"]).json()["claim_id"]

    async def none(_since): return []
    desk.adapter.get_supplier_money_received = none
    desk.qb.invoices[0]["balance"] = Decimal("30")
    match = desk.web.get(f"{URL}/claims/{claim_id}/payments", headers=auth("owner")).json()["matches"][0]
    assert match["amount"] == "40.00" and match["id"] == "invoice-700"


def test_a_late_bill_back_gets_one_follow_up_a_week_for_approval(desk):
    from tasks.bill_backs import _write_reminders
    request = arrived(desk)
    approve(desk, request["id"])
    claim = rows(desk, "bill_back_claims")[0]
    claim["expected_by"] = (service.today() - timedelta(days=3)).isoformat()
    desk.patch.setattr("tasks.bill_backs._tell", lambda *a, **k: True)
    late = lambda: {"late": service.overview(desk.db, A, on=service.today())["late"]}  # noqa: E731
    assert _write_reminders(desk.db, {"id": A, "name": "Isla Verde"}, late(), service.today()) == 1
    assert _write_reminders(desk.db, {"id": A, "name": "Isla Verde"}, late(), service.today()) == 0
    action, content = desk.drafts[-1]
    assert action == "email_reply" and content["to"] == "ap@norte.example" and "$70.00" in content["body"] and len(desk.qb.emails) == 1


# ── QuickBooks requests ──────────────────────────────────────────────────────

def test_quickbooks_invoice_is_untaxed_marked_and_not_a_sale():
    qb, sent = QBOnlineAdapter.__new__(QBOnlineAdapter), {}

    async def post(entity, payload, *, request_id=None):
        sent.update(entity=entity, payload=payload)
        return {"Invoice": {**payload, "Id": "9", "TotalAmt": 70, "Balance": 70}}

    async def query(entity, where="", **_k):
        return [{**sent["payload"], "Id": "9", "TotalAmt": 70, "Balance": 70}]
    qb._post, qb._query_all, qb._read_pages, qb._recent = post, query, query, None
    made = asyncio.run(qb.create_bill_back_invoice({"customer_id": "5", "item_id": "900", "date": "2026-12-30", "due": "2027-01-29", "number": "BB-0A", "email": "a@b.co",
                                                    "memo": "m", "lines": [{"amount": "70.00", "description": "x"}]}, request_id="r"))
    detail = sent["payload"]["Line"][0]["SalesItemLineDetail"]
    assert made["total"] == Decimal("70") and detail["TaxCodeRef"] == {"value": "NON"} and detail["ItemRef"] == {"value": "900"}
    for read_sales in (qb.get_invoices, qb.get_invoice_summaries):
        assert asyncio.run(read_sales(date(2026, 12, 1), date(2026, 12, 31))) == []
    assert asyncio.run(qb.find_bill_back_invoice("BB-0A", date(2026, 12, 1)))["id"] == "9"


def test_who_sells_each_product():
    qb = QBOnlineAdapter.__new__(QBOnlineAdapter)
    bought = lambda vendor, item: {"VendorRef": {"value": "1", "name": vendor}, "Line": [{"ItemBasedExpenseLineDetail": {"ItemRef": {"value": item}}}]}  # noqa: E731
    data = {"Item": [{"Id": "1", "PrefVendorRef": {"value": "7", "name": "Best"}}, {"Id": "2"}],
            "PurchaseOrder": [bought("Other", "1"), bought("Norte", "2")], "Bill": [bought("Norte", "2"), bought("Sur", "2")]}

    async def query(entity, where="", **_k): return data[entity]
    qb._query_all = query
    assert asyncio.run(qb.get_item_suppliers()) == {"1": ["Best"], "2": ["Norte", "Sur"]}


def test_it_is_off_by_default():
    assert config.Settings.model_fields["quickbooks_bill_backs_enabled"].default is False
    assert requests.SETTINGS["read_email"] is False and requests.SETTINGS["send_on"] is False


@pytest.mark.parametrize("name, data, broken", [
    ("charges.txt", b"Promotion staff $75", True), ("charges.txt", b"Promotion staff $75", False), ("photo.png", b"\x89PNG\r\n\x1a\n", True)])
def test_a_file_the_ai_could_not_read_waits_for_a_person(name, data, broken):
    async def fails(_blocks):
        raise TimeoutError

    found = asyncio.run(requests.read_file(name, data, fails if broken else None))
    claim = {"found": {**requests._nothing("request"), "is_bill_back": True, "lines": [{"text": "x", "amount": "50"}]}}
    assert requests.combine(requests._nothing("other"), [claim, {"found": found}])["asked"]["incomplete"] is True
