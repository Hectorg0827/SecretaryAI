"""Turn warehouse / sub-distributor reports into usable records.

Covers the two report kinds importers receive in a shared folder:

* inventory reports (stock on hand per SKU / lot / warehouse), and
* depletion reports (cases a sub-distributor sold to retail accounts).

Input is CSV/Excel rows or text extracted from a PDF. Quantities become exact
``Decimal`` strings ("1,234", "(12)", "12.0" and "-5" are understood). Rows
that cannot be read are counted in ``warnings`` and never guessed. PDF lines
are marked ``needs_review`` because layout extraction is imperfect. File
contents are untrusted data: nothing here executes or interprets instructions.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

MAX_RECORDS = 20_000

_COMMON = {
    "sku": "sku", "item number": "sku", "item #": "sku", "item no": "sku", "item code": "sku",
    "product code": "sku", "upc": "sku", "part number": "sku", "supplier sku": "sku", "code": "sku",
    "item": "product_name", "product": "product_name", "product name": "product_name",
    "item name": "product_name", "description": "product_name", "brand": "brand",
    "warehouse": "location", "location": "location", "site": "location", "bin": "location",
    "lot": "lot_code", "lot #": "lot_code", "lot number": "lot_code", "batch": "lot_code",
    "lot code": "lot_code", "vintage": "vintage",
    "uom": "uom", "unit": "uom", "units of measure": "uom",
}

_INVENTORY = dict(_COMMON, **{
    "qty": "quantity", "quantity": "quantity", "on hand": "quantity", "qty on hand": "quantity",
    "on hand qty": "quantity", "cases on hand": "quantity", "stock": "quantity", "total qty": "quantity",
    "units": "quantity", "available": "available", "qty available": "available",
    "committed": "committed", "allocated": "committed", "on hold": "on_hold", "hold": "on_hold",
    "expiry": "expiry_date", "expiration": "expiry_date", "expiry date": "expiry_date",
    "best before": "expiry_date", "as of": "as_of", "date": "as_of",
})

_DEPLETION = dict(_COMMON, **{
    "account": "account_name", "account name": "account_name", "customer": "account_name",
    "retailer": "account_name", "outlet": "account_name", "store": "account_name",
    "account #": "account_id", "account id": "account_id", "customer id": "account_id",
    "premise": "premise", "channel": "premise", "on/off premise": "premise",
    "state": "state", "city": "city", "rep": "sales_rep", "salesperson": "sales_rep",
    "depletions": "quantity", "depletion": "quantity", "cases depleted": "quantity",
    "cases sold": "quantity", "qty sold": "quantity", "quantity sold": "quantity", "cases": "quantity",
    "qty": "quantity", "quantity": "quantity", "9l cases": "quantity_9l",
    "period": "period", "month": "period", "invoice date": "period", "date": "period",
    "week ending": "period", "distributor": "distributor", "wholesaler": "distributor",
})

_DATE_IN_NAME = re.compile(r"(20\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])")
_AS_OF_TEXT = re.compile(r"as\s+of[:\s]+(20\d{2}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/20\d{2})", re.I)
_PDF_LINE = re.compile(
    r"^(?P<sku>[A-Z0-9][A-Z0-9._/-]{2,30})\s+(?P<desc>.*?\S)\s+(?P<qty>\(?-?[\d,]+(?:\.\d+)?\)?)\s*$")


def parse_quantity(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("$", "")
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    try:
        q = Decimal(text)
    except InvalidOperation:
        return None
    if not q.is_finite():
        return None
    return -q if negative else q


def _parse_date(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    m = re.match(r"^(20\d{2})-(\d{2})-(\d{2})", text)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return None
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(20\d{2})$", text)
    if m:
        try:
            return date(int(m[3]), int(m[1]), int(m[2])).isoformat()
        except ValueError:
            return None
    return None


def report_as_of(filename: str, raw_text: str = "") -> Optional[str]:
    m = _AS_OF_TEXT.search(raw_text or "")
    if m:
        d = _parse_date(m[1])
        if d:
            return d
    m = _DATE_IN_NAME.search(Path(filename).stem)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return None
    return None


def _map_row(row: dict, column_map: dict[str, str]) -> dict:
    out: dict = {}
    for raw_key, value in row.items():
        canonical = column_map.get(str(raw_key).lower().strip())
        if canonical and canonical not in out:
            out[canonical] = str(value).strip() if value is not None else ""
    return out


def _clean_text(value: Any, limit: int = 200) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(value or "")).strip()[:limit]


def parse_supply_rows(rows: list[dict], report_type: str, filename: str,
                      raw_text: str = "") -> dict:
    """Structured records for an inventory or depletion report."""
    if report_type not in ("inventory", "depletion_report"):
        return {"records": [], "warnings": [], "as_of": None}
    column_map = _INVENTORY if report_type == "inventory" else _DEPLETION
    as_of = report_as_of(filename, raw_text)
    records: list[dict] = []
    skipped = 0
    for row in rows[:MAX_RECORDS]:
        mapped = _map_row(row, column_map)
        if not (mapped.get("sku") or mapped.get("product_name")):
            skipped += 1
            continue
        qty = parse_quantity(mapped.get("quantity"))
        if qty is None and report_type == "depletion_report" and mapped.get("quantity_9l"):
            qty = parse_quantity(mapped.get("quantity_9l"))
            mapped["uom"] = mapped.get("uom") or "9L case"
        if qty is None:
            skipped += 1
            continue
        rec = {
            "sku": _clean_text(mapped.get("sku"), 120),
            "product_name": _clean_text(mapped.get("product_name")),
            "quantity": str(qty),
            "uom": _clean_text(mapped.get("uom") or "case", 40),
            "source_file": filename,
            "source_system": "warehouse_report" if report_type == "inventory" else "distributor_depletion_report",
            "as_of": as_of,
            "accounting_reconciled": False,
        }
        if report_type == "inventory":
            for k in ("available", "committed", "on_hold"):
                q = parse_quantity(mapped.get(k))
                if q is not None:
                    rec[k] = str(q)
            rec["location"] = _clean_text(mapped.get("location"), 120)
            rec["lot_code"] = _clean_text(mapped.get("lot_code"), 120)
            exp = _parse_date(mapped.get("expiry_date"))
            if exp:
                rec["expiry_date"] = exp
            if not as_of:
                rec["as_of"] = _parse_date(mapped.get("as_of"))
            if qty < 0:
                rec["warning"] = "negative_on_hand"
        else:
            rec.update({
                "account_name": _clean_text(mapped.get("account_name")),
                "account_id": _clean_text(mapped.get("account_id"), 120),
                "premise": _clean_text(mapped.get("premise"), 40),
                "state": _clean_text(mapped.get("state"), 40),
                "distributor": _clean_text(mapped.get("distributor")),
                "period": _parse_date(mapped.get("period")) or _clean_text(mapped.get("period"), 40),
            })
        records.append(rec)
    warnings = []
    if skipped:
        warnings.append(f"{skipped} row(s) had no product or no readable quantity and were skipped")
    if len(rows) > MAX_RECORDS:
        warnings.append(f"Only the first {MAX_RECORDS} rows were read")
    if not as_of and not any(r.get("as_of") for r in records):
        warnings.append("Report date not found; freshness unknown")
    return {"records": records, "warnings": warnings, "as_of": as_of}


def parse_supply_pdf_text(raw_text: str, report_type: str, filename: str) -> dict:
    """Best-effort table lines from PDF text: '<SKU> <description> <qty>'."""
    rows = []
    for line in (raw_text or "").splitlines()[:MAX_RECORDS]:
        m = _PDF_LINE.match(line.strip())
        if not m:
            continue
        if parse_quantity(m["qty"]) is None or m["sku"].lower() in ("sku", "item", "total"):
            continue
        rows.append({"sku": m["sku"], "description": m["desc"], "quantity": m["qty"]})
    result = parse_supply_rows(rows, report_type, filename, raw_text)
    for r in result["records"]:
        r["needs_review"] = True
        r["extraction"] = "pdf_text_line"
    if not rows:
        result["warnings"].append("No table lines could be read from this PDF")
    return result
