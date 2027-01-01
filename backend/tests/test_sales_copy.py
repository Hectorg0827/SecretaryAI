"""The first download of the saved sales copy: same sales as QuickBooks, all or nothing, off by default."""
import asyncio
import json
import re
from contextlib import nullcontext
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

import tasks.sales_copy as task
from app import sales_copy
from app.connectors.qb_online import BILL_BACK_MARK, QBOnlineAdapter
from app.intelligence.net_sales import detailed_sales, sales_documents

TODAY = date(2027, 1, 1)
A, B = "tenant-a", "tenant-b"


def line(item, qty, amount, **more):
    return {"Id": f"{item}-{amount}", "DetailType": "SalesItemLineDetail", "Amount": amount, "Description": "call Ana 555-0100",
            "SalesItemLineDetail": {"ItemRef": {"value": item, "name": f"Beer {item}"}, "Qty": qty, "UnitPrice": 1}, **more}


def doc(n, day, total, *lines, **more):
    return {"Id": str(n), "DocNumber": f"N{n}", "TxnDate": day, "TotalAmt": total, "CustomerRef": {"value": "c1", "name": "Bayside"},
            "CurrencyRef": {"value": "USD"}, "BillEmail": {"Address": "ana@bayside.example"}, "BillAddr": {"Line1": "1 Main St"},
            "CustomField": [{"Name": "Sales Rep", "StringValue": "Sam"}], "Line": list(lines), **more}


def books():
    return {
        "Invoice": [
            doc(1, "2019-05-01", 70, line("5", 1, 70), Balance=70, DueDate="2019-06-01"),            # very old, unpaid
            doc(2, "2019-05-02", 80, line("5", 1, 80), Balance=0),                                   # very old, paid
            doc(3, "2025-01-01", 100.1, line("5", 2, 100.1), Balance=0),                             # first day kept
            doc(4, "2024-12-31", 60, line("5", 1, 60), Balance=0),                                   # one day too old
            doc(5, "2026-12-31", 108.88, line("5", 3, 90.1), line("6", None, 9.9), Balance=20.2, DueDate="2027-01-30",
                TxnTaxDetail={"TotalTax": 8.88}, PrivateNote="owner is ill"),
            doc(6, "2026-06-10", 0, Balance=0, PrivateNote="Voided - wrong store"),
            doc(7, "2026-06-11", 40, line("5", 1, 40), Balance=40, PrivateNote=f"{BILL_BACK_MARK} 7"),
            doc(8, "2027-02-01", 55, line("5", 1, 55), Balance=55),                                  # dated ahead
            doc(9, "2026-07-01", 30, {"DetailType": "Mystery", "Amount": 30}, Balance=0),             # lines cannot be read
        ],
        "SalesReceipt": [doc(1, "2026-08-05", 25.5, line("6", 1, 25.5))],     # same number as an invoice
        "CreditMemo": [doc(20, "2026-08-06", 10, line("5", 1, 10))],
        "RefundReceipt": [doc(21, "2026-08-07", 5, line("5", 1, 5))],
        "Payment": [{"Id": "90", "TxnDate": "2026-12-31", "TotalAmt": 88.68, "CustomerRef": {"value": "c1"}, "PaymentRefNum": "check 77",
                     "Line": [{"Amount": 88.68, "LinkedTxn": [{"TxnId": "5", "TxnType": "Invoice"}, {"TxnId": "3", "TxnType": "JournalEntry"}]}]}],
    }


class Books(QBOnlineAdapter):
    def __init__(self, data=None, before=None):
        self._realm_id, self._recent, self.data, self.before, self.asked = "111", None, data or books(), before, []

    async def _read_pages(self, entity, where="", *, record_limit=None):
        self.asked.append((entity, where))
        if self.before:
            self.before(len(self.asked))
        rows = self.data[entity]
        for field, sign, value in re.findall(r"(\w+) (>=|<=|<|>) '([^']+)'", where):
            test = {">=": lambda x, y: x >= y, "<=": lambda x, y: x <= y, "<": lambda x, y: x < y, ">": lambda x, y: x > y}[sign]
            rows = [r for r in rows if (test(Decimal(str(r[field])), Decimal(value)) if field == "Balance" else test(r[field], value))]
        return rows


class DB:
    """The three tables with the two rules that matter: unique keys, and no row without its sales_copy row."""
    def __init__(self, lose=0):
        self.tables, self.lose = {"sales_copy": [], "sales_copy_documents": [], "sales_copy_payments": []}, lose

    def table(self, name):
        return Query(self, name)


class Query:
    def __init__(self, db, name):
        self.db, self.name, self.op, self.where, self.rows = db, name, "select", {}, None

    def select(self, *_, **__): return self
    def limit(self, _): return self
    def insert(self, row): self.op, self.rows = "insert", [row]; return self
    def update(self, row): self.op, self.rows = "update", row; return self
    def delete(self): self.op = "delete"; return self
    def eq(self, k, v): self.where[k] = v; return self

    def upsert(self, rows, on_conflict):
        self.op, self.rows, self.keys = "upsert", json.loads(json.dumps(rows)), on_conflict.split(",")
        return self

    def execute(self):
        table = self.db.tables[self.name]
        hit = [r for r in table if all(r.get(k) == v for k, v in self.where.items())]
        if self.op == "insert":
            table.append({"covers_from": None, "read_at": None, **self.rows[0]})
        elif self.op == "update":
            [r.update(self.rows) for r in hit]
        elif self.op == "delete":
            for name, rows in self.db.tables.items():
                rows[:] = [r for r in rows if not any(r["company_id"] == h["company_id"] for h in hit)]
        elif self.op == "upsert":
            for row in self.rows:
                if not any(s["company_id"] == row["company_id"] and s["realm_id"] == row["realm_id"] for s in self.db.tables["sales_copy"]):
                    raise RuntimeError("foreign key violation")
                table[:] = [r for r in table if any(r[k] != row[k] for k in self.keys)] + [row]
            if self.db.lose:
                table.pop()
        return SimpleNamespace(data=[dict(r) for r in hit], count=len(hit))


def fill(db, qb, company=A, **kw):
    return asyncio.run(sales_copy.fill(db, company, qb, TODAY, **kw))


def documents(db, *kinds):
    """The rows as the live pages know them."""
    def num(x): return None if x is None else Decimal(x)
    return [{**r, "id": r["qb_id"], "total": num(r["total"]), "tax": num(r["tax"]), "exchange_rate": num(r["exchange_rate"]),
             "line_items": [{**x, "quantity": num(x["quantity"]), "amount": num(x["amount"])} for x in r["lines"]]}
            for r in db.tables["sales_copy_documents"] if r["kind"] in kinds and not r["bill_back"]]


def test_the_copy_holds_25_months_and_every_unpaid_invoice():
    db, qb = DB(), Books()
    result = fill(db, qb)
    assert {r["qb_id"] for r in db.tables["sales_copy_documents"] if r["kind"] == "invoice"} == {"1", "3", "5", "6", "7", "8", "9"}
    assert result == {"status": "filled", "documents": 10, "payments": 1, "unreadable_lines": 1, "quickbooks_reads": 126}
    state = db.tables["sales_copy"][0]
    assert state["covers_from"] == "2025-01-01" and state["read_at"] < "2099"
    assert len({where for _, where in qb.asked if "Balance" not in where}) == 25


def test_sales_from_the_copy_are_the_sales_quickbooks_gives():
    data = books()
    data["Invoice"].pop()  # the unreadable one has its own test
    db, qb = DB(), Books(data)
    fill(db, qb)

    async def live():
        period = (date(2025, 1, 1), date(2027, 12, 31))
        return (await qb.get_invoices(*period), await qb.get_sales_receipts_read_only(*period), await qb.get_sales_credits_read_only(*period))
    live = asyncio.run(live())
    for row in [*live[0], *live[1], *live[2]]:  # not saved, and no sales total uses them
        for sold in row["line_items"] if isinstance(row, dict) else row.line_items:
            [sold.pop(left_out, None) for left_out in ("line_id", "description", "unit_price")]
    copy = (documents(db, "invoice"), documents(db, "receipt"), documents(db, "credit", "refund"))
    copy[0][:] = [r for r in copy[0] if r["txn_date"] >= "2025"]
    for count in (sales_documents, detailed_sales):
        assert sorted(map(repr, count(*copy))) == sorted(map(repr, count(*live)))
    assert sum(d.amount for d in sales_documents(*copy)) == Decimal("265.60")  # 100.10 + 100.00 + 55 + 25.50 - 10 - 5


def test_money_stays_exact_and_private_details_are_left_out():
    db = DB()
    fill(db, Books())
    row = next(r for r in db.tables["sales_copy_documents"] if r["qb_id"] == "5" and r["kind"] == "invoice")
    assert (row["total"], row["balance"], row["tax"], row["sales_rep"]) == ("108.88", "20.2", "8.88", "Sam")
    assert row["lines"] == [{"item_id": "5", "name": "Beer 5", "quantity": "3", "amount": "90.1"},
                            {"item_id": "6", "name": "Beer 6", "quantity": None, "amount": "9.9"}]
    assert db.tables["sales_copy_payments"] == [{"company_id": A, "realm_id": "111", "qb_id": "90", "customer_id": "c1",
                                                 "paid_date": "2026-12-31", "amount": "88.68", "invoice_ids": ["5"]}]
    assert not re.search("555-0100|ana@|Main St|is ill|check 77|wrong store", json.dumps(db.tables))


def test_lines_that_cannot_be_read_are_marked_and_the_total_is_kept():
    db = DB()
    fill(db, Books())
    row = next(r for r in db.tables["sales_copy_documents"] if r["qb_id"] == "9")
    assert row["total"] == "30" and row["lines"] == sales_copy.UNREADABLE


def test_a_finished_copy_is_not_downloaded_again_and_an_unfinished_one_starts_over():
    db, qb = DB(), Books()
    db.tables["sales_copy"].append({"company_id": A, "realm_id": "111", "covers_from": None})
    db.tables["sales_copy_documents"].append({"company_id": A, "realm_id": "111", "kind": "invoice", "qb_id": "deleted-since"})
    assert fill(db, qb)["status"] == "filled"
    assert "deleted-since" not in {r["qb_id"] for r in db.tables["sales_copy_documents"]}
    asked = len(qb.asked)
    assert fill(db, qb) == {"status": "already"} and len(qb.asked) == asked


@pytest.mark.parametrize("trouble", ["bad total", "missing rows", "disconnected", "disconnected at the end"])
def test_a_download_that_cannot_finish_leaves_nothing_and_no_other_company_is_touched(trouble):
    data, db = books(), DB()
    fill(db, Books(), company=B)
    others = json.dumps(db.tables)
    if trouble == "bad total":
        data["SalesReceipt"][0]["TotalAmt"] = None
    if trouble == "missing rows":
        db.lose = 1

    def disconnect(n):
        if trouble.startswith("disconnected") and n == (126 if "end" in trouble else 60):
            for rows in db.tables.values():
                rows[:] = [r for r in rows if r["company_id"] != A]
            if "end" in trouble:
                data["Invoice"][0]["Balance"] = 0
    with pytest.raises(Exception):
        fill(db, Books(data, before=disconnect))
    assert json.dumps(db.tables) == others


def test_a_busy_quickbooks_is_asked_again_and_a_refusal_is_not():
    def answer(status, times):
        def before(n):
            if n <= times:
                raise httpx.HTTPStatusError("x", request=httpx.Request("GET", "https://q"), response=httpx.Response(status))
        return before
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
    assert fill(DB(), Books(before=answer(429, 2)), sleep=sleep)["status"] == "filled" and waits == [60, 60]
    for status, tries in ((503, 4), (403, 1)):
        qb = Books(before=answer(status, 99))
        with pytest.raises(httpx.HTTPStatusError):
            fill(DB(), qb, sleep=sleep)
        assert len(qb.asked) == tries


@pytest.mark.parametrize("today,first", [(date(2027, 1, 1), date(2025, 1, 1)), (date(2026, 12, 31), date(2024, 12, 1)), (date(2028, 2, 29), date(2026, 2, 1))])
def test_first_day(today, first):
    assert sales_copy.first_day(today) == first
    assert len(sales_copy.month_filters(first, today)) == 25


COMPANIES = [{"id": A, "qb_type": "online", "qbo_realm_id": "111"}, {"id": B, "qb_type": "online", "qbo_realm_id": "111"},
             {"id": "desktop", "qb_type": "desktop", "qbo_realm_id": None}]


def run(monkeypatch, chosen, adapter=lambda c: SimpleNamespace(_qb=Books()), paused=False):
    db = DB()
    monkeypatch.setattr(task, "get_settings", lambda: SimpleNamespace(sales_copy_company_ids=chosen))
    monkeypatch.setattr(task, "get_supabase", lambda: db)
    monkeypatch.setattr(task, "get_active_companies", lambda _db: COMPANIES)
    monkeypatch.setattr(task, "automation_paused_for", lambda *_: paused)
    monkeypatch.setattr(task, "build_adapter", adapter)
    monkeypatch.setattr(task, "task_lock", lambda *_, **__: nullcontext(True), raising=False)
    return task.fill_all(), db


def test_nothing_runs_until_a_company_is_named(monkeypatch):
    from app.config import Settings
    assert Settings.model_fields["sales_copy_company_ids"].default == ""
    result, db = run(monkeypatch, "", adapter=lambda c: pytest.fail("QuickBooks was opened"))
    assert result == {} and not db.tables["sales_copy"]


def test_only_the_named_company_is_copied(monkeypatch):
    result, db = run(monkeypatch, f" {A} ,desktop")
    assert list(result) == [A] and {r["company_id"] for r in db.tables["sales_copy_documents"]} == {A}
    assert run(monkeypatch, A, paused=True)[0] == {}


def test_a_failure_never_logs_what_quickbooks_said(monkeypatch, caplog):
    def adapter(_company):
        raise RuntimeError("Bayside owes 5")
    assert run(monkeypatch, A, adapter=adapter)[0] == {A: {"status": "failed"}}
    assert "Bayside" not in caplog.text and "RuntimeError" in caplog.text


def test_it_runs_at_night_in_new_york():
    import celery_app
    entry = celery_app.app.conf.beat_schedule["sales-copy-fill"]
    assert entry["task"] == "tasks.sales_copy.fill_all" == task.fill_all.name
    assert entry["schedule"].hour == {7}
