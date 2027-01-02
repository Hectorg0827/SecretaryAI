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


# ── orders chosen from the lists ─────────────────────────────────────────────

def _sold(ref, day, customer, *lines):
    return {"qb_id": ref, "date": day, "customer_id": customer, "status": "paid", "sales_rep": "Nobody",
            "line_items": [{"item_id": i, "quantity": q, "amount": "50", "unit_price": "10"} for i, q in lines]}


def test_picking_a_customer_shows_what_they_bought_without_prices(desk):
    client, _, adapter = desk
    today = datetime.now(timezone.utc).date()
    adapter.invoices = [_sold("7", today - timedelta(days=40), "a1", ("0", 3), ("2", 5)), _sold("9", today - timedelta(days=9), "a1", ("2", 2), ("2", 1), ("gone", 4)),
                        _sold("8", today - timedelta(days=3), "a2", ("5", 90)), {**_sold("10", today - timedelta(days=1), "a1", ("4", 70)), "status": "void"}]
    got = client.get(f"{URL}/customers/a1", headers=auth("sales_rep"))
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["customer"]["address"] == "101-10 Liberty Ave, Queens, NY, 11417" and body["customer"]["email"] == "abc@example.com"
    # Most often bought first, with the latest quantity. A product no longer sold is not offered.
    assert [(p["item_id"], p["sku"], p["last_qty"], p["times"]) for p in body["products"]] == [("2", "LF-750", "3", 2), ("0", "LF-15", "3", 1)]
    assert body["last_order"] == {"day": (today - timedelta(days=9)).isoformat(), "lines": [{"item_id": "2", "qty": "3"}]}
    assert not any(word in got.text for word in ("price", "amount", "cost"))
    assert client.get(f"{URL}/customers/b1", headers=auth("sales_rep")).status_code == 403
    assert client.get(f"{URL}/customers/b1", headers=auth("back_office")).status_code == 200
    assert client.get(f"{URL}/customers/a1", headers=auth("warehouse")).status_code == 403
    adapter.fail = {"sales"}
    assert client.get(f"{URL}/customers/a1", headers=auth("sales_rep")).json()["products"] is None   # not "never bought anything"


def test_order_products_include_those_without_an_item_number(desk):
    client, _, adapter = desk
    adapter.products = [*ITEMS, {"id": "99", "name": "New Rum 12x1L", "sku": "", "price": "9"}, {"id": "98", "name": "Old Rum", "sku": "OLD", "active": False}]
    got = client.get(f"{URL}/products", headers=auth("sales_rep"))
    found = {i["id"]: i for i in got.json()["items"]}
    assert found["99"]["sku"] == "" and "98" not in found and "price" not in got.text
    assert client.get(f"{URL}/products", headers=auth("viewer")).status_code == 403


def test_a_picked_order_reaches_the_desk_exactly_as_chosen(desk):
    client, db, _ = desk
    body = {"customer_id": "a1", "items": [{"item_id": "1", "qty": "2"}, {"item_id": "2", "qty": "5"}], "note": "Deliver after 3",
            "source_ref": "rep-0000009", "requested_date": "2027-01-08", "send": True}
    sent = client.post(f"{URL}/request", json=body, headers=auth("sales_rep"))
    assert sent.status_code == 200 and sent.json()["sent"] is True, sent.text
    order = db.tables["order_queue"][0]
    match = order["match_result"]
    assert match["ready"] is True and match["customer"]["customer_id"] == "a1" and match["customer"]["email"] == "abc@example.com"
    assert [(x["item_id"], x["sku"], x["qty"], x["status"]) for x in match["lines"]] == [("1", "LF-375", "2", "matched"), ("2", "LF-750", "5", "matched")]
    assert order["notes"] == "Deliver after 3" and order["assigned_rep_id"] == "user-sales_rep" and order["check_back"] == "confirmed"
    assert client.post(f"{URL}/request", json=body, headers=auth("sales_rep")).json()["duplicate"] is True
    changed = client.post(f"{URL}/request", json={**body, "note": "Deliver after 5"}, headers=auth("sales_rep"))
    assert changed.status_code == 409 and "already received" in changed.text       # never dropped in silence
    assert len(db.tables["order_queue"]) == 1
    mine = client.get(URL, headers=auth("sales_rep"))
    for text in (sent.text, mine.text):
        assert "120.00" not in text and '"price"' not in text and '"unit_price":"' not in text and "total" not in text
    book = load_workbook(io.BytesIO(client.get(f"{URL}/sheet.xlsx", headers=auth("back_office")).content)).active
    assert book["O2"].value == "Note: Deliver after 3"


def test_a_picked_order_is_checked(desk):
    client, db, _ = desk
    good = {"customer_id": "a1", "items": [{"item_id": "1", "qty": "2"}], "source_ref": "rep-0000010", "send": True}

    def sent(role="sales_rep", **over):
        return client.post(f"{URL}/request", json={**good, **over}, headers=auth(role)).status_code
    assert sent(customer_id="b1") == 403                                        # not their account
    assert sent("back_office", customer_id="zz") == 422                         # not in QuickBooks
    assert sent(items=[{"item_id": "zz", "qty": "2"}]) == 422
    assert sent(items=[{"item_id": "1", "qty": "0"}]) == 422
    assert sent(items=[{"item_id": "1", "qty": "1"}, {"item_id": "1", "qty": "2"}]) == 422
    assert sent(customer_id=None) == 422
    assert sent(choices={"lines": {"0": {"price": "1"}}}) == 422                # prices are for order entry
    assert not db.tables.get("order_queue")


def test_the_desk_adds_a_product_and_changes_the_customer_from_the_lists(desk):
    client, db, _ = desk
    client.post(f"{URL}/request", json={"text": "bergen crown 2 malta real can", "source_ref": "call-000001", "source": "phone", "send": True}, headers=auth("back_office"))
    oid = db.tables["order_queue"][0]["id"]
    got = client.post(f"{URL}/{oid}/review", json={"add_item": {"item_id": "5", "qty": "3"}, "lines": {"0": {"price": "11"}}}, headers=auth("back_office"))
    assert got.status_code == 200, got.text
    assert [(x["sku"], x["qty"], x["price"]) for x in got.json()["match_result"]["lines"]] == [("MR-C", "2", "11.00"), ("CN-GIN", "3", "114.00")]
    got = client.post(f"{URL}/{oid}/review", json={"customer_id": "a1"}, headers=auth("back_office")).json()
    assert got["match_result"]["customer"]["name"] == "ABC Liquors"
    assert got["match_result"]["lines"][0]["price"] == "18.00"                  # the price agreed for Bergen Crown stays there
    assert client.post(f"{URL}/{oid}/review", json={"add_item": {"item_id": "zz", "qty": "3"}}, headers=auth("back_office")).status_code == 422
    assert client.get(URL, headers=auth("back_office")).json()["orders"][0]["customer_rep"] == "Sam"


def test_quickbooks_is_asked_for_one_customer_only():
    from app.connectors.qb_online import QBOnlineAdapter
    asked = []

    async def query(entity, where="", **_k):
        asked.append((entity, where))
        return []
    online = QBOnlineAdapter.__new__(QBOnlineAdapter)
    online._query_all = query
    day = NOW.date()
    assert run(online.get_customer_invoices("12", day, day)) == []
    assert asked == [("Invoice", "CustomerRef = '12' AND TxnDate >= '2026-12-29' AND TxnDate <= '2026-12-29'")]
    assert run(online.get_customer_invoices("1' OR '1'='1", day, day)) == [] and len(asked) == 1


def test_a_rep_cannot_send_for_a_customer_that_is_not_theirs_even_in_words(desk, monkeypatch):
    client, db, _ = desk
    body = {"text": "bergen crown 2 malta real can", "source_ref": "rep-0000002", "send": True}
    assert client.post(f"{URL}/request", json=body, headers=auth("sales_rep")).status_code == 403
    # Given to another rep while QuickBooks was being read.
    from app.api.sales_ops import order_entry as page
    for send in (lambda: client.get(f"{URL}/customers/a1", headers=auth("sales_rep")),
                 lambda: client.post(f"{URL}/request", json={"customer_id": "a1", "items": [{"item_id": "1", "qty": "2"}], "source_ref": "rep-0000011", "send": True}, headers=auth("sales_rep"))):
        answers = iter([True, False])
        monkeypatch.setattr(page, "rep_owns_account", lambda *_a: next(answers))
        assert send().status_code == 403
    assert not db.tables.get("order_queue")


def test_a_correction_made_meanwhile_is_not_written_over(desk):
    client, db, adapter = desk
    client.post(f"{URL}/request", json={"text": REP, "source_ref": "call-000001", "source": "phone", "send": True}, headers=auth("back_office"))
    order = db.tables["order_queue"][0]
    order["updated_at"] = "2027-01-01T10:00:00+00:00"
    stale = dict(order)
    order["updated_at"] = "2027-01-01T10:00:05+00:00"
    books = run(collect.Books.load(db, A, adapter))
    with pytest.raises(RuntimeError):
        collect.rematch(db, A, stale, books, recent=[])
