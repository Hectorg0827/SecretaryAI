"""Lola checks individual invoices, and runs her lookups side by side."""
import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.ai import secretary
from test_lola_sales_lookup import Books, TODAY, ask, fixed_today, runtime, sale  # noqa: F401

# QuickBooks list prices for the made-up products of the shared fixture.
LIST = {"1": 200, "2": 25, "3": 12.5}
START = date(2026, 9, 2)


def books(invoices, prices=LIST):
    found = Books(Invoice=invoices)
    for item in found.rows["Item"]:
        item["UnitPrice"] = prices.get(item["Id"])
    return found


def day(n):
    return (START + timedelta(days=n)).isoformat()


async def check(invoices, name, prices=LIST, **params):
    found = await ask(runtime(books(invoices, prices)), "check_invoices", checks=[name], **params)
    return found[name]


@pytest.mark.asyncio
async def test_invoices_without_a_rep():
    rows = [sale("1", day(1), "A", [("1", 1, 200)]), sale("2", day(2), "A", [("1", 1, 200)], rep="")]
    found = await check(rows, "no_sales_rep")
    assert [i["invoice"] for i in found["items"]] == ["2"] and found["total"] == "200.00"
    assert "not_checked" in await check(rows[1:], "no_sales_rep")  # names unreadable is not "all missing"


@pytest.mark.asyncio
async def test_the_same_invoice_twice_but_not_a_standing_order():
    line = [("1", 2, 200), ("2", 5, 25)]
    found = await check([
        sale("10", day(1), "A", line), sale("11", day(1), "A", line[::-1]),   # same content, other order
        sale("12", day(8), "A", line),                                        # a week later: a normal repeat
        sale("13", day(1), "B", line),                                        # another customer
        sale("14", day(2), "A", [("1", 1, 200)])], "possible_duplicates")
    assert [[i["invoice"] for i in pair["invoices"]] for pair in found["items"]] == [["10", "11"]]


@pytest.mark.asyncio
async def test_paid_short_is_not_part_paid_or_unpaid():
    def owing(number, customer, balance):
        return {**sale(number, day(1), customer, [("1", 1, 200)]), "Balance": balance}
    found = await check([owing("1", "Short", 14), owing("2", "Short", 14), owing("3", "Halves", 100),
                         owing("4", "Unpaid", 200), owing("5", "Paid", 0)], "paid_short")
    assert [(c["customer"], c["invoices_short"], c["left_unpaid"], c["average_short_pct"]) for c in found["items"]] == [
        ("Short", 2, "28.00", "7.0")]


@pytest.mark.asyncio
async def test_only_prices_others_did_not_get_are_reported():
    rows = [sale(f"c{n}", day(n), f"Case {n}", [("1", 25, 184)]) for n in range(6)]       # 8% off from 25 cases
    rows += [sale(f"p{n}", day(n), f"Promo {n}", [("2", 3, 20)]) for n in range(4)]       # a promotion for all
    rows += [sale("big", day(9), "Big order", [("2", 30, 23)]),                           # the same 8%, other product
             sale("tiny", day(9), "Tiny order", [("1", 2, 184)]),                         # 8% on two cases
             sale("friend", day(9), "Friend", [("1", 4, 170)], rep="Nick"),               # 15%, nobody else
             sale("full", day(9), "Full price", [("1", 4, 200)])]
    found = await check(rows, "below_list_price")
    assert {i["customer"]: i["below_list_by"] for i in found["items"]} == {"Friend": "120.00", "Tiny order": "32.00"}
    assert found["items"][0]["sales_reps"] == ["Nick"]
    assert "not_checked" in await check(rows, "below_list_price", prices={})
    old = await check(rows, "below_list_price", start_date="2025-01-01", end_date="2025-12-31")
    assert "not_checked" in old


@pytest.mark.asyncio
async def test_an_expired_promotion_does_not_excuse_a_later_price():
    rows = [sale(f"p{n}", day(n - 30), f"Promo {n}", [("1", 4, 170)]) for n in range(6)]
    rows.append(sale("late", TODAY.isoformat(), "Late", [("2", 4, 21.25)]))  # the same 15%, four months later
    found = await check(rows, "below_list_price")
    assert [i["customer"] for i in found["items"]] == ["Late"]


@pytest.mark.asyncio
async def test_bulk_buyers_do_not_excuse_the_same_discount_on_small_orders():
    rows = [sale(f"b{n}", day(n), f"Bulk {n}", [("1", 100, 170)]) for n in range(6)]
    rows += [sale(f"s{n}", day(n), f"Small {n}", [("1", 1, 170)]) for n in range(2)]
    assert {i["customer"] for i in (await check(rows, "below_list_price"))["items"]} == {"Small 0", "Small 1"}


@pytest.mark.asyncio
async def test_a_distributor_keeps_its_price_level_on_a_small_order():
    rows = [sale(f"d{n}", day(n), f"Distributor {n}", [("1", 100, 168), ("2", 100, 21), ("3", 100, 10.5)])
            for n in range(6)]
    rows += [sale("small", day(9), "Distributor 0", [("2", 5, 21)]), sale("shop", day(9), "Shop", [("2", 5, 21)])]
    assert [i["customer"] for i in (await check(rows, "below_list_price"))["items"]] == ["Shop"]


def test_equal_numbers_written_differently_are_still_duplicates():
    from decimal import Decimal as D
    from app.intelligence.invoice_checks import possible_duplicates
    def invoice(number, qty, amount):
        return SimpleNamespace(number=number, qb_id=number, customer_id="1", customer_name="A", date=START,
                               total=D("200"), balance=D("0"),
                               line_items=[{"item_id": "1", "quantity": qty, "amount": amount}])
    assert possible_duplicates([invoice("1", D("2"), D("200")), invoice("2", D("2.0"), D("200.00"))], 5)["count"] == 1
    assert possible_duplicates([invoice("1", D("2"), D("200")), invoice("2", None, D("200"))], 5)["count"] == 0


@pytest.mark.asyncio
async def test_a_quantity_far_above_what_the_customer_buys():
    usual = [sale(f"u{n}", day(n), "Store", [("1", 4, 200)]) for n in range(5)]
    warehouse = [sale(f"w{n}", day(n), "Warehouse", [("1", 50, 200)]) for n in range(5)]
    found = await check(usual + warehouse + [
        sale("typo", day(30), "Store", [("1", 60, 200)]), sale("ok", day(30), "Warehouse", [("1", 60, 200)]),
        sale("new", day(30), "New customer", [("1", 60, 200)])], "unusual_quantity")
    assert [(i["invoice"], i["usual_cases"]) for i in found["items"]] == [("typo", "4")]


@pytest.mark.asyncio
async def test_all_checks_run_by_default_and_unknown_ones_are_explained():
    rt = runtime(books([sale("1", day(1), "A", [("1", 1, 200)])]))
    found = await ask(rt, "check_invoices")
    assert {"no_sales_rep", "possible_duplicates", "paid_short", "below_list_price", "unusual_quantity"} <= set(found)
    assert found["invoices_checked"] == 1 and found["period"][1] == TODAY.isoformat()
    assert (await rt.execute("check_invoices", {"checks": ["magic"]})).startswith("[NEEDS INPUT]")
    assert "[ACCESS DENIED]" in await runtime(books([]), "sales_rep").execute("check_invoices", {})


class Lookups:
    def __init__(self):
        self.running = self.most = 0
        self.done = []

    async def execute(self, name, _params):
        self.running += 1
        self.most = max(self.most, self.running)
        await asyncio.sleep(0.02 if name.endswith("slow") else 0.001)
        self.running -= 1
        self.done.append(name)
        return f"result of {name}"


def blocks(*names):
    return [SimpleNamespace(name=n, input={}, id=n) for n in names]


@pytest.mark.asyncio
async def test_lookups_run_together_and_answers_keep_their_order():
    lookups = Lookups()
    assert await secretary._run_tools(lookups, blocks("inspect_slow", "look_up_sales", "read_recent_emails")) == [
        "result of inspect_slow", "result of look_up_sales", "result of read_recent_emails"]
    assert lookups.most == 3 and lookups.done[-1] == "inspect_slow"


@pytest.mark.asyncio
@pytest.mark.parametrize("saves", ["propose_company_goal", "something_new"])
async def test_anything_that_may_save_runs_one_at_a_time(saves):
    lookups = Lookups()
    await secretary._run_tools(lookups, blocks("inspect_slow", saves, "look_up_sales"))
    assert lookups.most == 1 and lookups.done == ["inspect_slow", saves, "look_up_sales"]


def test_draft_tools_are_never_treated_as_lookups():
    from app.ai import draft_tools
    assert all(secretary._changes_something(name) for name in draft_tools.TOOL_SCHEMAS)
