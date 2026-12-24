"""Importing the lists people really have: Excel, CSV, paste, English and Spanish."""
import io
from decimal import Decimal as D

import pytest
from openpyxl import Workbook

from app.intelligence.pricing import product_import as imp


def xlsx(*sheets):
    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets:
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def cards(table, existing=None):
    rows, columns = imp.rows_from_table(table)
    return imp.preview(rows, existing or {}), columns


def test_excel_with_title_lines_picks_the_right_sheet_and_header():
    data = xlsx(("Notes", [["Hello"]]), ("Lista", [
        ["LISTA DE PRECIOS 2027"], [],
        ["Código", "Descripción", "Tipo", "Grado Alcohólico", "Tamaño", "Botellas por caja", "País de origen", "Precio FOB"],
        [1001.0, "Ron Añejo", "Ron", 0.4, "750ml", 12, "República Dominicana", "$1,060.50"]]))
    result, columns = cards(imp.read_table(data, "lista.xlsx"))
    row = result["rows"][0]
    assert columns["fob_per_case"] == "Precio FOB" and row["sku"] == "1001"
    assert (row["tax_class"], row["abv_pct"], row["bottle_ml"], row["bottles_per_case"], row["origin_country"],
            row["fob_per_case"]) == ("spirits", "40", "750", 12, "DO", "1060.5")
    assert row["missing"] == [] and result["summary"] == {
        "new": 1, "changed": 0, "same": 0, "skipped": 0, "ready": 1, "incomplete": 0}


def test_paste_from_a_spreadsheet_and_reading_the_product_name():
    result, _ = cards(imp.read_text("Item\tDescription\tFOB per bottle\tCountry\nLF\tLa Fuerza Tinto 12/750ml 14%\t2.50\tDR\n"))
    row = result["rows"][0]
    assert (row["bottles_per_case"], row["bottle_ml"], row["abv_pct"], row["tax_class"]) == (12, "750", "14", "still_wine")
    assert row["fob_per_case"] == "30" and set(row["guessed"]) == {
        "bottles_per_case", "bottle_ml", "abv_pct", "tax_class", "fob_per_case"}


@pytest.mark.parametrize("text,expected", [
    ("12/750ml", (12, D(750))), ("6 x 1.75 L", (6, D(1750))), ("24x12oz", (24, D("354.8820"))),
    ("750ml/12", (12, D(750))), ("Cava 750 ml", (None, D(750))), ("2019 Reserva", (None, None)), ("12pk 75cl", (12, D(750)))])
def test_pack_and_size(text, expected):
    assert imp.pack_and_size(text) == expected


@pytest.mark.parametrize("text,expected", [("$1,234.50", "1234.50"), ("1.234,50", "1234.50"), ("12,5", "12.5"),
                                           ("1,000", "1000"), ("n/a", None), ("", None), (12, "12")])
def test_numbers_in_us_and_european_style(text, expected):
    assert imp.number(text) == (None if expected is None else D(expected))


def test_blank_cells_and_guesses_never_replace_saved_values():
    saved = {"A": {"sku": "A", "name": "Vino A 12/750ml", "tax_class": "still_wine", "abv_pct": "13.500", "bottle_ml": "750.000",
                   "bottles_per_case": 6, "origin_country": "ES", "fob_per_case": "40.000000", "brand": "X", "supplier_ref": ""}}
    result, _ = cards([["SKU", "Name", "FOB", "Country"], ["A", "Vino A 12/750ml", "42", ""]], saved)
    row = result["rows"][0]
    assert row["bottles_per_case"] == 6 and row["origin_country"] == "ES" and row["brand"] == "X"
    assert row["status"] == "changed" and row["changes"] == [{"field": "fob_per_case", "from": "40.000000", "to": "42"}]


def test_duplicates_empty_rows_and_bad_files():
    result, _ = cards([["SKU", "Name"], ["A", "One"], ["a", "Again"], ["", ""]])
    assert result["summary"]["new"] == 1 and result["skipped"][0]["reason"] == "Same product as row 1"
    with pytest.raises(imp.ImportFileError, match="column titles"):
        imp.rows_from_table([["foo", "bar"], ["1", "2"]])
    with pytest.raises(imp.ImportFileError, match=".xls files"):
        imp.read_table(b"\xd0\xcf\x11\xe0", "old.xls")
    with pytest.raises(imp.ImportFileError):
        imp.read_table(b"PK\x03\x04broken", "x.xlsx")


def test_bottle_price_becomes_a_case_price_and_a_unit_price_is_only_a_guess():
    from app.intelligence.pricing.product_import import card_from_row
    card, guessed = card_from_row({"sku": "A", "name": "Vino", "price_per_bottle": "10", "bottles_per_case": "12"})
    assert card["sell_price_per_case"] == "120" and "bottle price" in guessed["sell_price_per_case"]
    card, guessed = card_from_row({"sku": "A", "name": "Vino", "unit_price": "95", "bottles_per_case": "12"})
    assert card["sell_price_per_case"] == "95" and "check" in guessed["sell_price_per_case"]
    card, guessed = card_from_row({"sku": "A", "name": "Vino", "price_per_bottle": "10", "sell_price_per_case": "110", "bottles_per_case": "12"})
    assert card["sell_price_per_case"] == "110" and "sell_price_per_case" not in guessed
