"""Order entry: emails, files and reps' requests all wait at one desk."""
from __future__ import annotations

import asyncio
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from openpyxl import Workbook, load_workbook

from app.order_entry import collect, mail, read, store

from .test_api import A, B, auth, env  # noqa: F401
from .test_order_match import CUSTOMERS, ITEMS, REP

NOW = datetime(2026, 12, 29, 21, 5, tzinfo=timezone.utc)   # 4:05 PM in New York
URL = "/api/sales-ops/order-entry"


@pytest.fixture
def desk(env):  # noqa: F811
    client, db, adapter = env
    adapter.products, adapter.customers = ITEMS, CUSTOMERS
    db.tables["accounts"] += [{"company_id": A, "qb_customer_id": "a1", "assigned_rep_id": "user-sales_rep"}]
    db.tables["users"] = [{"company_id": A, "id": "user-sales_rep", "full_name": "Sam", "email": "sam@isla.example", "role": "sales_rep", "is_active": True},
                          {"company_id": A, "id": "user-owner", "full_name": "Olive", "email": "olive@isla.example", "role": "owner", "is_active": True}]
    return client, db, adapter


def run(coroutine):
    return asyncio.run(coroutine)


def excel(*lines) -> bytes:
    book = Workbook()
    for line in lines:
        book.active.append(line)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def message(mid, body="", *, sender="abc@example.com", subject="Order", files=()):
    def file(name, data):
        async def load():
            return data
        return mail.File(name, max(len(data), 1), load)
    return mail.Message(mid, sender, "Someone", subject, body, f"t-{mid}", [file(*f) for f in files])


def gather(desk, monkeypatch, messages, ask=None):
    _, db, adapter = desk
    adapter.emails = [{"id": "x"}]

    async def recent(_adapter, since):
        gather.since = since
        return messages
    monkeypatch.setattr(mail, "recent", recent)
    result = run(collect.collect(db, A, adapter, now=NOW, ask=ask))
    return result, [o for o in db.tables.get("order_queue", []) if o["company_id"] == A]


# ── reading ──────────────────────────────────────────────────────────────────

def test_excel_order_is_read_exactly_without_ai():
    data = excel(["Bergen Crown Liquors"], ["Purchase Order: BC-1042"], [], ["Item #", "Description", "Size", "Qty", "Unit Price"],
                 ["CN-GIN", "Cayo Norte Gin", "1L", 3, 114], ["", "Malta Real Can", "12oz", 10, "$18.00"], ["", "Total", "", 13, 522], ["", "Not wanted", "", 0, 5])
    found = run(read.read_file("po.xlsx", data, None))
    assert found["po_number"] == "BC-1042"
    assert [(x["qty"], x["text"], x["sku"], x["unit_price"]) for x in found["lines"]] == [
        ("3", "Cayo Norte Gin 1L", "CN-GIN", "114"), ("10", "Malta Real Can 12oz", "", "18.00")]


@pytest.mark.parametrize("text,number", [
    ("PURCHASE ORDER   No. BC-2210", "BC-2210"), ("PO # 77-A", "77-A"), ("P.O. Number: 1042", "1042"), ("po 55512 attached", "55512"),
    ("please post the order", ""), ("PO" + " " * 30_000 + "!", "")])
def test_purchase_order_numbers(text, number):
    assert read.po_number(text) == number


def test_an_order_on_a_second_sheet_is_never_missed_silently():
    book = load_workbook(io.BytesIO(excel(["SKU", "Qty"], ["MR-C", 6])))
    book.create_sheet("More").append(["CN-GIN", 4])
    out = io.BytesIO()
    book.save(out)
    assert "more than one sheet" in run(read.read_file("po.xlsx", out.getvalue(), None))["incomplete"]
    assert run(read.read_file("po.xlsx", excel(["SKU", "Qty"], ["MR-C", 6]), None))["incomplete"] == ""


def test_csv_and_broken_files():
    assert run(read.read_file("a.csv", b"sku,qty\nMR-C,4\n", None))["lines"][0]["sku"] == "MR-C"
    for name, data in (("a.xlsx", b"not a zip"), ("a.pdf", b"nope"), ("a.exe", b"x"), ("a.jpg", b"x" * 20)):
        with pytest.raises(read.Unreadable):
            run(read.read_file(name, data, None))


def test_ai_reading_drops_numbers_that_are_not_in_the_message():
    async def ask(content):
        assert "BEGIN_UNTRUSTED" in content[0]["text"]
        return json.dumps({"is_order": True, "customer": "Bergen Crown", "lines": [
            {"qty": "2", "text": "malta real can", "unit_price": "18"}, {"qty": "40", "text": "gin"}, {"qty": 5, "text": "rum"}]})
    found = run(read.read_text("Please send 2 malta real can and five rum, gin too", ask))
    assert [(x["qty"], x["unit_price"]) for x in found["lines"]] == [("2", None), ("", None), ("5", None)]


def test_when_the_ai_fails_simple_rules_read_it_and_say_so():
    async def ask(_content):
        raise RuntimeError("down")
    found = run(read.read_text(REP, ask))
    assert [x["qty"] for x in found["lines"]] == ["2", "2", "5"] and found["customer"] == "abc liquors"
    assert "Read without AI" in found["warnings"][0]
    rows = run(read.read_text("Hello,\n\n3 cs MR-C\n4 cs CN-GIN\n\nThank you", None))
    assert [x["qty"] for x in rows["lines"]] == ["3", "4"]


def test_a_photo_is_marked_and_needs_ai():
    async def ask(content):
        assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/jpeg"
        return '{"is_order": true, "customer": "ABC Liquors", "lines": [{"qty": "2", "text": "malta real can"}]}'
    found = run(read.read_file("order.JPG", b"x" * 20_000, ask))
    assert found["lines"][0]["qty"] == "2" and "compare every line" in found["warnings"][0]


def test_an_old_order_quoted_below_a_reply_is_not_read_again():
    assert read.newest_text("2 malta\n\nOn Mon, Dec 1, 2026 at 9:00 AM Sam <s@x.com> wrote:\n> 50 gin") == "2 malta"
    assert "50 gin" in read.newest_text("---------- Forwarded message ---------\nFrom: x\n50 gin")
    assert read.html_text("<style>x</style><table><tr><td>2</td><td>Malta</td></tr></table>").split() == ["2", "Malta"]


# ── gathering ────────────────────────────────────────────────────────────────

def test_emails_from_customers_and_reps_are_gathered_once_and_matched(desk, monkeypatch):
    messages = [
        message("m1", "Please send 2 cs malta real can and 1 cs CN-GIN. Thanks"),
        message("m2", REP, sender="sam@isla.example", subject="hey"),
        message("m3", "Save 20% on 2 office chairs", sender="shop@ads.example", subject="Sale"),
        message("m4", "attached", files=[("po.xlsx", excel(["PO # 77-A"], ["SKU", "Qty"], ["MR-C", 6]))])]
    result, orders = gather(desk, monkeypatch, messages)
    assert result["new"] == 3 and result["matched"] == 3 and result["errors"] == []
    by_ref = {o["source_ref"]: o for o in orders}
    assert set(by_ref) == {"m1", "m2", "m4"}
    assert all(o["status"] == "needs_review" and not o.get("qb_estimate_id") for o in orders)
    rep = by_ref["m2"]
    # The rep's own address is not mistaken for the customer.
    assert rep["assigned_rep_id"] == "user-sales_rep" and rep["account_name"] == "ABC Liquors"
    assert [x["sku"] for x in rep["lines"]] == ["LF-15", "LF-375", "LF-750"] and rep["match_result"]["ready"] is False
    assert by_ref["m4"]["po_number"] == "77-A" and by_ref["m4"]["match_result"]["ready"] is True
    assert gather.since == NOW - timedelta(days=2)
    result, orders = gather(desk, monkeypatch, messages)
    assert result["new"] == 0 and len(orders) == 3 and gather.since == NOW - timedelta(minutes=15)


def test_a_file_that_cannot_be_read_still_reaches_the_desk(desk, monkeypatch):
    _, orders = gather(desk, monkeypatch, [message("m1", "see attached", subject="Purchase order", files=[("po.pdf", b"%PDF-broken")])])
    assert len(orders) == 1 and orders[0]["match_result"]["ready"] is False
    assert any("po.pdf was not read" in w for w in orders[0]["intake_warnings"])


def test_a_file_too_large_to_read_still_reaches_the_desk(desk, monkeypatch):
    big = message("m1", "see attached", subject="Purchase order")
    big.files.append(mail._file([], "po.pdf", mail.MAX_FILE + 1, None))
    _, orders = gather(desk, monkeypatch, [big])
    assert len(orders) == 1 and any("larger than 8 MB" in w for w in orders[0]["intake_warnings"])


def test_every_waiting_order_is_read_not_only_the_first_page(desk, monkeypatch):
    _, db, _ = desk
    monkeypatch.setattr(store, "PAGE", 3)
    db.tables["order_queue"] = [{"id": str(n), "company_id": A, "status": "new", "entry_state": "none"} for n in range(7)]
    assert len(store.open_orders(db, A)) == 7


def test_quickbooks_desktop_orders_match_by_description():
    from app.connectors.qb_desktop import QBDesktopAdapter
    desktop = QBDesktopAdapter.__new__(QBDesktopAdapter)

    async def pages(path, *_a):
        return ([{"id": "9", "name": "ABC Liquors", "fullName": "ABC Liquors", "isActive": True, "email": None,
                  "billingAddress": {"line1": "101-10 Liberty Ave", "city": "Queens", "state": "NY", "postalCode": "11417"}}]
                if path.endswith("customers") else
                [{"id": "4", "name": "LF750", "salesDescription": "La Fuerza Vermouth 12x750ml", "salesPrice": "120.00", "isActive": True}])
    desktop._paginate = pages
    assert run(desktop.get_customer_addresses())[0]["zip"] == "11417"
    item = run(desktop.get_order_catalog())[0]
    assert (item["sku"], item["name"], str(item["price"])) == ("LF750", "La Fuerza Vermouth 12x750ml", "120.00")


def test_a_repeated_purchase_order_is_held(desk, monkeypatch):
    sheet = excel(["PO # 77-A"], ["SKU", "Qty"], ["MR-C", 6])
    _, orders = gather(desk, monkeypatch, [message("m1", "attached", files=[("po.xlsx", sheet)]), message("m2", "again", files=[("po.xlsx", sheet)])])
    # Same second in the fake database: at least one of the two is held.
    held = [o for o in orders if not o["match_result"]["ready"]]
    assert held and "Possible repeat: PO 77-A" in held[0]["match_result"]["problems"][0]


def test_mail_or_quickbooks_down_is_said_and_nothing_is_lost(desk, monkeypatch):
    _, db, adapter = desk
    adapter.fail.add("quickbooks")
    result, orders = gather(desk, monkeypatch, [message("m1", "2 cs malta real can", subject="Purchase order")])
    assert len(orders) == 1 and not orders[0].get("match_result") and "QuickBooks could not be read" in result["errors"][0]
    adapter.fail.clear()

    async def broken(*_a):
        raise ConnectionError()
    before = store.read_settings(db, A)["last_collected_at"]
    monkeypatch.setattr(mail, "recent", broken)
    result = run(collect.collect(db, A, adapter, now=NOW + timedelta(hours=1)))
    assert result["matched"] == 1 and "emails could not be read" in result["errors"][0]
    # The next run starts from the last good one.
    assert store.read_settings(db, A)["last_collected_at"] == before


def test_set_times_follow_the_company_clock_and_run_once():
    company, on = {"timezone": "America/New_York"}, {**store.DEFAULTS, "collect_on": True}
    assert store.due_slot(on, company, NOW) == "2026-12-29 16:00"
    assert store.due_slot({**on, "last_slot": "2026-12-29 16:00"}, company, NOW) is None
    assert store.due_slot({**on, "last_slot": "2026-12-29 13:00"}, company, NOW) == "2026-12-29 16:00"
    assert store.due_slot({**on, "collect_on": False}, company, NOW) is None
    assert store.due_slot(on, company, NOW - timedelta(hours=5)) is None      # 11:05 AM
    assert store.next_time(on, company, NOW).startswith("2026-12-30T13:00")
    assert store.clean_times(["9:30", "16:00", "09:30"]) == ["09:30", "16:00"]
    for bad in (["25:00"], ["4pm"], []):
        with pytest.raises(ValueError):
            store.clean_times(bad)


def test_the_timed_job_starts_each_company_once(monkeypatch):
    from tasks import order_collection as job
    from .fakes import FakeDB
    db = FakeDB({"order_entry_settings": [{"company_id": A, "collect_on": True, "collect_times": ["00:00", "06:00", "12:00", "18:00"], "last_slot": ""},
                                          {"company_id": B, "collect_on": False, "last_slot": ""}],
                 "companies": [{"id": A, "timezone": "UTC"}, {"id": B}]})
    started = []
    monkeypatch.setattr(job, "get_supabase", lambda: db)
    monkeypatch.setattr(job, "automation_paused_for", lambda *a: False)
    monkeypatch.setattr(job.run, "apply_async", lambda args, **_k: started.append(args[0]))
    monkeypatch.setattr(store, "due_slot", lambda s, c, now: None if s["last_slot"] == "slot" else "slot")
    job.dispatch(); job.dispatch()
    assert started == [A]
    import celery_app
    assert celery_app.app.conf.beat_schedule["order-collection"]["task"] == "tasks.order_collection.dispatch"


# ── the desk ─────────────────────────────────────────────────────────────────

def test_rep_sees_what_was_understood_then_sends_it_to_the_desk(desk):
    client, db, _ = desk
    body = {"text": REP, "source_ref": "rep-0000001"}
    seen = client.post(f"{URL}/request", json=body, headers=auth("sales_rep"))
    assert seen.status_code == 200, seen.text
    assert seen.json()["sent"] is False and "101-10 Liberty Ave" in seen.json()["message"]["body"]
    assert not db.tables.get("order_queue")
    picked = {str(x["n"]): {"item_id": x["item_id"], "ok": True, "price": "1"} for x in seen.json()["match"]["lines"]}
    sent = client.post(f"{URL}/request", json={**body, "send": True, "choices": {"lines": picked}}, headers=auth("sales_rep"))
    assert sent.status_code == 200 and sent.json()["sent"] is True
    order = db.tables["order_queue"][0]
    assert order["status"] == "needs_review" and order["check_back"] == "confirmed" and order["assigned_rep_id"] == "user-sales_rep"
    assert order["match_result"]["ready"] is True and order["match_result"]["total"] == "940.00"   # the rep's $1 price is ignored
    again = client.post(f"{URL}/request", json={**body, "send": True}, headers=auth("sales_rep"))
    assert again.json()["duplicate"] is True and len(db.tables["order_queue"]) == 1


def test_a_rep_only_finds_their_own_customers(desk):
    client, *_ = desk
    body = {"text": "bergen crown 2 malta real can", "source_ref": "rep-0000002"}
    seen = client.post(f"{URL}/request", json=body, headers=auth("sales_rep")).json()["match"]["customer"]
    assert seen["status"] == "unclear" and seen["candidates"] == [] and "not one of your accounts" in seen["note"]
    assert client.post(f"{URL}/request", json={**body, "choices": {"customer_id": "b1"}}, headers=auth("sales_rep")).status_code == 403


def test_who_may_do_what(desk):
    client, db, _ = desk
    client.post(f"{URL}/request", json={"text": REP, "source_ref": "rep-0000001", "send": True}, headers=auth("sales_rep"))
    client.post(f"{URL}/request", json={"text": REP, "source_ref": "call-000001", "source": "phone", "send": True}, headers=auth("back_office"))
    oid = db.tables["order_queue"][0]["id"]
    assert len(client.get(URL, headers=auth("back_office")).json()["orders"]) == 2
    mine = client.get(URL, headers=auth("sales_rep")).json()
    assert len(mine["orders"]) == 1 and mine["can_enter"] is False and "settings" not in mine
    for role in ("sales_rep", "warehouse", "viewer"):
        assert client.post(f"{URL}/{oid}/review", json={}, headers=auth(role)).status_code == 403
        assert client.post(f"{URL}/{oid}/by-hand", headers=auth(role)).status_code == 403
        assert client.get(f"{URL}/sheet.xlsx", headers=auth(role)).status_code == 403
        assert client.post(f"{URL}/collect", headers=auth(role)).status_code == 403
    assert client.get(URL, headers=auth("viewer")).status_code == 403
    assert client.post(f"{URL}/{oid}/review", json={}, headers=auth("owner", company=B)).status_code == 404
    settings = {"collect_on": True, "collect_times": ["16:00", "9:15"]}
    assert client.put(f"{URL}/settings", json=settings, headers=auth("back_office")).status_code == 403
    assert client.put(f"{URL}/settings", json={**settings, "collect_times": ["x"]}, headers=auth("owner")).status_code == 422
    assert client.put(f"{URL}/settings", json=settings, headers=auth("owner")).json()["collect_times"] == ["09:15", "16:00"]
    assert client.get(URL, headers=auth("manager")).json()["settings"]["collect_on"] is True


def test_review_settles_questions_then_the_order_leaves_the_list(desk):
    client, db, _ = desk
    text = "abc liquors 2 malta real 3 cayo norte vodka 4 purple rain"
    client.post(f"{URL}/request", json={"text": text, "source_ref": "call-000001", "source": "phone", "send": True}, headers=auth("back_office"))
    oid = db.tables["order_queue"][0]["id"]
    assert client.post(f"{URL}/{oid}/by-hand", headers=auth("back_office")).status_code == 409
    fixed = client.post(f"{URL}/{oid}/review", headers=auth("back_office"), json={
        "customer_id": "a1", "lines": {"0": {"item_id": "10"}, "1": {"item_id": "3", "qty": "6"}, "2": {"remove": True}}, "add": "1 CN-GIN"})
    assert fixed.status_code == 200, fixed.text
    match = fixed.json()["match_result"]
    assert match["ready"] is True and match["total"] == "798.00"       # 2 x 18 + 6 x 108 + 1 x 114
    assert client.post(f"{URL}/{oid}/review", json={"lines": {"9": {"ok": True}}}, headers=auth("back_office")).status_code == 422
    assert client.post(f"{URL}/{oid}/review", json={"lines": {"0": {"qty": "-1"}}}, headers=auth("back_office")).status_code == 422
    done = client.post(f"{URL}/{oid}/by-hand", headers=auth("back_office"))
    assert done.json()["entry_state"] == "by_hand" and done.json()["status"] == "new"
    assert client.get(URL, headers=auth("back_office")).json()["orders"] == []
    assert client.post(f"{URL}/{oid}/review", json={}, headers=auth("back_office")).status_code == 409


def test_changing_a_checked_order_needs_a_new_shipping_check(desk):
    client, db, _ = desk
    client.post(f"{URL}/request", json={"text": "bergen crown 2 malta real can", "source_ref": "call-000001", "source": "phone", "send": True}, headers=auth("back_office"))
    order = db.tables["order_queue"][0]
    order.update(status="checked", check_result={"verdict": "ok"})
    changed = client.post(f"{URL}/{order['id']}/review", json={"lines": {"0": {"qty": "900"}}}, headers=auth("back_office")).json()
    assert changed["status"] == "new" and changed["check_result"] is None
    order = db.tables["order_queue"][0]
    order["status"] = "approved"
    assert client.post(f"{URL}/{order['id']}/review", json={"lines": {"0": {"qty": "1"}}}, headers=auth("back_office")).status_code == 409


def test_an_order_too_long_to_read_is_never_called_complete(desk, monkeypatch):
    client, *_ = desk
    long = excel(["SKU", "Qty"], *[["MR-C", n + 1] for n in range(205)])
    _, orders = gather(desk, monkeypatch, [message("m1", "attached", files=[("po.xlsx", long)])])
    match = orders[0]["match_result"]
    assert len(match["lines"]) == 200 and match["ready"] is False and "more products than can be read" in match["problems"][0]
    ok = client.post(f"{URL}/{orders[0]['id']}/review", json={"complete_ok": True}, headers=auth("back_office")).json()
    assert ok["match_result"]["ready"] is True


def test_changing_the_product_forgets_the_old_price(desk):
    from app.api.sales_ops.order_entry import Choices, merge_choices
    old = {"lines": {"0": {"item_id": "10", "price": "17"}}}
    assert merge_choices(old, Choices(lines={"0": {"item_id": "9"}}), 1)["lines"]["0"] == {"item_id": "9"}
    assert merge_choices(old, Choices(lines={"0": {"item_id": "9", "price": "20"}}), 1)["lines"]["0"]["price"] == "20"
    assert old["lines"]["0"]["price"] == "17"


def test_the_sheet_has_catalog_names_numbers_and_safe_text(desk):
    client, db, _ = desk
    client.post(f"{URL}/request", json={"text": "bergen crown 2 malta real can 1 purple rain", "source_ref": "call-000001", "source": "phone", "send": True},
                headers=auth("back_office"))
    db.tables["order_queue"][0]["po_number"] = "=HYPERLINK(1)"
    r = client.get(f"{URL}/sheet.xlsx", headers=auth("back_office"))
    sheet = load_workbook(io.BytesIO(r.content)).active
    first, second = [[c.value for c in row] for row in sheet.iter_rows(min_row=2)]
    assert first[1] == "Bergen Crown Liquors" and first[3] == "'=HYPERLINK(1)"
    assert first[6:10] == ["malta real can", "Malta Real 24x12oz Can", "MR-C", 2] and first[12] == 18
    assert first[13].startswith("=IF(") and second[7] == "CHECK" and "No product in the catalog" in second[14]


def test_quickbooks_down_changes_nothing(desk):
    client, db, adapter = desk
    adapter.fail.add("quickbooks")
    r = client.post(f"{URL}/request", json={"text": REP, "source_ref": "rep-0000001", "send": True}, headers=auth("sales_rep"))
    assert r.status_code == 503 and not db.tables.get("order_queue")


def test_the_backup_ai_may_read_an_order_picture_but_not_a_screenshot(monkeypatch):
    from app.ai import openai_backup, switchboard
    from types import SimpleNamespace
    monkeypatch.setattr(switchboard, "get_settings", lambda: SimpleNamespace(ai_backup_enabled=True, openai_api_key="k", ai_backup_drill=False))
    monkeypatch.setattr(switchboard, "_resting_until", {})
    source = {"type": "base64", "media_type": "image/png", "data": "QQ=="}
    kwargs = {"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": [{"type": "image", "source": source}]}]}
    assert switchboard._order(kwargs, "read_order") == ["anthropic", "openai"]
    assert switchboard._order(kwargs, "setup_guidance") == ["anthropic"]
    item = openai_backup._input_items(kwargs["messages"])[0]
    assert item["content"] == [{"type": "input_image", "image_url": "data:image/png;base64,QQ=="}]


# ── asking the rep by email ──────────────────────────────────────────────────

@pytest.fixture
def drafts(monkeypatch, desk):
    written = []

    async def process(self, action, payload, company_id, user_id):
        written.append((action, payload))
        desk[1].tables.setdefault("drafts", []).append({"company_id": company_id, "id": f"d{len(written)}", "content": payload})
        return {"draft_id": f"d{len(written)}"}
    monkeypatch.setattr("app.actions.engine.ActionEngine.process", process)
    return written


def from_rep(desk, monkeypatch, *, on=True):
    _, db, _ = desk
    db.tables["order_entry_settings"] = [{"company_id": A, "check_back_emails": on}]
    _, orders = gather(desk, monkeypatch, [message("m1", REP, sender="sam@isla.example")])
    return orders[0]


def answer(desk, monkeypatch, order, words, mid="r1", sender="sam@isla.example", subject="", **more):
    from app.order_entry import check_back
    subject = f"Re: {subject or 'Please confirm this order: ABC Liquors [' + check_back.code_of(order) + ']'}"
    result, orders = gather(desk, monkeypatch, [message(mid, words, sender=sender, subject=subject, **more)])
    return result, next(o for o in orders if o["id"] == order["id"])


def test_the_rep_is_asked_and_yes_settles_it(desk, monkeypatch, drafts):
    order = from_rep(desk, monkeypatch)
    assert order["check_back"] == "asked" and order["match_result"]["ready"] is False
    action, email = drafts[0]
    assert action == "email_reply" and email["to"] == "sam@isla.example" and "101-10 Liberty Ave" in email["body"] and "Reply YES" in email["body"]
    assert "$" not in email["body"]
    quoted = "Yes, thanks\nSam\n\nOn Tue, Dec 29, 2026 at 4:10 PM Lion wrote:\n> 5 x La Fuerza"
    result, order = answer(desk, monkeypatch, order, quoted)
    assert result["answers"] == 1 and order["check_back"] == "confirmed" and order["match_result"]["ready"] is True, order["match_result"]["problems"]
    assert len(drafts) == 1 and len(desk[1].tables["order_queue"]) == 1


@pytest.mark.parametrize("words", ["Yes but make it 3", "yes\nadd 2 malta", "No", "2 la fuerza 1.5 only", "yes no", ""])
def test_any_other_answer_waits_for_a_person(desk, monkeypatch, drafts, words):
    client, *_ = desk
    order = from_rep(desk, monkeypatch)
    _, order = answer(desk, monkeypatch, order, words)
    assert order["check_back"] == "changed" and order["match_result"]["ready"] is False and (words.split("\n")[0] in order["check_back_note"])
    done = client.post(f"{URL}/{order['id']}/review", json={"rep_ok": True, "customer_ok": True, "lines": {str(n): {"ok": True} for n in range(3)}}, headers=auth("back_office"))
    assert done.json()["match_result"]["ready"] is True


def test_only_the_rep_can_answer_and_an_old_answer_counts_once(desk, monkeypatch, drafts):
    client, *_ = desk
    order = from_rep(desk, monkeypatch)
    for sender in ("olive@isla.example", "stranger@example.com"):
        _, order = answer(desk, monkeypatch, order, "yes", mid=sender, sender=sender)
        assert order["check_back"] == "asked"
    _, order = answer(desk, monkeypatch, order, "no, 7", mid="r1")
    again = client.post(f"{URL}/{order['id']}/ask-rep", headers=auth("back_office"))
    assert again.status_code == 200, again.text
    assert len(drafts) == 2
    _, order = answer(desk, monkeypatch, order, "no, 7", mid="r1")                 # the same email, read again
    assert order["check_back"] == "asked"


def test_a_yes_is_only_for_the_order_that_was_asked_about(desk, monkeypatch, drafts):
    client, *_ = desk
    order = from_rep(desk, monkeypatch)
    client.post(f"{URL}/{order['id']}/review", json={"lines": {"0": {"qty": "9"}}}, headers=auth("back_office"))
    _, order = answer(desk, monkeypatch, order, "yes", subject=drafts[0][1]["subject"])
    assert order["check_back"] == "changed" and "ask again" in order["check_back_note"]
    client.post(f"{URL}/{order['id']}/ask-rep", headers=auth("back_office"))
    _, order = answer(desk, monkeypatch, order, "yes", mid="late", subject=drafts[0][1]["subject"])       # to the first email
    assert order["check_back"] == "changed"
    _, order = answer(desk, monkeypatch, order, "yes", mid="r2", subject=drafts[1][1]["subject"])
    assert order["check_back"] == "confirmed"
    changed = client.post(f"{URL}/{order['id']}/review", json={"lines": {"0": {"qty": "4"}}}, headers=auth("back_office")).json()
    assert changed["check_back"] == "changed" and "changed after" in changed["check_back_note"] and changed["match_result"]["ready"] is False
    fine = client.post(f"{URL}/{order['id']}/review", json={"rep_ok": True}, headers=auth("back_office")).json()
    assert fine["match_result"]["ready"] is True


def test_a_yes_with_a_photo_is_read_by_a_person_but_a_logo_is_not(desk, monkeypatch, drafts):
    order = from_rep(desk, monkeypatch)
    _, order = answer(desk, monkeypatch, order, "yes", files=[("order.jpg", b"x" * 60_000)])
    assert order["check_back"] == "changed" and "open it in your mailbox" in order["check_back_note"]
    _, order = answer(desk, monkeypatch, order, "yes", mid="r2", files=[("logo.png", b"x" * 900)])
    assert order["check_back"] == "confirmed"


def test_a_correction_holds_the_order_even_when_quickbooks_is_down(desk, monkeypatch, drafts):
    client, _, adapter = desk
    order = from_rep(desk, monkeypatch)
    _, order = answer(desk, monkeypatch, order, "yes")
    assert order["match_result"]["ready"] is True

    async def down():
        raise RuntimeError("down")
    monkeypatch.setattr(adapter, "get_order_catalog", down)
    _, order = answer(desk, monkeypatch, order, "wait, make it 3", mid="r2")
    assert order["match_result"]["ready"] is False
    assert client.post(f"{URL}/{order['id']}/by-hand", headers=auth("back_office")).status_code == 409


def test_a_yes_to_an_edited_email_is_read_by_a_person(desk, monkeypatch, drafts):
    order = from_rep(desk, monkeypatch)
    drafts[0][1]["body"] = drafts[0][1]["body"].replace("2 x", "3 x", 1)          # changed while approving
    _, order = answer(desk, monkeypatch, order, "yes")
    assert order["check_back"] == "changed" and "edited before it was sent" in order["check_back_note"]


def test_a_question_that_could_not_be_written_is_tried_again(desk, monkeypatch, drafts):
    from app.actions.engine import ActionEngine
    works = ActionEngine.process

    async def broken(self, *_a):
        raise RuntimeError("paused")
    monkeypatch.setattr(ActionEngine, "process", broken)
    assert from_rep(desk, monkeypatch)["check_back"] == "none"
    assert "tried again" in store.read_settings(desk[1], A)["last_error"]
    monkeypatch.setattr(ActionEngine, "process", works)
    _, orders = gather(desk, monkeypatch, [])
    assert orders[0]["check_back"] == "asked" and len(drafts) == 1


def test_a_rep_never_sees_another_reps_customer(desk, monkeypatch, drafts):
    desk[1].tables["accounts"] = [{"company_id": A, "id": "x1", "qb_customer_id": "a1", "assigned_rep_id": "someone-else"}]
    from_rep(desk, monkeypatch)
    email = drafts[0][1]
    assert "Liberty Ave" not in email["body"] and "not one of your accounts" in email["body"] and "abc liquors" in email["body"]


def test_nobody_is_asked_when_it_is_off_and_a_failed_draft_changes_nothing(desk, monkeypatch, drafts):
    client, *_ = desk
    order = from_rep(desk, monkeypatch, on=False)
    assert order["check_back"] == "none" and drafts == []
    assert client.post(f"{URL}/{order['id']}/ask-rep", headers=auth("sales_rep")).status_code == 403
    assert client.post(f"{URL}/{order['id']}/ask-rep", headers=auth("owner", company=B)).status_code == 404

    async def broken(self, *_a):
        raise RuntimeError("paused")
    monkeypatch.setattr("app.actions.engine.ActionEngine.process", broken)
    before = dict(order["match_result"])
    assert client.post(f"{URL}/{order['id']}/ask-rep", headers=auth("back_office")).status_code == 409
    now = desk[1].tables["order_queue"][0]
    assert now["check_back"] == "none" and now["match_result"] == before
