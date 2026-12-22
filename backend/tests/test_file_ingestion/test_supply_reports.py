"""Warehouse / sub-distributor reports dropped in a folder become usable records."""
import asyncio
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from app.file_ingestion.parsers import detect_report_type, parse_file
from app.file_ingestion.supply_reports import parse_quantity, parse_supply_pdf_text, report_as_of
from app.file_ingestion.watcher import FileWatcher

FIX = Path(__file__).parent / "fixtures"
DEPLETION = FIX / "abc_warehouse_depletion_report_2026-11-30.csv"
INVENTORY = FIX / "riverside_inventory_20261201.csv"


def _pdf_bytes(lines: list[str]) -> bytes:
    """Minimal valid one-page PDF with Helvetica text lines (test fixture)."""
    ops = ["BT", "/F1 10 Tf", "14 TL", "40 800 Td"]
    for line in lines:
        esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({esc}) Tj T*")
    ops.append("ET")
    stream = "\n".join(ops).encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_depletion_report_named_warehouse_is_not_misread_as_inventory():
    assert detect_report_type(DEPLETION.name, ["Account Name", "Qty"]) == "depletion_report"


def test_depletion_csv_records():
    r = parse_file(str(DEPLETION))
    assert r["report_type"] == "depletion_report"
    assert r["as_of"] == "2026-11-30"
    recs = r["records"]
    assert [(x["sku"], x["account_name"], x["quantity"]) for x in recs] == [
        ("RIOJA-12", "Corner Wine Shop", "1204"),
        ("RIOJA-12", "Bistro Uno", "-3"),       # returns shown in parentheses
        ("ALB-06", "Liquor Mart", "12.5"),
    ]
    assert recs[0]["source_system"] == "distributor_depletion_report"
    assert recs[0]["premise"] == "Off" and recs[0]["state"] == "NJ" and recs[0]["period"] == "2026-11-30"
    assert recs[0]["accounting_reconciled"] is False
    assert any("skipped" in w for w in r["parse_warnings"])  # the blank total row


def test_inventory_csv_records_with_lots():
    r = parse_file(str(INVENTORY))
    assert r["report_type"] == "inventory" and r["as_of"] == "2026-12-01"
    a, b = r["records"]
    assert (a["sku"], a["quantity"], a["committed"], a["lot_code"], a["expiry_date"], a["location"]) == (
        "RIOJA-12", "2400", "150", "L2026A", "2028-06-01", "Riverside")
    assert b["quantity"] == "96.0" and b["on_hold"] == "12"
    assert all(Decimal(x["quantity"]) for x in r["records"])
    # Back-compat: normalized rows are still produced for the legacy consumers.
    assert r["rows"][0]["quantity"] == "2,400"


def test_inventory_excel_records(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["SKU", "Description", "Cases On Hand", "Lot"])
    ws.append(["RIOJA-12", "Rioja", 120, "L1"])
    ws.append(["ALB-06", "Albarino", 7.5, "B2"])
    path = tmp_path / "warehouse_stock_2026-12-15.xlsx"
    wb.save(path)
    r = parse_file(str(path))
    assert r["report_type"] == "inventory"
    assert [(x["sku"], x["quantity"]) for x in r["records"]] == [("RIOJA-12", "120"), ("ALB-06", "7.5")]


def test_pdf_depletion_report_produces_reviewable_rows(tmp_path):
    path = tmp_path / "sub_distributor_depletions_nov.pdf"
    path.write_bytes(_pdf_bytes([
        "Monthly Depletion Report  As of: 2026-11-30",
        "SKU Description Cases",
        "RIOJA-12 Rioja Crianza 12x750 1,180",
        "ALB-06 Albarino 6x750 (4)",
        "Total 1,176",
    ]))
    r = parse_file(str(path))
    assert r is not None and r["report_type"] == "depletion_report"
    assert r["as_of"] == "2026-11-30"
    assert [(x["sku"], x["quantity"]) for x in r["records"]] == [("RIOJA-12", "1180"), ("ALB-06", "-4")]
    assert all(x["needs_review"] for x in r["records"])
    assert r["rows"] == r["records"] and r["row_count"] == 2  # PDFs are no longer skipped


def test_pdf_without_table_warns():
    res = parse_supply_pdf_text("just a letter", "inventory", "inventory.pdf")
    assert res["records"] == [] and any("No table lines" in w for w in res["warnings"])


@pytest.mark.parametrize("raw,expected", [
    ("1,234", Decimal("1234")), ("(12)", Decimal("-12")), ("12.0", Decimal("12.0")),
    ("", None), ("abc", None), ("NaN", None), ("Infinity", None),
])
def test_parse_quantity(raw, expected):
    assert parse_quantity(raw) == expected


def test_report_as_of_unknown_is_none():
    assert report_as_of("report.csv") is None


def test_watcher_drop_folder_end_to_end(tmp_path):
    shutil.copy(DEPLETION, tmp_path)
    shutil.copy(INVENTORY, tmp_path)
    (tmp_path / "~$lock.xlsx").write_text("x")
    got = []

    async def on_file(cid, result):
        got.append(result)

    asyncio.run(FileWatcher([str(tmp_path)], "co-1", None, on_file).run_once())
    kinds = sorted((g["report_type"], len(g["records"])) for g in got)
    assert kinds == [("depletion_report", 3), ("inventory", 2)]
    assert all(g["company_id"] == "co-1" for g in got)


def test_content_hash_distinguishes_reports_with_same_first_row():
    from tasks.file_ingestion import _content_hash
    a = {"filename": "inv.csv", "row_count": 2, "rows": [{"sku": "A", "q": "1"}, {"sku": "B", "q": "2"}]}
    b = {"filename": "inv.csv", "row_count": 2, "rows": [{"sku": "A", "q": "1"}, {"sku": "B", "q": "9"}]}
    assert _content_hash(a) != _content_hash(b)
    assert _content_hash(a) == _content_hash(dict(a))
