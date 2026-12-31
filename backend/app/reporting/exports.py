"""The report on screen as a CSV, Excel or PDF file: same rows, same words."""
from __future__ import annotations

import asyncio
import base64
import csv
import io
import re
from html import escape

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.reporting.labels import LABELS

MAX_PDF_ROWS = 1000
_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
_TEXT = frozenset({"sku", "brand", "reorder_status"})
# One at a time: each PDF starts a small browser inside the server.
_pdf_turn = asyncio.Semaphore(1)


def _safe(value):
    """A name such as =1+1 must stay a name when a spreadsheet opens it."""
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) and not _NUMBER.fullmatch(value):
        return "'" + value
    return value


def _cell(column: str, value, words: dict):
    return words.get(f"status.{value}", value) if column == "reorder_status" else value


def _parts(result: dict, lang: str) -> tuple[dict, list[str], list[list], list | None, list[tuple[str, str]]]:
    words, columns = LABELS[lang], result["columns"]
    rows = [[_cell(c, v, words) for c, v in zip(columns, row)] for row in result["rows"]]
    total = [words["file.total"], *result["total"][1:]] if result.get("total") else None
    about = [(words["file.source"], result["read_at"][:16].replace("T", " ") + " UTC")]
    if result.get("start"):
        about.append((words["file.period"], f"{result['start']} – {result['end']}"))
    if result.get("currency"):
        about.append((words["file.currency"], result["currency"]))
    lines = [words[f"note.{n['code']}"].format(n=n["count"]) for n in result["notes"]]
    if result.get("own_customers"):
        lines.append(words["file.own"])
    about += [(words["file.about"], line) for line in (*lines, words["file.check"])]
    return words, [words[c] for c in columns], rows, total, about


def _name(result: dict, kind: str) -> str:
    dates = f"-{result['start']}-{result['end']}" if result.get("start") else f"-{result['read_at'][:10]}"
    return f"lionbi-{result['report'].replace('_', '-')}{dates}.{kind}"


def _file(result: dict, kind: str, mime: str, raw: bytes) -> dict:
    return {"filename": _name(result, kind), "mime": mime, "content_base64": base64.b64encode(raw).decode("ascii")}


def export_csv(result: dict, lang: str) -> dict:
    _, head, rows, total, _ = _parts(result, lang)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    for row in (head, *rows, *([total] if total else [])):
        writer.writerow([_safe(v) for v in row])
    return _file(result, "csv", "text/csv;charset=utf-8", out.getvalue().encode("utf-8-sig"))


def export_xlsx(result: dict, lang: str) -> dict:
    words, head, rows, total, about = _parts(result, lang)
    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    for index, row in enumerate((head, *rows, *([total] if total else [])), start=1):
        for position, (column, value) in enumerate(zip(result["columns"], row), start=1):
            cell = sheet.cell(index, position)
            number = position > 1 and index > 1 and column not in _TEXT and value is not None
            if number and _NUMBER.fullmatch(str(value)):
                cell.value = float(value) if "." in str(value) else int(value)
                cell.number_format = "#,##0.00" if re.search(r"\.\d\d$", str(value)) else "General" if "." in str(value) else "#,##0"
            elif value is not None:
                cell.value = str(value)
                cell.data_type = "s"  # a name is never run as a formula
            if index == 1 or (total and index == len(rows) + 2):
                cell.font = Font(bold=True)
    sheet.freeze_panes = "B2"
    for position in range(1, len(head) + 1):
        sheet.column_dimensions[get_column_letter(position)].width = 38 if position == 1 else 18
    notes = book.create_sheet(words["file.about"][:31])
    for row in about:
        notes.append(row)
    notes.column_dimensions["A"].width, notes.column_dimensions["B"].width = 28, 110
    out = io.BytesIO()
    book.save(out)
    return _file(result, "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", out.getvalue())


def pdf_html(result: dict, title: str, lang: str) -> str:
    """A printable page. Every name is escaped and nothing is loaded from outside."""
    _, head, rows, total, about = _parts(result, lang)

    def shown(column: str, value) -> str:
        if value is None:
            return "—"
        text = str(value)
        if column not in _TEXT and _NUMBER.fullmatch(text):
            whole, _, rest = text.partition(".")
            text = f"{int(whole):,}" + (f".{rest}" if rest else "")
            text = "-" + text if whole == "-0" else text
        return escape(text, quote=True)

    def line(row: list, tag: str = "td") -> str:
        return "<tr>" + "".join(
            f'<{tag} class="{"" if i == 0 or c in _TEXT else "n"}">{escape(str(v)) if i == 0 else shown(c, v)}</{tag}>'
            for i, (c, v) in enumerate(zip(result["columns"], row))) + "</tr>"
    header = "".join(f'<th class="{"" if i == 0 or c in _TEXT else "n"}">{escape(h)}</th>'
                     for i, (c, h) in enumerate(zip(result["columns"], head)))
    facts = " · ".join(f"{escape(k)}: {escape(v)}" for k, v in about if k != LABELS[lang]["file.about"])
    notes = "".join(f"<li>{escape(v)}</li>" for k, v in about if k == LABELS[lang]["file.about"])
    return (
        f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
        '<style>@page{size:A4 landscape;margin:14mm}body{font:11px Arial,sans-serif;color:#17243a}'
        'h1{font-size:22px;margin:0 0 6px}p{margin:0 0 14px;color:#53647a}'
        'table{border-collapse:collapse;width:100%}thead{display:table-header-group}'
        'th{text-align:left;border-bottom:2px solid #243e64;padding:7px}'
        'td{padding:6px 7px;border-bottom:1px solid #dce3eb;overflow-wrap:anywhere}'
        '.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}'
        'tr{break-inside:avoid}tfoot td{font-weight:bold;border-top:2px solid #243e64}tfoot{display:table-row-group}'
        'ul{margin:14px 0 0;padding-left:16px;color:#53647a}</style></head>'
        f"<body><h1>{escape(title)}</h1><p>{facts}</p><table><thead><tr>{header}</tr></thead><tbody>"
        + "".join(line(r) for r in rows) + "</tbody>" + (f"<tfoot>{line(total)}</tfoot>" if total else "")
        + f"</table><ul>{notes}</ul></body></html>")


async def export_pdf(result: dict, title: str, lang: str) -> dict:
    from playwright.async_api import async_playwright

    if len(result["rows"]) > MAX_PDF_ROWS:
        raise ValueError("Too many rows for a PDF")
    async with _pdf_turn, async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await browser.new_context(java_script_enabled=False, offline=True)
            page = await context.new_page()
            await page.route("**/*", lambda route: route.abort())
            await page.set_content(pdf_html(result, title, lang), wait_until="domcontentloaded", timeout=15000)
            raw = await page.pdf(print_background=True, prefer_css_page_size=True)
        finally:
            await browser.close()
    return _file(result, "pdf", "application/pdf", raw)
