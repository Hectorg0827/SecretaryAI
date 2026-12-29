"""Exports contain precisely the columns/rows of the authorized preview."""
import base64
import csv
import io

from openpyxl import Workbook


def _safe(v):
    if not isinstance(v, str):
        return v
    # Force untrusted spreadsheet strings to be treated as text.
    return "'" + v if v.lstrip().startswith(("=", "+", "-", "@")) and not _numeric(v) else v


def _numeric(v: str) -> bool:
    # Do not turn negative sales into text, but only allow exact plain numbers.
    import re
    return bool(re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", v))


def export_report(result: dict, kind: str) -> dict:
    rows = [result["columns"], *result["rows"]]
    if kind == "csv":
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        for row in rows:
            writer.writerow([_safe(v) for v in row])
        raw = out.getvalue().encode("utf-8-sig")
        mime = "text/csv;charset=utf-8"
    elif kind == "xlsx":
        book = Workbook()
        sheet = book.active
        sheet.title = "Report"
        for row in rows:
            sheet.append(row)
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  # Never evaluate a customer/product label as a formula.
        metadata = book.create_sheet("Source")
        for key in ("source", "as_of", "currency", "scope", "accounting_reconciled"):
            metadata.append([key, result.get(key)])
        out = io.BytesIO()
        book.save(out)
        raw = out.getvalue()
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        raise ValueError("Unsupported export")
    return {"filename": "lionbi-report." + kind, "mime": mime,
            "content_base64": base64.b64encode(raw).decode("ascii")}
