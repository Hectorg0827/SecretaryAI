"""Local text preflight, independent of price posting. Never persist the workbook."""
import csv
import io
import unicodedata
from datetime import datetime
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter

from .engine import clear, fingerprint, observe, record, stamp

LIMIT = 1_500_000
REFERENCE = "https://nj.gov/oag/abc/downloads/eCPL_faqs_010826.pdf#page=6"


def _rows(raw: bytes, ext: str):
    if ext == "csv":
        for row in csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True):
            yield 1, row
        return
    if ext != "xlsx":
        raise ValueError("Unsupported workbook")
    with ZipFile(io.BytesIO(raw)) as bundle:
        entries = bundle.infolist()
        if len(entries) > 120 or sum(entry.file_size for entry in entries) > 6_000_000:
            raise ValueError("Workbook too large")
        for entry in entries:
            if entry.filename.endswith((".xml", ".rels")):
                xml = bundle.read(entry)
                if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper() or b"\0" in xml:
                    raise ValueError("Unsupported XML")
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        for number, sheet in enumerate(book.worksheets, 1):
            if (sheet.max_column or 0) > 128 or (sheet.max_row or 0) > 5000:
                raise ValueError("Worksheet too large")
            sheet.reset_dimensions()
            for row in sheet.iter_rows():
                if any(c.data_type in ("e", "f") for c in row):
                    raise ValueError("Use a values-only copy")
                yield number, [c.value for c in row]
    finally:
        book.close()


def inspect_file(raw: bytes, name: str) -> dict:
    if not raw or len(raw) > LIMIT:
        raise ValueError("Invalid size")
    hits, shape, by_sheet, text = [], [], {}, 0
    for n, row in _rows(raw, name.rsplit(".", 1)[-1].lower()):
        if len(row) > 128 or len(shape) >= 5000 or b"\0" in raw[:1]:
            raise ValueError("Invalid worksheet")
        by_sheet[n] = by_sheet.get(n, 0) + 1
        fields = []
        for col, value in enumerate(row, 1):
            if value is None or str(value).strip() == "":
                continue
            fields.append(str(col))
            if not isinstance(value, str):
                continue
            text += 1
            if len(value) > 4096 or "\0" in value:
                raise ValueError("Invalid cell")
            if (any(ch in "‘’“”\u00a0\u200b\ufeff" for ch in value)
                    or any(unicodedata.combining(ch) for ch in unicodedata.normalize("NFD", value))):
                hits.append(f"Sheet {n} {get_column_letter(col)}{by_sheet[n]}")
        shape.append(f"{n}/" + ",".join(fields))
    if not text or len(shape) < 2:
        raise ValueError("Empty sheet")
    return {"layout": fingerprint("|".join(shape)), "count": len(hits),
            "cells": hits[:12], "digest": fingerprint(raw.hex())}


def apply_file(data: dict, result: dict, now: datetime) -> None:
    previous = data["file"]
    same_layout = not previous or previous["layout"] == result["layout"]
    matched = not previous or same_layout and not previous.get("review")
    data["file"] = dict(result, as_of=stamp(now), review=not matched)
    if result["count"]:
        evidence = ", ".join(result["cells"]) + (" (first 12)" if result["count"] > 12 else "")
        observe(data, now, key="characters", kind="file",
                title=f"Check {result['count']} potential import issue(s)",
                body="Smart punctuation, accents or hidden spaces may affect NJ uploads. Review a copy. "
                     "This is a text check only, not a filing decision.",
                source="NJ ABC eCPL FAQ · Jan 8, 2026 · pp. 6 and 8", evidence=evidence,
                url=REFERENCE, material=result["layout"] + evidence + str(result["count"]))
    elif matched:
        clear(data, now, "characters")
    record(data, now, "file checked" if matched else "different layout · review", "characters")
