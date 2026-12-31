"""Attachment reading: invoices, packing lists, bills of lading, price lists and
depletion reports (PDF, Excel, CSV).

Deterministic only. Every extracted field carries its source (file, line or
row/column, and the exact text it came from). Money and quantities are exact
``Decimal`` values serialised as strings. Nothing is posted anywhere: the
result is a *draft for review* tagged with the module it belongs to
(cost check, order queue or receiving).

Reuses ``logistics/documents.py`` for document-type scoring and identifier
extraction (container numbers with ISO 6346 check digits, B/L, PO numbers),
and ``connectors/file_processor.py`` for PDF text.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

from app.connectors.file_processor import parse_pdf_document
from app.intelligence.wholesale_distribution.logistics.documents import (
    DocumentIntelligence, DocumentType,
)

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5_000

DOC_KINDS = ("invoice", "packing_list", "bill_of_lading", "price_list", "depletion_report", "unknown")
ROUTES = {
    "invoice": "cost_check",
    "price_list": "cost_check",
    "packing_list": "receiving",
    "bill_of_lading": "receiving",
    "depletion_report": "order_queue",
    "unknown": "none",
}

_LOGISTICS_MAP = {
    DocumentType.COMMERCIAL_INVOICE: "invoice",
    DocumentType.FREIGHT_INVOICE: "invoice",
    DocumentType.PACKING_LIST: "packing_list",
    DocumentType.BILL_OF_LADING: "bill_of_lading",
}


class AttachmentError(ValueError):
    """The file cannot be read safely; nothing was extracted."""


@dataclass
class ParsedFile:
    filename: str
    file_type: str            # pdf | spreadsheet | csv
    sha256: str
    text: str = ""
    rows: list = field(default_factory=list)      # [{"_row": n, col: value}]
    columns: list = field(default_factory=list)


@dataclass
class Extraction:
    filename: str
    sha256: str
    file_type: str
    doc_kind: str
    classification_confidence: float
    route_module: str
    fields: dict = field(default_factory=dict)        # name → value (JSON-safe)
    provenance: dict = field(default_factory=dict)    # name → {location, excerpt}
    items: list = field(default_factory=list)         # table lines, each with its source row
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["status"] = "pending_review"
        data["authorization"] = "none — extracted values are a draft pending human review"
        return data


# ── Reading ───────────────────────────────────────────────────────────────────

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise AttachmentError("Text encoding could not be read")


def _clean_col(name: object) -> str:
    return re.sub(r"\s+", " ", str(name or "")).strip()


def read_file(filename: str, data: bytes) -> ParsedFile:
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise AttachmentError("File is empty")
    if len(data) > MAX_BYTES:
        raise AttachmentError("File is larger than 10 MB")
    safe_name = Path(str(filename or "attachment")).name[:255]
    suffix = Path(safe_name).suffix.lower()
    digest = hashlib.sha256(data).hexdigest()

    if suffix == ".pdf":
        if not bytes(data[:5]).startswith(b"%PDF"):
            raise AttachmentError("File is not a PDF")
        text = parse_pdf_document(bytes(data))
        if text.startswith("[PDF parse error"):
            raise AttachmentError("PDF text could not be read")
        return ParsedFile(safe_name, "pdf", digest, text=text)
    if suffix in (".txt", ".eml"):
        return ParsedFile(safe_name, "pdf", digest, text=_decode(bytes(data)))
    if suffix == ".csv":
        reader = csv.reader(io.StringIO(_decode(bytes(data))))
        table = [r for r in reader]
        return _from_table(safe_name, "csv", digest, table)
    if suffix in (".xlsx", ".xls"):
        try:
            import pandas as pd
            df = pd.read_excel(io.BytesIO(bytes(data)), header=None, dtype=str)
        except Exception as exc:
            raise AttachmentError("Spreadsheet could not be read") from exc
        table = [["" if (v is None or str(v) == "nan") else str(v) for v in row]
                 for row in df.itertuples(index=False)]
        return _from_table(safe_name, "spreadsheet", digest, table)
    raise AttachmentError("Unsupported file type (use PDF, Excel or CSV)")


def _from_table(name: str, ftype: str, digest: str, table: list[list[str]]) -> ParsedFile:
    # Header = first row with at least two non-empty cells.
    header_idx = next((i for i, r in enumerate(table[:20])
                       if sum(1 for c in r if str(c).strip()) >= 2), None)
    if header_idx is None:
        raise AttachmentError("No table header found")
    columns = [_clean_col(c) for c in table[header_idx]]
    rows = []
    for offset, raw in enumerate(table[header_idx + 1: header_idx + 1 + MAX_ROWS]):
        if not any(str(c).strip() for c in raw):
            continue
        row = {"_row": header_idx + offset + 2}   # 1-based, as a spreadsheet shows it
        for col, val in zip(columns, raw):
            if col:
                row[col] = str(val).strip()
        rows.append(row)
    text = "\n".join(" ".join(str(c) for c in r) for r in table[: header_idx + 1 + 200])
    return ParsedFile(name, ftype, digest, text=text, rows=rows, columns=columns)


# ── Numbers ───────────────────────────────────────────────────────────────────

def to_decimal(value: object) -> Optional[Decimal]:
    """Exact parse of '1,234.50', '$12', '€ 9.90', '1.234,50'. None if unclear."""
    s = str(value or "").strip()
    s = re.sub(r"[\s$€£]|USD|EUR|MXN", "", s, flags=re.I)
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d{1,4})?", s):      # 1.234,50
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d+,\d{1,2}", s):                        # 12,50
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", s):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def _currency(text: str) -> Optional[str]:
    up = text.upper()
    found = [c for c, marks in (("USD", ("USD", "US$")), ("EUR", ("EUR", "€")),
                                ("MXN", ("MXN",)), ("GBP", ("GBP", "£"))) if any(m in up for m in marks)]
    if len(found) == 1:
        return found[0]
    if not found and "$" in text:
        return "USD"
    return None   # none or several: do not guess


# ── Classification ────────────────────────────────────────────────────────────

_PRICE_WORDS = ("price list", "lista de precios", "fob price", "price per case", "precio por caja",
                "pricing", "tarifa")
_DEPLETION_WORDS = ("depletion", "depletions", "agotamiento", "cases sold", "cajas vendidas",
                    "sell-through", "ventas por cuenta")
_INVOICE_WORDS = ("invoice", "factura")

_COL_ALIASES = {
    "sku": ("sku", "item", "item code", "item #", "code", "codigo", "código", "product code"),
    "product": ("product", "description", "producto", "descripcion", "descripción", "item name", "wine", "brand"),
    "price": ("price", "fob", "fob price", "case price", "price per case", "unit price", "precio",
              "precio por caja", "cost", "costo"),
    "account": ("account", "retailer", "customer", "outlet", "cliente", "cuenta", "store"),
    "cases": ("cases", "cases sold", "qty", "quantity", "depletions", "cajas", "cantidad", "units"),
    "period": ("period", "month", "periodo", "mes", "date", "fecha"),
}


def _find_col(columns: list[str], key: str) -> Optional[str]:
    lowered = {c.lower(): c for c in columns if c}
    for alias in _COL_ALIASES[key]:
        if alias in lowered:
            return lowered[alias]
    for alias in _COL_ALIASES[key]:
        for low, orig in lowered.items():
            if alias in low:
                return orig
    return None


def classify(parsed: ParsedFile) -> tuple[str, float]:
    low = f"{parsed.filename}\n{parsed.text}".lower()
    if parsed.rows:
        cols = parsed.columns
        if _find_col(cols, "price") and (_find_col(cols, "sku") or _find_col(cols, "product")):
            if not any(w in low for w in _DEPLETION_WORDS):
                return "price_list", 0.85
        if _find_col(cols, "cases") and _find_col(cols, "account"):
            return "depletion_report", 0.85 if any(w in low for w in _DEPLETION_WORDS) else 0.7
    if any(w in low for w in _DEPLETION_WORDS):
        return "depletion_report", 0.6
    if any(w in low for w in _PRICE_WORDS):
        return "price_list", 0.6
    doc_type, conf = DocumentIntelligence().classify(parsed.text, parsed.filename)
    if doc_type in _LOGISTICS_MAP:
        return _LOGISTICS_MAP[doc_type], float(conf)
    if any(w in low for w in _INVOICE_WORDS):
        return "invoice", 0.55
    return "unknown", 0.0


# ── Extraction ────────────────────────────────────────────────────────────────

_INV_NO_RE = re.compile(r"\b(?:invoice|factura)[ \t]{0,5}(?:no\.?|number|#|n[uú]m(?:ero)?\.?)[ \t:#]{0,5}([A-Z0-9][A-Z0-9-]{2,24})", re.I)
_TOTAL_RE = re.compile(
    r"\b(?:invoice\s{1,5}total|grand\s{1,5}total|total\s{1,5}due|amount\s{1,5}due|balance\s{1,5}due|"
    r"total\s{1,5}a\s{1,5}pagar|importe\s{1,5}total|total)\b[^\d\n]{0,30}"
    r"((?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d{2}))", re.I)
_DATE_RE = re.compile(r"\b(?:invoice\s{1,5}date|date|fecha)[\s:]{0,5}(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})", re.I)
_VESSEL_RE = re.compile(r"\b(?:vessel|buque)(?:\s{1,3}name)?[\s:]{1,5}([A-Z][A-Z0-9 .-]{2,40})", re.I)
_POL_RE = re.compile(r"\bport\s{1,3}of\s{1,3}loading[\s:]{1,5}([A-Za-z][A-Za-z ,.-]{2,40})", re.I)
_POD_RE = re.compile(r"\bport\s{1,3}of\s{1,3}discharge[\s:]{1,5}([A-Za-z][A-Za-z ,.-]{2,40})", re.I)
_TOTAL_CASES_RE = re.compile(r"\btotal\s{1,5}(?:cases|cartons|cajas|ctns)[\s:]{0,5}(\d[\d,]{0,9})", re.I)
_GROSS_RE = re.compile(r"\bgross\s{1,3}weight[\s:]{0,5}(\d[\d,]{0,9}(?:\.\d+)?)\s{0,3}(kg|kgs|lb|lbs)?", re.I)
_TEXT_PRICE_LINE_RE = re.compile(r"^\s*(.{3,80}?)\s+(?:US)?\$?\s?(\d{1,6}(?:,\d{3})*\.\d{2})\s*$")


def _locate(text: str, needle: str) -> dict:
    for i, line in enumerate(text.splitlines(), 1):
        if needle and needle.lower() in line.lower():
            return {"location": f"line {i}", "excerpt": line.strip()[:200]}
    return {"location": "document text", "excerpt": needle[:200]}


def _put(ex: Extraction, text: str, name: str, value, needle: Optional[str] = None) -> None:
    if value in (None, "", [], {}):
        return
    ex.fields[name] = value
    ex.provenance[name] = {"file": ex.filename, **_locate(text, needle or str(value))}


def _first(rx: re.Pattern, text: str) -> Optional[re.Match]:
    return rx.search(text)


def _extract_text_doc(parsed: ParsedFile, ex: Extraction) -> None:
    text = parsed.text
    logi = DocumentIntelligence().extract(text, doc_id=parsed.sha256[:12], hint=parsed.filename).fields
    for name in ("container_numbers", "po_numbers", "seal_numbers", "lots"):
        for value in logi.get(name) or []:
            ex.fields.setdefault(name, []).append(value)
            ex.provenance.setdefault(name, []).append({"file": ex.filename, "value": value, **_locate(text, value)})
    if logi.get("invalid_container_numbers"):
        ex.warnings.append("Some container numbers failed the ISO 6346 check digit and were left out")

    if ex.doc_kind == "invoice":
        m = next((m for m in _INV_NO_RE.finditer(text) if re.search(r"\d", m.group(1))), None)
        if m:
            _put(ex, text, "invoice_number", m.group(1).upper(), m.group(0))
        m = _first(_DATE_RE, text)
        if m:
            _put(ex, text, "invoice_date", m.group(1), m.group(0))
        totals = list(_TOTAL_RE.finditer(text))
        if totals:
            m = totals[-1]   # the last "total" on an invoice is the amount due
            amount = to_decimal(m.group(1))
            if amount is not None:
                _put(ex, text, "total_amount", str(amount), m.group(0))
        else:
            ex.warnings.append("No invoice total found; enter it by hand before the cost check")
        cur = _currency(text)
        if cur:
            needle = cur if cur in text.upper() else {"USD": "$", "EUR": "€", "GBP": "£"}.get(cur, cur)
            _put(ex, text, "currency", cur, needle)
        else:
            ex.warnings.append("Currency not stated clearly; confirm before comparing costs")
    elif ex.doc_kind == "bill_of_lading":
        if logi.get("bol_number"):
            _put(ex, text, "bol_number", logi["bol_number"])
        for name, rx in (("vessel", _VESSEL_RE), ("port_of_loading", _POL_RE), ("port_of_discharge", _POD_RE)):
            m = _first(rx, text)
            if m:
                _put(ex, text, name, m.group(1).strip(), m.group(0))
        for label, value in (logi.get("dates") or {}).items():
            if label == "date":
                continue
            _put(ex, text, f"date_{label.replace(' ', '_')}", value)
    elif ex.doc_kind == "packing_list":
        m = _first(_TOTAL_CASES_RE, text)
        if m:
            _put(ex, text, "total_cases", str(to_decimal(m.group(1))), m.group(0))
        elif logi.get("quantities_cases"):
            ex.warnings.append("No 'total cases' line; case counts per line are listed for review")
            _put(ex, text, "case_quantities", [str(q) for q in logi["quantities_cases"]])
        m = _first(_GROSS_RE, text)
        if m:
            _put(ex, text, "gross_weight", f"{to_decimal(m.group(1))} {(m.group(2) or '').lower()}".strip(), m.group(0))
    elif ex.doc_kind == "price_list":
        cur = _currency(text)
        for i, line in enumerate(text.splitlines(), 1):
            m = _TEXT_PRICE_LINE_RE.match(line)
            if m:
                ex.items.append({"product": m.group(1).strip(), "price": str(to_decimal(m.group(2))),
                                 "currency": cur, "source": {"file": ex.filename, "location": f"line {i}",
                                                             "excerpt": line.strip()[:200]}})
        if not ex.items:
            ex.warnings.append("No price lines recognised in the text")


def _extract_rows(parsed: ParsedFile, ex: Extraction) -> None:
    cols = parsed.columns
    if ex.doc_kind == "price_list":
        c_sku, c_prod, c_price = _find_col(cols, "sku"), _find_col(cols, "product"), _find_col(cols, "price")
        cur = _currency(parsed.text) or _currency(c_price or "")
        for row in parsed.rows:
            price = to_decimal(row.get(c_price, "")) if c_price else None
            if price is None:
                if any(v for k, v in row.items() if k != "_row"):
                    ex.warnings.append(f"Row {row['_row']}: price '{row.get(c_price, '')}' is not a number; skipped")
                continue
            ex.items.append({
                "sku": row.get(c_sku, "") if c_sku else "",
                "product": row.get(c_prod, "") if c_prod else "",
                "price": str(price), "currency": cur,
                "source": {"file": ex.filename, "location": f"row {row['_row']}, column '{c_price}'"},
            })
        ex.fields["line_count"] = len(ex.items)
        ex.provenance["line_count"] = {"file": ex.filename, "location": "all price rows"}
        if cur is None:
            ex.warnings.append("Currency not stated; confirm before comparing costs")
    elif ex.doc_kind == "depletion_report":
        c_acc, c_cases = _find_col(cols, "account"), _find_col(cols, "cases")
        c_prod = _find_col(cols, "product") or _find_col(cols, "sku")
        c_period = _find_col(cols, "period")
        totals: dict[str, Decimal] = {}
        for row in parsed.rows:
            cases = to_decimal(row.get(c_cases, "")) if c_cases else None
            if cases is None:
                ex.warnings.append(f"Row {row['_row']}: cases '{row.get(c_cases, '')}' is not a number; skipped")
                continue
            product = row.get(c_prod, "") if c_prod else ""
            ex.items.append({
                "account": row.get(c_acc, "") if c_acc else "", "product": product,
                "cases": str(cases), "period": row.get(c_period, "") if c_period else "",
                "source": {"file": ex.filename, "location": f"row {row['_row']}, column '{c_cases}'"},
            })
            totals[product] = totals.get(product, Decimal("0")) + cases
        ex.fields["cases_by_product"] = {k: str(v) for k, v in totals.items()}
        ex.fields["total_cases"] = str(sum(totals.values(), Decimal("0")))
        ex.provenance["total_cases"] = {"file": ex.filename, "location": f"sum of column '{c_cases}'"}
        ex.provenance["cases_by_product"] = {"file": ex.filename, "location": f"sum of column '{c_cases}' by product"}
    else:
        # Invoice/packing list delivered as a spreadsheet: read identifiers from its text.
        _extract_text_doc(parsed, ex)


def extract_attachment(filename: str, data: bytes) -> Extraction:
    parsed = read_file(filename, data)
    kind, conf = classify(parsed)
    ex = Extraction(
        filename=parsed.filename, sha256=parsed.sha256, file_type=parsed.file_type,
        doc_kind=kind, classification_confidence=round(conf, 2), route_module=ROUTES[kind],
    )
    if kind == "unknown":
        ex.warnings.append("Document type not recognised; nothing extracted")
        return ex
    if parsed.rows and kind in ("price_list", "depletion_report"):
        _extract_rows(parsed, ex)
    else:
        _extract_text_doc(parsed, ex)
    if not ex.fields and not ex.items:
        ex.warnings.append("No fields could be read; review the original file")
    return ex
