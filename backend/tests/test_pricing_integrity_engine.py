"""Pricing integrity engine: invoice line prices vs. the approved price book."""
from datetime import date
from decimal import Decimal

from app.connectors.base import Invoice
from app.intelligence.pricing.integrity import (
    BookPrice, CatalogItem, IntegritySettings, SpecialPrice,
    book_price_from_row, check_pricing_integrity, special_from_row, summarize,
)

TODAY = date(2026, 12, 15)
SETTINGS = IntegritySettings(invoice_quantity_unit="case", invoice_currency="USD",
                             under_price_tolerance_pct=Decimal("0.5"), stale_deal_days=180)
CATALOG = {
    "1": CatalogItem(item_id="1", sku="RUM-750", name="Rum 750ml", brand="Isla"),
    "2": CatalogItem(item_id="2", sku="GIN-1L", name="Gin 1L", brand=""),
}


def book(sku="RUM-750", price="100", customer="", start=date(2026, 1, 1), end=None, revision=1):
    return BookPrice(sku=sku, package_label="12x750", market_code="FL", channel="distributor",
                     customer_ref=customer, currency="USD", list_price_per_case=Decimal(price),
                     effective_from=start, effective_to=end, revision=revision)


def invoice(inv_id, customer, lines, day=date(2026, 12, 1), rep="Ana", status="Paid"):
    return Invoice(id=inv_id, qb_id=inv_id, customer_id=customer, customer_name=f"Cust {customer}",
                   date=day, due_date=None, total=Decimal("0"), balance=Decimal("0"),
                   status=status, line_items=lines, sales_rep=rep)


def line(item="1", quantity="10", amount="1000"):
    return {"item_id": item, "quantity": Decimal(quantity), "amount": Decimal(amount)}


def run(invoices, specials=(), settings=SETTINGS, prices=None, packs=None):
    return check_pricing_integrity(
        invoices=invoices, catalog=CATALOG, price_book=prices if prices is not None else [book()],
        specials=list(specials), settings=settings, bottles_per_case=packs or {}, today=TODAY,
    )


def test_under_price_line_counts_exact_giveaway_by_account_rep_brand():
    result = run([invoice("A", "c1", [line(quantity="10", amount="900")])])
    s = summarize(result)
    assert s["line_counts"]["under_price"] == 1
    assert s["giveaway_needing_action"] == "100.00"
    assert s["by_rep"][0] == {"name": "Ana", "giveaway": "100.00", "lines": 1,
                              "by_class": {"under_price": "100.00"}}
    assert s["by_brand"][0]["name"] == "Isla"
    assert s["by_account"][0]["name"] == "Cust c1 (c1)"
    assert s["flagged_lines"][0]["charged_per_case"] == "90.00"


def test_at_list_and_within_tolerance_are_not_flagged():
    result = run([invoice("A", "c1", [line(amount="1000"), line(amount="996")])])
    s = summarize(result)
    assert s["line_counts"]["at_or_above_list"] == 1
    assert s["line_counts"]["within_tolerance"] == 1
    assert s["giveaway_total"] == "0.00"


def test_current_special_is_authorized_and_not_an_action_item():
    deal = SpecialPrice(record_id="d1", customer_ref="c1", sku="RUM-750", currency="USD",
                        special_price_per_case=Decimal("90"), starts_on=date(2026, 11, 1),
                        ends_on=date(2026, 12, 31))
    s = summarize(run([invoice("A", "c1", [line(amount="900")])], specials=[deal]))
    assert s["line_counts"]["authorized_special"] == 1
    assert s["giveaway_by_class"]["authorized_special"] == "100.00"
    assert s["giveaway_needing_action"] == "0.00"


def test_expired_deal_still_used_is_flagged():
    deal = SpecialPrice(record_id="d1", customer_ref="c1", sku="RUM-750", currency="USD",
                        special_price_per_case=Decimal("90"), starts_on=date(2026, 1, 1),
                        ends_on=date(2026, 6, 30))
    s = summarize(run([invoice("A", "c1", [line(amount="900")])], specials=[deal]))
    assert s["line_counts"]["expired_deal_still_used"] == 1
    assert s["flagged_lines"][0]["special_record_id"] == "d1"
    # The record itself is reported: past its end date but still marked active.
    assert s["deal_reviews"][0]["issue"] == "past_end_date_still_marked_active"


def test_open_ended_deal_older_than_limit_is_stale():
    deal = SpecialPrice(record_id="d2", customer_ref="c1", sku="RUM-750", currency="USD",
                        special_price_per_case=Decimal("90"), starts_on=date(2025, 1, 1), ends_on=None)
    s = summarize(run([invoice("A", "c1", [line(amount="900")])], specials=[deal]))
    assert s["line_counts"]["stale_open_deal"] == 1
    assert s["deal_reviews"][0]["issue"] == "open_ended_deal_older_than_limit"


def test_below_even_special_price_is_under_price():
    deal = SpecialPrice(record_id="d1", customer_ref="c1", sku="RUM-750", currency="USD",
                        special_price_per_case=Decimal("95"), starts_on=date(2026, 11, 1), ends_on=None)
    s = summarize(run([invoice("A", "c1", [line(amount="800")])], specials=[deal]))
    assert s["flagged_lines"][0]["reason"] == "below_even_the_special_price"
    assert s["giveaway_needing_action"] == "200.00"


def test_customer_specific_price_book_row_wins():
    prices = [book(), book(price="85", customer="c1")]
    s = summarize(run([invoice("A", "c1", [line(amount="850")])], prices=prices))
    assert s["line_counts"]["at_or_above_list"] == 1


def test_ambiguous_reference_and_missing_settings_are_not_assessed():
    prices = [book(), BookPrice(sku="RUM-750", package_label="6x750", market_code="GA", channel="retail",
                                customer_ref="", currency="USD", list_price_per_case=Decimal("110"),
                                effective_from=date(2026, 1, 1), effective_to=None, revision=1)]
    s = summarize(run([invoice("A", "c1", [line()])], prices=prices))
    assert s["not_assessed_reasons"] == {"ambiguous_reference_price": 1}
    s = summarize(run([invoice("A", "c1", [line()])], settings=IntegritySettings()))
    assert s["settings_missing"] == ["invoice_quantity_unit", "invoice_currency"]
    assert s["coverage_complete"] is False


def test_bottle_units_need_pack_size_and_convert_exactly():
    settings = IntegritySettings(invoice_quantity_unit="bottle", invoice_currency="USD")
    lines = [line(quantity="24", amount="180")]   # 2 cases at $90
    s = summarize(run([invoice("A", "c1", lines)], settings=settings))
    assert s["not_assessed_reasons"] == {"pack_size_needed": 1}
    s = summarize(run([invoice("A", "c1", lines)], settings=settings, packs={"RUM-750": 12}))
    assert s["giveaway_needing_action"] == "20.00"


def test_void_duplicate_and_credit_lines_are_excluded_honestly():
    invoices = [
        invoice("A", "c1", [line(amount="900")]),
        invoice("A", "c1", [line(amount="900")]),            # duplicate id
        invoice("B", "c1", [line(amount="1")], status="Void"),
        invoice("C", "c1", [line(quantity="-1", amount="-100")]),
        invoice("D", "c1", [{"item_id": "99", "quantity": "1", "amount": "1"}]),
    ]
    s = summarize(run(invoices))
    assert s["invoices_skipped_unreadable"] == 1
    assert s["not_assessed_reasons"] == {"credit_or_return_line": 1, "product_has_no_sku": 1}
    assert s["giveaway_needing_action"] == "100.00"


def test_row_parsers_only_accept_approved_and_wellformed_records():
    assert book_price_from_row({"status": "draft", "sku": "X", "list_price_per_case": "1",
                                "effective_from": "2026-01-01"}) is None
    ok = book_price_from_row({"status": "approved", "sku": "X", "list_price_per_case": "12.5",
                              "effective_from": "2026-01-01", "currency": "usd", "revision": 2})
    assert ok.list_price_per_case == Decimal("12.5") and ok.currency == "USD"
    assert special_from_row({"customer_ref": "c", "sku": "X", "special_price_per_case": "1",
                             "starts_on": "2026-01-01", "status": "weird"}) is None
    deal = special_from_row({"customer_ref": "c", "sku": "X", "special_price_per_case": "1",
                             "starts_on": "2026-01-01", "status": "ended", "ended_at": "2026-02-01T10:00:00Z"})
    assert deal.expired_before(date(2026, 3, 1)) and not deal.active_on(date(2026, 3, 1))
