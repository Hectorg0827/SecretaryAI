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


def _filename(result: dict, kind: str) -> str:
    stem = {"open_invoices_only_not_ledger_ar": "lionbi-open-invoice-aging-not-ledger-ar",
            "open_bills_only_not_ledger_ap": "lionbi-open-bill-aging-not-ledger-ap",
            "product_lines_current_purchase_cost_estimate": "lionbi-estimated-product-line-profit-not-ledger",
            "active_items_gross_billed_units_30_completed_days": "lionbi-billed-stock-cover-estimate",
            "active_items_current_purchase_cost_estimate": "lionbi-estimated-inventory-value-not-ledger"}.get(result.get("basis"), "lionbi-report")
    return stem + "." + kind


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
        for key in ("source", "as_of", "currency", "scope", "accounting_reconciled", "basis", "aging_date", "start", "end", "uom"):
            metadata.append([key, result.get(key)])
        out = io.BytesIO()
        book.save(out)
        raw = out.getvalue()
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        raise ValueError("Unsupported export")
    return {"filename": _filename(result, kind), "mime": mime,
            "content_base64": base64.b64encode(raw).decode("ascii")}


def pdf_html(result: dict) -> str:
    """Local-only printable table. All provider/customer text is escaped."""
    from html import escape

    def safe(value):
        return escape("—" if value is None else str(value), quote=True)

    headers = "".join("<th>" + safe(c.replace("_", " ").title()) + "</th>" for c in result["columns"])
    body = "".join("<tr>" + "".join("<td>" + safe(v) + "</td>" for v in row) + "</tr>" for row in result["rows"])
    source = " · ".join(safe(result.get(k)) for k in ("source", "as_of", "currency", "scope"))
    if result.get("basis") == "open_invoices_only_not_ledger_ar":
        source += " · Open invoices only, not ledger AR · Aging date: " + safe(result.get("aging_date"))
    if result.get("basis") == "open_bills_only_not_ledger_ap":
        source += " · Open bills only, not ledger AP · Aging date: " + safe(result.get("aging_date"))
    if result.get("basis") == "product_lines_current_purchase_cost_estimate":
        source += " · Product lines only; current purchase cost estimate; excludes document adjustments; not ledger COGS"
    if result.get("basis") == "active_items_gross_billed_units_30_completed_days":
        source += " · Gross billed units, not shipments · " + safe(result.get("start")) + " to " + safe(result.get("end")) + " · " + safe(result.get("uom"))
    if result.get("basis") == "active_items_current_purchase_cost_estimate":
        source += " · Current purchase cost estimate, not ledger inventory value · " + safe(result.get("uom"))
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
        '<style>@page{size:A4 landscape;margin:14mm}body{font:11px Arial,sans-serif;color:#17243a}'
        'h1{font-size:22px;color:#142740;margin:0 0 8px}p{margin:0 0 12px;color:#53647a}'
        'table{border-collapse:collapse;width:100%;table-layout:fixed}thead{display:table-header-group}'
        'th{text-align:left;background:#e9eff6;border-bottom:2px solid #243e64;padding:7px}'
        'td{padding:6px;border-bottom:1px solid #dce3eb;overflow-wrap:anywhere}'
        'tr{break-inside:avoid}tr:nth-child(even){background:#f6f8fa}</style></head>'
        '<body><h1>Lion BI | Business report</h1><p>' + source +
        ' · Not reconciled to general ledger</p><table><thead><tr>' + headers +
        '</tr></thead><tbody>' + body + '</tbody></table></body></html>'
    )


async def export_pdf(result: dict) -> dict:
    """Render a bounded, permission-scoped PDF; no remote resources or scripts."""
    from playwright.async_api import async_playwright

    if len(result["rows"]) > 1000:
        raise ValueError("Too many PDF rows")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await browser.new_context(java_script_enabled=False, offline=True)
            try:
                page = await context.new_page()
                async def deny_request(route):
                    await route.abort()
                await page.route("**/*", deny_request)
                await page.set_content(pdf_html(result), wait_until="domcontentloaded", timeout=15000)
                raw = await page.pdf(print_background=True, prefer_css_page_size=True)
            finally:
                await context.close()
        finally:
            await browser.close()
    return {"filename": _filename(result, "pdf"), "mime": "application/pdf",
            "content_base64": base64.b64encode(raw).decode("ascii")}
