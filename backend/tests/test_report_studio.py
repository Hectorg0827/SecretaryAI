"""Report Studio: the owner chooses who sees what; figures stay inside that choice."""
import base64
import csv
import io
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.api import report_studio as api
from app.api.deps import get_db
from app.auth.rbac import ROLE_PERMISSIONS, get_current_user
from app.middleware.department_role_boundary import DEPARTMENT_ROLES, department_endpoint_allowed
from app.middleware.finance_role_boundary import FINANCE_EMPLOYEE_ROLES, finance_endpoint_allowed
from app.reporting import engine
from app.reporting.access import REPORTS, Access, can_have
from app.reporting.engine import ReportDefinition
from app.reporting.labels import LABELS
from test_sales_ops.fakes import FakeDB

C, OTHER = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
OWNER, MANAGER, REP, VIEWER, OUTSIDER = (f"{i}0000000-0000-0000-0000-000000000000" for i in range(1, 6))
TODAY = date.today()
START = TODAY - timedelta(days=20)
DAY = TODAY - timedelta(days=5)


def invoice(ident, customer, amount, *, day=DAY, rep="Ana", item="p1", qty="2", **extra):
    return {"id": ident, "qb_id": ident, "date": day, "customer_id": customer, "customer_name": f"Shop {customer}",
            "total": D(amount), "status": "open", "sales_rep": rep,
            "line_items": [{"item_id": item, "name": "Wine", "quantity": D(qty), "amount": D(amount)}], **extra}


class Books:
    """A stand-in for QuickBooks."""
    reads = 0
    on_read = None
    now = [invoice("1", "a", "100.00"), invoice("2", "b", "900.00", rep="Luis", item="p2")]
    before = [invoice("9", "a", "80.00", day=DAY.replace(year=DAY.year - 1) if (DAY.month, DAY.day) != (2, 29)
                      else date(DAY.year - 1, 2, 28))]
    credits = [{"id": "c1", "txn_date": DAY.isoformat(), "customer_id": "a", "customer_name": "Shop a",
                "total": D("10.00"), "status": "paid", "line_items": [
                    {"item_id": "p1", "name": "Wine", "quantity": D("1"), "amount": D("10.00")}]}]
    invoices = [
        SimpleNamespace(qb_id="1", customer_id="a", customer_name="Shop a", balance=D("50.00"),
                        due_date=TODAY - timedelta(days=45), currency="USD"),
        SimpleNamespace(qb_id="2", customer_id="b", customer_name="Shop b", balance=D("70.00"),
                        due_date=TODAY + timedelta(days=45), currency="USD")]
    bills = [{"source_bill_id": "7", "vendor_id": "v", "vendor_name": "Vineyard", "balance": D("30.00"),
              "due_date": None, "currency": "USD"}]
    stock = [
        {"id": "p1", "name": "Wine", "sku": "W1", "brand": "Casa", "supplier_id": "v", "supplier": "Vineyard",
         "on_hand": D("10"), "reorder_point": D("12"), "unit_cost": D("4.5")},
        {"id": "p2", "name": "Rum", "sku": None, "brand": None, "supplier_id": "", "supplier": "",
         "on_hand": D("-1"), "reorder_point": None, "unit_cost": D("3")}]

    async def _seen(self, value):
        Books.reads += 1
        if Books.on_read:
            Books.on_read()
        return value

    async def get_sales_report_inputs(self, *, current, prior):
        return await self._seen({
            "current_invoices": self.now, "prior_invoices": self.before, "current_receipts": [],
            "prior_receipts": [], "current_credits": self.credits, "prior_credits": [],
            "items": {"p1": {"name": "Wine", "brand": "Casa"}, "p2": {"name": "Rum", "brand": None}},
            "rep_field": "configured"})

    async def get_open_invoice_summaries(self):
        return await self._seen(self.invoices)

    async def get_open_bills_read_only(self):
        return await self._seen(self.bills)

    async def get_stock_items_read_only(self):
        return await self._seen(self.stock)

    async def get_item_costs_read_only(self):
        return {"p1": {"name": "Wine", "brand": "Casa", "unit_cost": D("30")}, "p2": {"name": "Rum", "unit_cost": None}}

    async def get_inventory_qb(self):
        return await self._seen([SimpleNamespace(qb_id="p1", name="Wine", sku="W1", quantity_on_hand=D("10.50"),
                                                 reorder_point=D("3"))])

    async def get_home_currency_read_only(self):
        return "USD"


def person(ident, role, company=C, active=True):
    return {"id": ident, "company_id": company, "role": role, "is_active": active,
            "full_name": f"{role} person", "email": f"{role}@example.test"}


@pytest.fixture
def studio(monkeypatch):
    db = FakeDB({
        "users": [person(OWNER, "owner"), person(MANAGER, "manager"), person(REP, "sales_rep"),
                  person(VIEWER, "viewer"), person(OUTSIDER, "manager", OTHER)],
        "accounts": [{"company_id": C, "qb_customer_id": "a", "assigned_rep_id": REP},
                     {"company_id": C, "qb_customer_id": "b", "assigned_rep_id": MANAGER}],
        "product_brand_overrides": [], "report_access": [], "saved_reports": [], "audit_events": []})
    books = Books()
    Books.reads, Books.on_read = 0, None
    monkeypatch.setattr(api, "get_adapter", lambda user, db: books)
    app = FastAPI()
    app.include_router(api.router, prefix="/r")
    who = {}
    app.dependency_overrides[get_current_user] = lambda: dict(who)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    def act(ident, role, company=C):
        who.clear()
        who.update(sub=ident, role=role, company_id=company)
        return client

    def give(ident, reports):
        return act(OWNER, "owner").put(f"/r/access/{ident}", json={"reports": reports})
    return SimpleNamespace(db=db, act=act, give=give, books=books)


def ask(report, group, columns, dated=False):
    return {"report": report, "group_by": group, "columns": columns,
            **({"start": START.isoformat(), "end": TODAY.isoformat()} if dated else {})}


SALES = ask("sales", "customer", ["net_sales", "prior_sales", "change", "change_pct", "orders"], True)


# ── who sees what ─────────────────────────────────────────────────────────────

def test_everyone_but_the_owner_starts_with_nothing(studio):
    assert [r["report"] for r in studio.act(OWNER, "owner").get("/r/catalog").json()["reports"]] == list(REPORTS)
    for ident, role in ((MANAGER, "manager"), (REP, "sales_rep"), (VIEWER, "viewer")):
        client = studio.act(ident, role)
        body = client.get("/r/catalog").json()
        assert body["reports"] == [] and body["can_manage"] is False
        assert client.post("/r/run", json=SALES).status_code == 403
        assert client.post("/r/export", json={"definition": SALES, "format": "csv"}).status_code == 403
        assert client.post("/r/saved", json={"name": "x", "definition": SALES}).status_code == 403
    assert Books.reads == 0  # refused before QuickBooks was read


def test_only_the_owner_can_see_or_change_access(studio):
    for ident, role in ((MANAGER, "manager"), (REP, "sales_rep"), (VIEWER, "viewer")):
        client = studio.act(ident, role)
        assert client.get("/r/access").status_code == 403
        assert client.put(f"/r/access/{ident}", json={"reports": ["sales"]}).status_code == 403
    # A session that still says owner, after the job changed.
    assert studio.act(MANAGER, "owner").put(f"/r/access/{MANAGER}", json={"reports": ["sales"]}).status_code == 403
    assert studio.db.tables["report_access"] == []


def test_owner_gives_and_takes_away_and_it_works_at_once(studio):
    now = studio.give(MANAGER, ["sales", "payables"]).json()
    assert now["reports"] == ["sales", "payables"]
    client = studio.act(MANAGER, "manager")
    assert client.post("/r/run", json=SALES).status_code == 200
    assert studio.give(MANAGER, ["payables"]).json()["reports"] == ["payables"]
    client = studio.act(MANAGER, "manager")
    assert client.post("/r/run", json=SALES).status_code == 403
    assert client.post("/r/run", json=ask("payables", "supplier", ["open_balance"])).status_code == 200
    events = [e for e in studio.db.tables["audit_events"] if e["event_type"] == "report_access_changed"]
    assert len(events) == 2 and events[0]["actor_id"] == OWNER


def test_choices_stay_inside_the_company_and_the_rules(studio):
    assert studio.give(OUTSIDER, ["sales"]).status_code == 404
    assert studio.give(OWNER, ["sales"]).status_code == 409
    assert studio.give(REP, ["profit"]).status_code == 422
    assert studio.give(REP, ["payroll"]).status_code == 422
    assert studio.db.tables["report_access"] == []
    people = studio.act(OWNER, "owner").get("/r/access").json()["people"]
    assert {p["id"] for p in people} == {OWNER, MANAGER, REP, VIEWER}
    rep = next(p for p in people if p["id"] == REP)
    assert rep["can_have"] == ["sales", "receivables", "stock"]


def test_a_new_job_switches_reports_off_until_the_owner_chooses_again(studio):
    studio.give(MANAGER, ["profit", "sales"])
    next(u for u in studio.db.tables["users"] if u["id"] == MANAGER)["role"] = "sales_rep"
    assert studio.act(MANAGER, "sales_rep").get("/r/catalog").json()["reports"] == []
    seen = next(p for p in studio.act(OWNER, "owner").get("/r/access").json()["people"] if p["id"] == MANAGER)
    assert seen["reports"] == [] and seen["job_changed"] is True
    again = studio.give(MANAGER, ["sales"]).json()
    assert again["reports"] == ["sales"] and again["job_changed"] is False
    assert len(studio.db.tables["report_access"]) == 1


def test_someone_switched_off_is_refused(studio):
    studio.give(MANAGER, ["sales"])
    next(u for u in studio.db.tables["users"] if u["id"] == MANAGER)["is_active"] = False
    assert studio.act(MANAGER, "manager").post("/r/run", json=SALES).status_code == 403


def test_access_taken_away_while_quickbooks_is_read_sends_nothing(studio):
    studio.give(MANAGER, ["sales"])
    Books.on_read = lambda: studio.db.tables["report_access"].clear()
    reply = studio.act(MANAGER, "manager").post("/r/run", json=SALES)
    assert reply.status_code == 403 and "Shop" not in reply.text


@pytest.mark.parametrize("kind,maker", [("csv", "export_csv"), ("xlsx", "export_xlsx")])
def test_access_taken_away_while_the_file_is_made_sends_nothing(studio, monkeypatch, kind, maker):
    studio.give(MANAGER, ["sales"])
    make = getattr(api, maker)

    def slow(*args):
        studio.db.tables["report_access"].clear()
        return make(*args)
    monkeypatch.setattr(api, maker, slow)
    reply = studio.act(MANAGER, "manager").post("/r/export", json={"definition": SALES, "format": kind})
    assert reply.status_code == 403 and "content_base64" not in reply.text


def test_choices_marked_as_used_up_by_a_job_change_stay_off(studio):
    """The database marks the rows (scripts/test_report_studio.sql); the old job alone is not enough."""
    studio.give(MANAGER, ["sales"])
    studio.db.tables["report_access"][0]["role"] = "earlier job"
    assert studio.act(MANAGER, "manager").get("/r/catalog").json()["reports"] == []
    seen = next(p for p in studio.act(OWNER, "owner").get("/r/access").json()["people"] if p["id"] == MANAGER)
    assert seen["reports"] == [] and seen["job_changed"] is True
    assert studio.give(MANAGER, ["sales"]).json()["reports"] == ["sales"]


def test_a_failed_access_check_is_never_a_yes(studio):
    studio.db.fail.add("report_access")
    assert studio.act(MANAGER, "manager").post("/r/run", json=SALES).status_code == 503
    assert Books.reads == 0


def test_every_job_can_reach_report_studio_but_not_the_owner_screen():
    for role in FINANCE_EMPLOYEE_ROLES | DEPARTMENT_ROLES:
        allowed = finance_endpoint_allowed if role in FINANCE_EMPLOYEE_ROLES else department_endpoint_allowed
        assert allowed(role, "GET", "/api/report-studio/catalog") and allowed(role, "POST", "/api/report-studio/run")
        assert allowed(role, "DELETE", f"/api/report-studio/saved/{REP}")
        assert not allowed(role, "GET", "/api/report-studio/access")
        assert not allowed(role, "PUT", f"/api/report-studio/access/{REP}")


# ── the figures ───────────────────────────────────────────────────────────────

def test_sales_after_credits_with_total(studio):
    body = studio.act(OWNER, "owner").post("/r/run", json=SALES).json()
    assert body["columns"] == ["customer", "net_sales", "prior_sales", "change", "change_pct", "orders"]
    assert body["rows"] == [["Shop b", "900.00", "0.00", "900.00", None, 1], ["Shop a", "90.00", "80.00", "10.00", "12.5", 1]]
    assert body["total"] == ["", "990.00", "80.00", "910.00", "1137.5", 2]
    assert body["currency"] == "USD" and body["own_customers"] is False


def test_sales_agree_with_the_existing_sales_report(studio):
    from app.intelligence.sales_report import build_sales_facts, prior_period
    prior = prior_period(START, TODAY)
    b = Books
    facts = build_sales_facts(current_invoices=b.now, prior_invoices=b.before, current_credits=b.credits,
                              current=(START, TODAY), prior=prior, items={}, brand_overrides={})["facts"]
    total = studio.act(OWNER, "owner").post("/r/run", json=SALES).json()["total"]
    assert D(total[1]) == D(sum(f[5] for f in facts if f[0] == 0)) / 100
    assert D(total[2]) == D(sum(f[5] for f in facts if f[0] == 1)) / 100


def test_a_sales_rep_sees_only_their_own_customers(studio):
    studio.give(REP, ["sales", "receivables", "stock"])
    client = studio.act(REP, "sales_rep")
    offered = {r["report"]: r for r in client.get("/r/catalog").json()["reports"]}
    assert offered["sales"]["own_customers"] == 1 and "rep" not in offered["sales"]["groups"]
    for definition in (SALES, ask("sales", "product", ["net_sales"], True), ask("receivables", "customer", ["open_balance"])):
        reply = client.post("/r/run", json=definition)
        assert reply.status_code == 200 and reply.json()["own_customers"] is True
        shown = {k: v for k, v in reply.json().items() if k != "read_at"}  # its microseconds can contain "900"
        assert not any(secret in str(shown) for secret in ("Shop b", "900", "990", "Rum", "120.00", "70.00"))
    assert client.post("/r/run", json=ask("sales", "rep", ["net_sales"], True)).status_code == 403
    studio.db.tables["accounts"][0]["assigned_rep_id"] = MANAGER
    assert client.post("/r/run", json=SALES).json()["rows"] == []


def test_the_company_brand_choice_is_used(studio):
    studio.db.tables["product_brand_overrides"].append({"company_id": C, "item_id": "p2", "brand": "Isla"})
    client = studio.act(OWNER, "owner")
    body = client.post("/r/run", json=ask("sales", "brand", ["net_sales"], True)).json()
    assert body["rows"] == [["Isla", "900.00"], ["Casa", "90.00"]]
    studio.db.fail.add("product_brand_overrides")
    assert client.post("/r/run", json=ask("sales", "brand", ["net_sales"], True)).status_code == 503


def test_profit_counts_only_sales_with_a_known_cost(studio):
    columns = ["product_sales", "sales_with_cost", "cost", "profit", "margin_pct", "lines_without_cost"]
    body = studio.act(OWNER, "owner").post("/r/run", json=ask("profit", "product", columns, True)).json()
    assert body["rows"] == [["Rum", "900.00", None, None, None, None, 1],
                            ["Wine", "90.00", "90.00", "30.00", "60.00", "66.7", 0]]  # 2 sold, 1 back, at 30 each
    assert body["total"] == ["", "990.00", "90.00", "30.00", "60.00", "66.7", 1]
    assert {"code": "lines_without_cost", "count": 1} in body["notes"]


def test_what_is_owed_by_age(studio):
    client = studio.act(OWNER, "owner")
    body = client.post("/r/run", json=ask("receivables", "customer", ["open_balance", "not_due", "days_31_60"])).json()
    assert body["rows"] == [["Shop b", "70.00", "70.00", "0.00"], ["Shop a", "50.00", "0.00", "50.00"]]
    assert body["total"] == ["", "120.00", "70.00", "50.00"]
    bills = client.post("/r/run", json=ask("payables", "supplier", ["open_balance", "no_due_date"])).json()
    assert bills["rows"] == [["Vineyard", "30.00", "30.00"]]


def test_different_currencies_are_never_added_up(studio):
    studio.books.invoices = [*Books.invoices, SimpleNamespace(
        qb_id="3", customer_id="c", customer_name="Shop c", balance=D("5"), due_date=None, currency="EUR")]
    reply = studio.act(OWNER, "owner").post("/r/run", json=ask("receivables", "customer", ["open_balance"]))
    assert reply.status_code == 422 and "currency" in reply.json()["detail"]


def test_stock_reports(studio):
    client = studio.act(OWNER, "owner")
    assert client.post("/r/run", json=ask("stock", "item", ["sku", "on_hand", "reorder_status"])).json()["rows"] == [
        ["Wine", "W1", "10.5", "ok"]]
    moved = client.post("/r/run", json=ask("stock_movement", "item", ["on_hand", "sold_30_days", "days_left", "reorder_status"])).json()
    assert moved["rows"] == [["Rum", "-1", "2", None, "negative"], ["Wine", "10", "2", "150", "reorder"]]
    value = client.post("/r/run", json=ask("stock_value", "supplier", ["stock_value", "items_without_value"])).json()
    assert value["rows"] == [["Vineyard", "45.00", 0], ["(no preferred supplier)", None, 1]]
    assert value["total"] == ["", "45.00", 1]


@pytest.mark.parametrize("bad", [
    ask("sales", "customer", ["net_sales"]), ask("stock", "item", ["on_hand"], True),
    ask("sales", "customer", ["cost"], True), ask("sales", "supplier", ["net_sales"], True),
    ask("stock_value", "brand", ["on_hand"]), ask("sales", "customer", [], True),
    ask("sales", "customer", ["net_sales", "net_sales"], True), {**SALES, "sql": "select 1"},
    {**SALES, "end": (TODAY + timedelta(days=9)).isoformat()}])
def test_impossible_reports_are_refused(studio, bad):
    assert studio.act(OWNER, "owner").post("/r/run", json=bad).status_code == 422
    assert Books.reads == 0


def test_an_unreadable_source_is_an_error_not_a_zero(studio):
    async def broken():
        raise ConnectionError
    studio.books.get_open_invoice_summaries = broken
    assert studio.act(OWNER, "owner").post("/r/run", json=ask("receivables", "customer", ["open_balance"])).status_code == 503


# ── files and saved reports ───────────────────────────────────────────────────

def test_files_hold_the_same_rows_and_cannot_run_formulas(studio):
    studio.books.now = [invoice("1", "a", "1234.50", customer_name="=1+1")]
    studio.books.credits = []
    client = studio.act(OWNER, "owner")
    definition = ask("sales", "customer", ["net_sales", "change"], True)
    studio.books.before = [invoice("9", "z", "2000.00", day=Books.before[0]["date"], customer_name="Old")]

    def file(kind, lang="en"):
        return base64.b64decode(client.post("/r/export", json={"definition": definition, "format": kind, "lang": lang}).json()["content_base64"])
    rows = list(csv.reader(io.StringIO(file("csv", "es").decode("utf-8-sig"))))
    assert rows == [["Cliente", "Ventas", "Cambio"], ["'=1+1", "1234.50", "1234.50"], ["Old", "0.00", "-2000.00"],
                    ["Total", "1234.50", "-765.50"]]
    sheet = load_workbook(io.BytesIO(file("xlsx")))["Report"]
    assert sheet["A2"].value == "=1+1" and sheet["A2"].data_type == "s"
    assert sheet["B2"].value == 1234.5 and sheet["C4"].value == -765.5


def test_pdf_page_escapes_names_and_loads_nothing():
    from app.reporting.exports import pdf_html
    page = pdf_html({"report": "sales", "columns": ["customer", "net_sales"], "rows": [["<img src=x>", "-1234.50"]],
                     "total": None, "notes": [], "read_at": "2026-12-28T10:00:00"}, "<b>Mine</b>", "en")
    assert "<img" not in page and "<b>" not in page and "-1,234.50" in page and "default-src 'none'" in page


def test_saved_reports_are_personal_and_follow_access(studio):
    studio.give(MANAGER, ["sales"])
    client = studio.act(MANAGER, "manager")
    made = client.post("/r/saved", json={"name": "  My  sales ", "definition": SALES})
    ident = made.json()["id"]
    assert made.status_code == 201 and client.get("/r/saved").json()["reports"][0]["name"] == "My sales"
    # Someone else, even the owner, cannot read, change or delete it.
    boss = studio.act(OWNER, "owner")
    assert boss.get("/r/saved").json()["reports"] == []
    ident = "33333333-3333-3333-3333-333333333333"
    studio.db.tables["saved_reports"][0]["id"] = ident
    assert boss.put(f"/r/saved/{ident}", json={"name": "x", "definition": SALES}).status_code == 404
    assert boss.delete(f"/r/saved/{ident}").status_code == 404
    studio.give(MANAGER, [])
    assert studio.act(MANAGER, "manager").get("/r/saved").json()["reports"] == []
    studio.give(MANAGER, ["sales"])
    client = studio.act(MANAGER, "manager")
    assert len(client.get("/r/saved").json()["reports"]) == 1
    assert client.put(f"/r/saved/{ident}", json={"name": "New", "definition": SALES}).status_code == 200
    assert client.delete(f"/r/saved/{ident}").json() == {"deleted": True}


def test_every_choice_has_words_in_both_languages():
    for words in LABELS.values():
        for key, rules in REPORTS.items():
            assert {f"report.{key}", f"about.{key}", *rules.groups, *rules.columns} <= set(words)
    assert LABELS["en"].keys() == LABELS["es"].keys()


def test_reports_are_only_offered_to_known_jobs():
    assert can_have("nobody") == ()
    assert all(can_have(role) for role in ROLE_PERMISSIONS)
    limited = Access("receivables", frozenset({"a"}))
    definition = ReportDefinition(**ask("receivables", "customer", ["open_balance"]))
    assert engine.owed_table(definition, limited, Books.invoices, TODAY)["rows"] == [["Shop a", "50.00"]]
