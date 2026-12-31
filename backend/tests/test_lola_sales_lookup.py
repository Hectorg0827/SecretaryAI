"""Lola answers from exact dates and order lines, not rolling summaries."""
import json
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.ai import sales_lookup_tools as tools
from app.ai.data_summarizer import summarize_accounts_overview
from app.ai.veteran_intelligence import VeteranToolRuntime
from app.connectors.qb_online import QBOnlineAdapter
from app.connectors.unified_adapter import UnifiedDataAdapter
from app.intelligence import business_lookup as lookup

TODAY = date(2026, 12, 29)
ITEMS = {"1": ("Isla Rum", "S-RUM", "Isla", 100), "2": ("Costa Lager", "B-LAG", "Costa", 15),
         "3": ("Costa Cola", "N-COL", "Costa", 8)}


def sale(number, day, customer, lines, rep="Ana"):
    """``lines`` are (item id, cases, price)."""
    return {"Id": number, "DocNumber": number, "TxnDate": day, "Balance": 0,
            "CustomerRef": {"value": customer, "name": customer},
            "TotalAmt": sum(q * p for _, q, p in lines),
            "CustomField": [{"Name": "Sales Rep", "StringValue": rep}] if rep else [],
            "Line": [{"Id": str(n), "DetailType": "SalesItemLineDetail", "Amount": q * p, "SalesItemLineDetail": {
                "ItemRef": {"value": i, "name": ITEMS[i][0]}, "Qty": q, "UnitPrice": p}}
                for n, (i, q, p) in enumerate(lines, 1)]}


def purchase(number, vendor, day, lines, due=None):
    return {"Id": number, "DocNumber": number, "TxnDate": day, "DueDate": due, "POStatus": "Open", "TotalAmt": 1,
            "VendorRef": {"value": vendor, "name": vendor},
            "Line": [{"ItemBasedExpenseLineDetail": {"ItemRef": {"value": i, "name": ITEMS[i][0]}, "Qty": q,
                                                     "UnitPrice": p}} for i, q, p in lines]}


class Books(QBOnlineAdapter):
    """The real connector reading made-up QuickBooks rows."""

    def __init__(self, **rows):
        self.reads = []
        self.rows = {
            "Item": [{"Id": k, "Name": n, "Sku": s, "Type": "Inventory", "PurchaseCost": c, "SubItem": True,
                      "ParentRef": {"value": "9", "name": b}} for k, (n, s, b, c) in ITEMS.items()],
            "Customer": [{"Id": n, "DisplayName": n, "BillAddr": {"CountrySubDivisionCode": st}}
                         for n, st in (("Bodega Sol", "NY"), ("Vino Norte", "NJ"), ("Quiet Bar", "NY"))], **rows}

    async def _query_all(self, entity, where="", *, record_limit=None):
        self.reads.append(entity)
        rows = self.rows.get(entity, [])
        if ">= '" in where:
            rows = [r for r in rows if r["TxnDate"] >= where.split(">= '")[1][:10]]
        if "<= '" in where:
            rows = [r for r in rows if r["TxnDate"] <= where.split("<= '")[1][:10]]
        return rows


class DB:
    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=[])


def runtime(books, role="owner"):
    adapter = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
    adapter._qb = books
    return VeteranToolRuntime(user={"company_id": "c1", "sub": "u", "role": role}, adapter=adapter, db=DB())


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr("app.utils.company_date.company_today", lambda *_a, **_k: TODAY)


async def ask(rt, tool, **params):
    text = await rt.execute(tool, params)
    head, _, body = text.partition(" ")
    assert head == f"[{tool}]", text
    return json.loads(body)


YEAR = {"start_date": "2026-01-01", "end_date": "2026-12-31"}


def two_years():
    return Books(
        Invoice=[sale("90", "2025-12-30", "Bodega Sol", [("1", 1, 200)]),
                 sale("100", "2026-01-02", "Bodega Sol", [("1", 2, 200), ("2", 10, 25)]),
                 sale("101", "2026-10-31", "Vino Norte", [("3", 4, 12.5)], rep="")],
        CreditMemo=[sale("7", "2026-02-01", "Bodega Sol", [("2", 2, 25)])])


@pytest.mark.asyncio
async def test_a_calendar_year_excludes_last_december_and_subtracts_credits():
    rt = runtime(two_years())
    total = (await ask(rt, "look_up_sales", **YEAR))["total"]
    assert total == {"net_sales": "650.00", "invoiced": "700.00", "credits": "50.00", "orders": 2,
                     "cases_sold": "16", "cases_returned": "2", "last_order": "2026-10-31"}
    october = await ask(rt, "look_up_sales", start_date="2026-10-01", end_date="2026-10-31")
    assert october["total"]["net_sales"] == "50.00"


@pytest.mark.asyncio
async def test_split_and_filter_by_everything_a_person_names():
    rt = runtime(two_years())
    brands = await ask(rt, "look_up_sales", **YEAR, group_by="brand")
    assert [(g["name"], g["net_sales"]) for g in brands["groups"]] == [("Isla", "400.00"), ("Costa", "250.00")]
    reps = await ask(rt, "look_up_sales", **YEAR, group_by="rep")
    assert {g["name"]: g["net_sales"] for g in reps["groups"]} == {"Ana": "600.00", lookup.NO_REP: "50.00"}
    assert (await ask(rt, "look_up_sales", **YEAR, state="ny"))["total"]["net_sales"] == "600.00"
    assert (await ask(rt, "look_up_sales", **YEAR, customer="vino norte"))["total"]["last_order"] == "2026-10-31"
    # A product type is a set of codes the model picks; the arithmetic stays here.
    beer = await ask(rt, "look_up_sales", **YEAR, product_codes=["b-lag", "B-GONE"])
    assert beer["total"]["net_sales"] == "200.00" and beer["codes_without_sales"] == ["B-GONE"]
    top = await ask(rt, "look_up_sales", **YEAR, group_by="product", limit=1)
    assert top["groups"][0]["code"] == "S-RUM" and top["groups_not_shown"] == 2
    names = await ask(rt, "look_up_sales", **YEAR, group_by="product", names_only=True, limit=1)
    assert names["groups"] == [["S-RUM", "Isla Rum"], ["B-LAG", "Costa Lager"], ["N-COL", "Costa Cola"]]
    assert names["groups_not_shown"] == 0
    compared = await ask(rt, "look_up_sales", **YEAR, compare_start_date="2025-01-01", compare_end_date="2025-12-31")
    assert (compared["earlier_total"]["net_sales"], compared["change_pct"]) == ("200.00", "225.0")


@pytest.mark.asyncio
async def test_nothing_on_record_is_never_reported_as_zero_sales():
    rt = runtime(two_years())
    assert "no_records" in await ask(rt, "look_up_sales", start_date="2024-01-01", end_date="2024-12-31")
    compared = await ask(rt, "look_up_sales", **YEAR, compare_start_date="2024-01-01", compare_end_date="2024-12-31")
    assert "comparison_no_records" in compared and "earlier_total" not in compared
    assert compared["total"]["net_sales"] == "650.00"
    nobody = await ask(rt, "look_up_sales", **YEAR, customer="Bodega Sool")
    assert nobody["no_match"]["similar_names"] == ["Bodega Sol"] and "total" not in nobody
    quiet = await ask(rt, "look_up_sales", **YEAR, customer="Quiet Bar")
    assert "is a customer" in quiet["no_records"] and "total" not in quiet


@pytest.mark.asyncio
async def test_reps_are_not_ranked_when_no_rep_name_can_be_read():
    rt = runtime(Books(Invoice=[sale("1", "2026-03-01", "Bodega Sol", [("1", 1, 200)], rep="")]))
    assert "do not rank" in (await ask(rt, "look_up_sales", **YEAR, group_by="rep"))["rep_note"]


@pytest.mark.asyncio
async def test_bad_dates_are_explained_and_each_period_is_read_once():
    books = two_years()
    rt = runtime(books)
    for start, end in (("soon", "2026-01-01"), ("2026-02-01", "2026-01-01"), ("2020-01-01", "2026-01-01"),
                       ("2027-01-01", "2027-02-01")):
        assert (await rt.execute("look_up_sales", {"start_date": start, "end_date": end})).startswith("[NEEDS INPUT]")
    assert (await rt.execute("look_up_sales", {**YEAR, "product_codes": []})).startswith("[NEEDS INPUT]")
    assert books.reads == []
    await ask(rt, "look_up_sales", **YEAR)
    await ask(rt, "look_up_sales", **YEAR, group_by="brand")
    assert books.reads.count("Invoice") == books.reads.count("Item") == 1


@pytest.mark.asyncio
async def test_only_owner_and_manager_may_use_them():
    for role in ("sales_rep", "finance_controller", "ar_specialist", "pricing_billbacks", "viewer"):
        rt = runtime(two_years(), role)
        for tool in tools.TOOL_SCHEMAS:
            assert "[ACCESS DENIED]" in await rt.execute(tool, dict(YEAR))
    assert set(tools.TOOL_SCHEMAS) <= set(runtime(two_years(), "manager").authorized_tool_names())


@pytest.mark.asyncio
async def test_a_quickbooks_failure_is_not_an_answer():
    books = two_years()

    async def broken(*_a, **_k):
        raise RuntimeError("down")
    books._query_all = broken
    assert "[SOURCE UNAVAILABLE]" in await runtime(books).execute("look_up_sales", dict(YEAR))


def every(customer, start, end, gap, price=200):
    day, out = start, []
    while day <= end:
        out.append(sale(f"{customer}-{day}", day.isoformat(), customer, [("1", 1, price)]))
        day += timedelta(days=gap)
    return out


@pytest.mark.asyncio
async def test_stopped_lost_seasonal_and_shrinking_customers_are_told_apart():
    first = date(2025, 1, 2)
    rows = (every("Steady", first, TODAY, 7) + every("Stopped", first, date(2026, 9, 4), 27)
            + every("Lost", first, date(2025, 8, 11), 20)
            + every("Beach Bar", date(2025, 5, 1), date(2025, 9, 28), 10)
            + every("Beach Bar", date(2026, 5, 1), date(2026, 9, 28), 10)
            + every("Slow but regular", first, date(2026, 10, 20), 60)
            + every("Shrinking", first, date(2026, 6, 1), 7) + every("Shrinking", date(2026, 6, 8), TODAY, 21))
    found = await ask(runtime(Books(Invoice=rows)), "find_customer_order_changes")
    names = {k: [c["customer"] for c in found[k]["customers"]] for k in (
        "stopped_ordering", "no_order_in_over_a_year", "seasonal_pause_not_stopped", "buying_less")}
    assert names == {"stopped_ordering": ["Stopped"], "no_order_in_over_a_year": ["Lost"],
                     "seasonal_pause_not_stopped": ["Beach Bar"], "buying_less": ["Shrinking"]}
    assert found["stopped_ordering"]["customers"][0]["usual_days_between_orders"] == 27


@pytest.mark.asyncio
async def test_a_year_of_silence_counts_even_for_a_rare_buyer():
    rows = [sale(str(n), (TODAY - timedelta(days=n)).isoformat(), "Rare Buyer", [("1", 1, 200)]) for n in (700, 400)]
    found = await ask(runtime(Books(Invoice=rows)), "find_customer_order_changes")
    assert found["no_order_in_over_a_year"]["count"] == 1


@pytest.mark.asyncio
async def test_short_history_is_not_compared_with_last_year():
    found = await ask(runtime(Books(Invoice=every("New", date(2026, 9, 1), TODAY, 7))), "find_customer_order_changes")
    assert found["buying_less"] == found["buying_more"] == "Not enough history to compare with a year earlier."


@pytest.mark.asyncio
async def test_almost_no_margin_and_below_cost_sales():
    found = await ask(runtime(Books(Invoice=[
        sale("1", "2026-12-01", "Bodega Sol", [("1", 1, 200), ("3", 10, 8.1)]),
        sale("13433", "2026-12-02", "Vino Norte", [("1", 3, 20)])])), "find_low_margin_sales")
    assert [(r["customer"], r["product"]) for r in found["low_margin"]] == [
        ("Bodega Sol", "Costa Cola"), ("Vino Norte", "Isla Rum")]
    assert [(r["invoice"], r["loss"]) for r in found["below_cost_lines"]] == [("13433", "240.00")]
    assert found["invoices_with_a_discount_not_counted"] == 0
    discounted = {**sale("2", "2026-12-03", "Bodega Sol", [("1", 1, 110)]), "TotalAmt": 90}
    found = await ask(runtime(Books(Invoice=[discounted])), "find_low_margin_sales")
    assert found["invoices_with_a_discount_not_counted"] == 1 and "may be incomplete" in found["basis"]


@pytest.mark.asyncio
async def test_late_arrived_and_overcharged_supplier_orders():
    found = await ask(runtime(Books(
        PurchaseOrder=[purchase("PO-1", "Brewery", "2026-11-02", [("2", 100, 15)], "2026-12-11"),
                       purchase("PO-2", "Distiller", "2026-07-28", [("1", 10, 100)], "2026-09-28"),
                       purchase("PO-3", "Distiller", "2026-08-01", [("1", 10, 100)], "2027-01-10")],
        Bill=[purchase("B-1", "Distiller", "2026-09-28", [("1", 10, 106.5)]),
              purchase("B-2", "Brewery", "2026-12-01", [("2", 40, 15)])])), "check_open_supplier_orders")
    assert [(o["order"], o["days_late"]) for o in found["late"]] == [("PO-1", 18)]  # a part delivery is still late
    assert [(o["order"], o["bill"]) for o in found["open_but_probably_arrived"]] == [("PO-2", "B-1")]
    assert [o["order"] for o in found["expected_later"]] == ["PO-3"]  # one bill explains one order
    assert found["billed_above_order_price"][0]["billed_too_much"] == "65.00"


def test_open_orders_say_when_bills_could_not_be_checked():
    found = lookup.open_supplier_orders([{"source_po_id": "1", "expected_date": "2026-12-01", "total": Decimal("5")}],
                                        None, TODAY)
    assert found["late"][0]["days_late"] == 28 and found["bills_checked"] is False


@pytest.mark.parametrize("prices", [(10, 12), (12, 10)])
def test_a_product_billed_on_two_lines_is_compared_at_its_average_price(prices):
    def doc(lines, **extra):
        return {"vendor_id": "v", "lines": [{"item_id": "1", "quantity": q, "unit_price": p} for q, p in lines], **extra}
    found = lookup.open_supplier_orders(
        [doc([(100, 10)], source_po_id="1", total=Decimal("1000"))],
        [doc([(50, p) for p in prices], number="B", date="2026-12-01")], TODAY)
    assert found["billed_above_order_price"][0]["billed_too_much"] == "100.00"


def test_a_linked_part_bill_does_not_hide_a_late_order():
    line = {"item_id": "1", "name": "Isla Rum", "unit_price": 10}
    order = {"source_po_id": "1", "vendor_id": "v", "order_date": "2026-11-01", "expected_date": "2026-12-01",
             "total": Decimal("1000"), "billed": True, "lines": [{**line, "quantity": 100}]}
    part = {"vendor_id": "v", "date": "2026-11-20", "number": "B", "lines": [{**line, "quantity": 40}]}
    for bills in ([part], None):
        found = lookup.open_supplier_orders([order], bills, TODAY)
        assert found["open_but_probably_arrived"] == [] and "part may have arrived" in found["late"][0]["note"]


def test_health_scores_warn_that_they_do_not_show_who_stopped():
    text = summarize_accounts_overview([{"name": "A", "health_status": "healthy"}])
    assert "never answer" in text and "six months" in text
