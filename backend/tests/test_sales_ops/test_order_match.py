"""Reps' shorthand to the real customer, product and size, without hiding a guess."""
from datetime import date

import pytest

from app.intelligence.sales_ops.order_match import (
    Catalog, build_match, check_back_message, match_customer, parse_short_order, split_size,
)

ITEMS = [{"id": str(i), "name": n, "sku": s, "price": p} for i, (n, s, p) in enumerate([
    ("La Fuerza Vermouth Rojo 6x1.5L", "LF-15", "90"), ("La Fuerza Vermouth Rojo 12x375ml", "LF-375", "80"),
    ("La Fuerza Vermouth Rojo 12x750ml", "LF-750", "120"), ("Cayo Norte Vodka 12x1L", "CN-1L", "108"),
    ("Cayo Norte Vodka 6x1.75L", "CN-175", "96"), ("Cayo Norte Gin 12x1L", "CN-GIN", "114"),
    ("Santo Faro Rum Blanco 12x750ml", "SF-BLA", "138"), ("Santo Faro Rum Anejo 12x750ml", "SF-ANE", "192"),
    ("Highland Glen 12 Year Single Malt 6x750ml", "HG-12", "246"), ("Malta Real 24x12oz Bottle", "MR-B", "19"),
    ("Malta Real 24x12oz Can", "MR-C", "18"), ("Free Sample Kit", "KIT", None)])]
CUSTOMERS = [
    {"id": "a1", "name": "ABC Liquors", "email": "abc@example.com", "street": "101-10 Liberty Ave", "city": "Queens", "state": "NY", "zip": "11417"},
    {"id": "a2", "name": "ABC Liquors", "email": "", "street": "5 Main St", "city": "Bronx", "state": "NY", "zip": "10458"},
    {"id": "h1", "name": "Hudson Vine and Spirits", "email": "", "street": "476 Union Ave", "city": "Hoboken", "state": "NJ", "zip": "07030"},
    {"id": "b1", "name": "Bergen Crown Liquors", "email": "", "street": "640 Orchard Ave", "city": "Hackensack", "state": "NJ", "zip": "07601"}]
CATALOG, DAY = Catalog(ITEMS), date(2026, 12, 29)


def run(text, **kw):
    return build_match(asked=parse_short_order(text), customers=CUSTOMERS, catalog=CATALOG, on=DAY, **kw)


def names(match):
    return [(line["qty"], line["item_name"]) for line in match["lines"]]


REP = "abc liquors in ozone park 2 la fuerza 1.5   2 la fuerza 375 and 5 la fuerza regular"


@pytest.mark.parametrize("text", [REP, REP.replace(" regular", ""), "ABC Liquors, Ozone Park\n2 La Fuerza 1.5L\n2 La Fuerza 375ml\n5 La Fuerza"])
def test_the_owners_example(text):
    match = run(text)
    # Ozone Park is found by ZIP code: QuickBooks only says "Queens".
    assert match["customer"]["status"] == "matched" and match["customer"]["customer_id"] == "a1"
    assert names(match) == [("2", "La Fuerza Vermouth Rojo 6x1.5L"), ("2", "La Fuerza Vermouth Rojo 12x375ml"),
                            ("5", "La Fuerza Vermouth Rojo 12x750ml")]
    assert [line["status"] for line in match["lines"]] == ["matched", "matched", "assumed"]
    # A size that was filled in is never silently accepted.
    assert match["ready"] is False
    ok = run(text, choices={"lines": {"2": {"ok": True}}})
    assert ok["ready"] is True and ok["total"] == "940.00"


def test_very_repetitive_text_is_read_quickly():
    import time
    start = time.monotonic()
    for text in ("2 x" + " y" * 1900, "order " + " " * 3900 + "x", "a ," * 1300, "2 malta " + "\t y" * 1300):
        parse_short_order(text)
    assert time.monotonic() - start < 2


def test_the_only_size_left_wins_even_when_it_is_not_750():
    line = run("abc liquors ozone park 3 cayo norte vodka handle 6 cayo vodka")["lines"][1]
    assert line["item_name"] == "Cayo Norte Vodka 12x1L" and "only size not already" in line["note"]


def test_without_a_clue_the_size_is_asked():
    line = run("abc liquors ozone park 6 cayo norte vodka")["lines"][0]
    assert line["status"] == "unclear" and line["item_id"] == "" and len(line["candidates"]) == 2


def test_two_different_products_are_never_guessed():
    assert run("bergen crown 2 santo faro")["lines"][0]["status"] == "unclear"
    assert run("bergen crown 2 malta real")["lines"][0]["status"] == "unclear"
    assert names(run("bergen crown 2 malta real can")) == [("2", "Malta Real 24x12oz Can")]


def test_a_size_we_do_not_sell_is_said():
    line = run("bergen crown 2 santo faro blanco 1.75")["lines"][0]
    assert line["status"] == "unclear" and "We do not have this product in 1.75L" in line["note"]


def test_spelling_numbers_in_names_and_item_numbers():
    match = run("bergen crown 3 santo farro blanco 1 highland glen 12 year 2 CN-GIN")
    assert names(match) == [("3", "Santo Faro Rum Blanco 12x750ml"), ("1", "Highland Glen 12 Year Single Malt 6x750ml"), ("2", "Cayo Norte Gin 12x1L")]
    assert [line["status"] for line in match["lines"]] == ["assumed", "matched", "matched"]


def test_an_unknown_product_is_never_replaced():
    line = run("bergen crown 4 purple rain")["lines"][0]
    assert line["status"] == "unclear" and line["item_id"] == "" and line["asked"] == "purple rain"


def test_same_name_twice_needs_the_place():
    assert run("abc liquors 2 malta real can")["customer"]["status"] == "unclear"
    assert run("abc liquors in the bronx 2 malta real can")["customer"]["customer_id"] == "a2"
    assert run("hudson vine hoboken 2 malta real can")["customer"]["customer_id"] == "h1"
    elsewhere = run("hudson vine in astoria 2 malta real can")["customer"]
    assert elsewhere["status"] == "assumed" and "does not mention astoria" in elsewhere["note"]


def test_the_senders_email_finds_the_customer():
    assert match_customer("", "", "ABC@example.com", CUSTOMERS)["customer_id"] == "a1"
    assert match_customer("abc liquors", "", "abc@example.com", CUSTOMERS)["customer_id"] == "a1"
    # The order names somebody else: a person decides.
    other = match_customer("Zebra Market", "", "abc@example.com", CUSTOMERS)
    assert other["status"] == "assumed"


def test_a_different_price_stops_the_order():
    asked = {"customer": "Bergen Crown Liquors", "place": "", "email": "", "lines": [{"qty": "2", "text": "malta real can", "unit_price": "17"}]}
    match = build_match(asked=asked, customers=CUSTOMERS, catalog=CATALOG, on=DAY)
    line = match["lines"][0]
    assert (line["price_status"], line["price"], line["their_price"], line["our_price"]) == ("differs", None, "17.00", "18.00")
    assert match["ready"] is False and match["total"] == "0.00"
    picked = build_match(asked=asked, customers=CUSTOMERS, catalog=CATALOG, on=DAY, choices={"lines": {"0": {"price": "17"}}})
    assert picked["ready"] is True and picked["total"] == "34.00"


def test_an_approved_customer_price_is_our_price():
    book = [{"sku": "MR-C", "customer_ref": "b1", "status": "approved", "list_price_per_case": "16.50", "effective_from": "2026-01-01", "currency": "USD"}]
    assert run("bergen crown 2 malta real can", book=book)["lines"][0]["price"] == "16.50"
    assert run("hudson vine 2 malta real can", book=book)["lines"][0]["price"] == "18.00"


def test_no_price_no_quantity_and_bottles_stop_the_order():
    assert "No price in QuickBooks" in run("bergen crown 2 free sample kit")["problems"][0]
    assert "bottles" in run("bergen crown 6 btls santo faro anejo")["problems"][0]
    asked = {"customer": "Bergen Crown Liquors", "lines": [{"qty": "", "text": "malta real can"}]}
    assert "Check the quantity" in build_match(asked=asked, customers=CUSTOMERS, catalog=CATALOG, on=DAY)["problems"][0]


def test_wording_confirmed_before_is_reused_but_never_a_worked_out_size():
    text = "bergen crown 2 the usual rum"
    assert run(text)["lines"][0]["status"] != "matched"
    assert names(run(text, remembered={"the usual rum": "7"})) == [("2", "Santo Faro Rum Anejo 12x750ml")]
    assert run(REP)["lines"][2]["size_filled"] is True and run(REP)["lines"][0]["size_filled"] is False


@pytest.mark.parametrize("text,size", [
    ("la fuerza 1.5", "1500ml"), ("x 750", "750ml"), ("x 12/750", "750ml"), ("x 6x1.75L", "1750ml"), ("x magnum", "1500ml"),
    ("x litro", "1000ml"), ("beer 24x12oz", "12oz"), ("x 75cl", "750ml"), ("highland 12 year", None), ("coffee 5lb", "5lb")])
def test_sizes(text, size):
    assert split_size(text)[1] == size


def test_check_back_message_has_customer_address_and_products():
    body = check_back_message(run(REP), rep_name="Elena")["body"]
    for part in ("Hi Elena", "ABC Liquors", "101-10 Liberty Ave, Queens, NY, 11417", "5 x La Fuerza Vermouth Rojo 12x750ml (item LF-750)",
                 '"Regular" read as 750ml', "Reply YES"):
        assert part in body
    unsure = check_back_message(run("abc liquors 2 malta real"))["body"]
    assert "not sure which one" in unsure and "5 Main St" in unsure and "Malta Real 24x12oz Bottle" in unsure
