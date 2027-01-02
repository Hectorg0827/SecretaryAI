"""The organized order sheet as an Excel file: catalog names and item numbers, ready to type in."""
from __future__ import annotations

import io
from decimal import Decimal
from typing import Any, Iterable, Mapping

HEAD = ["Order", "Customer", "Address", "PO number", "Came from", "Wanted by", "What they wrote", "Product (catalog name)", "Item number",
        "Quantity", "Price on order", "Our price", "Price to use", "Line total", "Check before entering"]
WIDTHS = [7, 30, 38, 14, 12, 12, 34, 40, 16, 10, 12, 12, 12, 13, 48]
SOURCES = {"email": "Email", "rep": "Sales rep", "phone": "Phone", "shopify": "Shopify", "manual": "Typed in"}


def _safe(value: Any) -> Any:
    """Outside text must never run as a formula when the sheet is opened."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _number(value: Any) -> Any:
    return Decimal(str(value)) if value not in (None, "") else None


def order_sheet(orders: Iterable[Mapping[str, Any]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    book = Workbook()
    sheet = book.active
    sheet.title = "Orders"
    sheet.append(HEAD)
    for cell, width in zip(sheet[1], WIDTHS):
        cell.font, cell.fill = Font(name="Arial", bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.column_dimensions[cell.column_letter].width = width
    look = PatternFill("solid", fgColor="FFF4CE")
    for number, order in enumerate(orders, start=1):
        match = order.get("match_result") or {}
        customer = match.get("customer") or {}
        name = customer.get("name") or f"CHECK: {customer.get('asked') or order.get('account_name') or 'customer not known'}"
        general = [p for p in (customer.get("note") if customer.get("status") != "matched" else "", match.get("repeat")) if p]
        if (order.get("asked") or {}).get("picked") and order.get("notes"):
            general.append(f"Note: {order['notes']}")
        lines = [line for line in match.get("lines") or [] if not line.get("removed")]
        for n, line in enumerate(lines or [{}]):
            checks = [*(general if n == 0 else []), *(line.get("issues") or ([] if line else ["No products could be read"]))]
            sheet.append([
                number, _safe(name), _safe(customer.get("address")), _safe(order.get("po_number")),
                SOURCES.get(str(order.get("source")), _safe(order.get("source"))) if not order.get("assigned_rep_id") else "Sales rep",
                str(order.get("requested_date") or ""), _safe(line.get("asked")), _safe(line.get("item_name") or ("CHECK" if line else "")),
                _safe(line.get("sku")), _number(line.get("qty")), _number(line.get("their_price")), _number(line.get("our_price")),
                _number(line.get("price")), None, _safe("; ".join(checks))])
            row = sheet.max_row
            sheet.cell(row, 14).value = f'=IF(OR(J{row}="",M{row}=""),"",ROUND(J{row}*M{row},2))'
            for cell in sheet[row]:
                cell.font, cell.alignment = Font(name="Arial"), Alignment(wrap_text=True, vertical="top")
                if checks:
                    cell.fill = look
            for column in (11, 12, 13, 14):
                sheet.cell(row, column).number_format = '"$"#,##0.00'
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = f"A1:O{max(1, sheet.max_row)}"
    sheet.page_setup.orientation, sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = "landscape", 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_title_rows = "1:1"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
