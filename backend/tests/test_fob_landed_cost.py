"""FOB calculator: official rates in, exact landed cost out, nothing guessed."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from app.intelligence.compliance.department import rulebook
from app.intelligence.compliance.department.rulebook import Rule
from app.intelligence.pricing.fob import book_cost_lines, calculate_landed, price_options
from app.intelligence.pricing.rate_library import EU, SUGGESTED, tariff_code

NOW = datetime(2026, 12, 24, tzinfo=timezone.utc)
RUM = {"sku": "RUM", "tax_class": "spirits", "abv_pct": "40", "bottle_ml": "750", "bottles_per_case": 12,
       "origin_country": "DO", "fob_per_case": "60", "freight_per_case": "4", "shipment_cases": "1000"}
RIOJA = {"sku": "RIOJA", "tax_class": "still_wine", "abv_pct": "13.5", "bottle_ml": "750", "bottles_per_case": 12,
         "origin_country": "ES", "fob_per_case": "40", "freight_per_case": "3", "shipment_cases": "1200"}


def rules(*, skip=(), stale=()):
    out = []
    for i, r in enumerate(SUGGESTED):
        if r.rule_key in skip:
            continue
        checked = NOW - timedelta(days=400 if r.rule_key in stale else 1)
        out.append(Rule(id=f"r{i}", rule_key=r.rule_key, rule_kind=r.kind, jurisdiction_code=r.jurisdiction,
                        product_category=r.category, company_id="c", value_decimal=D(r.value), value_unit=r.unit,
                        value_json=r.json, source_url=r.source_url, last_checked_at=checked, checked_by="p",
                        status="verified"))
    return out


def resolver(rows):
    return lambda **kw: rulebook.resolve(rows, company_id="c", now=NOW, **kw)


def amounts(result):
    return {line["component"]: D(line["amount"]) for line in result["lines"]}


def test_dominican_rum_into_new_york_by_hand():
    r = calculate_landed(RUM, resolver(rules()), state="NY", on_date=NOW.date())
    a = amounts(r)
    assert r["complete"] and not r["rates_needed"]
    assert a["duty"] == 0 and a["tariff"] == D("7.5000")          # 12.5% of 60
    assert a["customs_fee"] == D("0.2078")                        # 0.3464% of 60, between min and max
    assert a["harbor_fee"] == D("0.0750")
    # 9 L = 2.377548 gal; 80 proof -> 1.902039 proof gal x 13.50
    assert a["excise"] == D("25.6775")
    assert a["state_excise"] == D("15.3000")                      # 9 L x 1.70
    assert D(r["landed_per_case"]) == D("97.4603")
    assert D(r["total_per_case"]) == D("112.7603")


def test_eu_wine_is_topped_up_to_ten_percent_not_added():
    a = amounts(calculate_landed(RIOJA, resolver(rules()), state="NJ", on_date=NOW.date()))
    assert a["duty"] == D("0.5670")                               # 9 L x 6.3 cents
    assert a["duty"] + a["tariff"] == D("4.0000")                 # 10% of 40 in total
    assert a["excise"] == D("2.5440")                             # 2.377548 gal x 1.07


def test_processing_fee_minimum_and_maximum_per_shipment():
    small = amounts(calculate_landed({**RUM, "shipment_cases": "10"}, resolver(rules()), state=None, on_date=NOW.date()))
    large = amounts(calculate_landed({**RUM, "shipment_cases": "10000"}, resolver(rules()), state=None, on_date=NOW.date()))
    assert small["customs_fee"] == D("3.4580") and large["customs_fee"] == D("0.0671")


@pytest.mark.parametrize("kwargs", [{"skip": ("tariff.additional.do",)}, {"stale": ("tariff.additional.do",)}])
def test_missing_or_overdue_rate_blocks_the_total_and_is_named(kwargs):
    r = calculate_landed(RUM, resolver(rules(**kwargs)), state="NY", on_date=NOW.date())
    assert not r["complete"] and r["total_per_case"] is None and r["landed_per_case"] is None
    assert [n["what"] for n in r["rates_needed"]] == ["Tariff for Dominican Republic"]


def test_state_without_rates_does_not_fall_back_to_federal_tax():
    r = calculate_landed(RUM, resolver(rules()), state="TX", on_date=NOW.date())
    assert not r["complete"] and r["total_per_case"] is None
    assert r["rates_needed"][0]["jurisdiction"] == "US-TX"


def test_alcohol_bands_sparkling_and_domestic():
    port = {**RIOJA, "abv_pct": "19"}
    a = amounts(calculate_landed(port, resolver(rules()), state="FL", on_date=NOW.date()))
    assert a["duty"] == D("1.5210") and a["excise"] == D("3.7328") and a["state_excise"] == D("7.1326")
    cava = {**RIOJA, "tax_class": "sparkling_wine"}
    b = amounts(calculate_landed(cava, resolver(rules()), state="NY", on_date=NOW.date()))
    assert b["duty"] == D("1.7820") and b["excise"] == D("8.0837") and b["state_excise"] == D("0.7133")
    home = calculate_landed({**RUM, "origin_country": "US"}, resolver(rules()), state="NY", on_date=NOW.date())
    assert home["complete"] and not {"duty", "tariff", "customs_fee"} & set(amounts(home))


def test_missing_details_are_listed_in_plain_words():
    r = calculate_landed({"sku": "X", "fob_per_case": "10"}, resolver(rules()), state="NY", on_date=NOW.date())
    assert r["missing_details"] == ["product type", "alcohol %", "bottle size", "bottles per case", "country of origin"]


def test_every_eu_country_uses_the_eu_line():
    assert {tariff_code(c) for c in EU} == {"eu"} and tariff_code("DO") == "do"


def test_price_options_and_book_lines_are_exact():
    o = price_options(old_cost=D("100"), new_cost=D("105"), old_price=D("140"), target_margin_pct=D("30"))
    assert o["keep_margin"]["price"] == "147.00" and o["pass_through"]["price"] == "145.00"
    assert o["target_margin"]["price"] == "150.00" and o["hold_price"]["margin_pct"] == "25.0"
    assert o["recommended"] == "keep_margin"
    r = calculate_landed(RUM, resolver(rules()), state="NY", on_date=NOW.date())
    book = {x["component"]: D(x["amount"]) for x in book_cost_lines(r["lines"])}
    assert sum(book.values()) == D(r["total_per_case"]) and book["duty"] == D("7.5000")
