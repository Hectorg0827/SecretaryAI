"""Turn a price list the company already has into product cards.

Accepts Excel (.xlsx), CSV, text pasted from a spreadsheet, or QuickBooks
items. Column names are matched in English and Spanish; size, pack and
alcohol are also read from product names such as "La Fuerza 12/750ml 14%".
The result is always a preview: every value says where it came from, and
nothing is saved until a person accepts it. File text is untrusted data and
is never executed, evaluated or sent to a model.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Optional

MAX_ROWS = 5000
MAX_COLUMNS = 60
MAX_BYTES = 10 * 1024 * 1024


class ImportFileError(ValueError):
    """The file cannot be read as a product list."""


def fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value if value is not None else ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    return " ".join(re.sub(r"[^a-z0-9%#$]+", " ", text).split())


# Longest match wins, so "price per case" is not read as "case".
ALIASES: dict[str, tuple[str, ...]] = {
    "sku": ("sku", "item code", "item number", "item no", "item #", "product code", "code", "codigo", "codigo de producto",
            "item", "articulo", "referencia", "ref", "product number"),
    "name": ("name", "product", "product name", "description", "item description", "item name", "wine", "nombre",
             "producto", "descripcion", "nombre del producto", "product service name", "sales description"),
    "brand": ("brand", "marca", "winery", "bodega", "brand name"),
    "supplier_ref": ("supplier", "vendor", "proveedor", "suplidor", "preferred vendor", "supplier name", "vendor name"),
    "tax_class": ("type", "category", "class", "product type", "tipo", "categoria", "clase", "tipo de producto"),
    "abv_pct": ("abv", "alcohol", "alc", "alcohol %", "abv %", "% abv", "alc %", "% alc", "alc vol", "grado alcoholico",
                "graduacion", "grados", "% alcohol"),
    "bottle_ml": ("size", "bottle size", "unit size", "ml", "tamano", "tamano botella", "volume", "volumen", "formato",
                  "contenido", "size ml", "bottle ml"),
    "bottles_per_case": ("pack", "bottles per case", "units per case", "case pack", "pack size", "btl case", "btls cs",
                         "bottles case", "botellas por caja", "unidades por caja", "und caja", "empaque", "unidades"),
    "origin_country": ("country", "origin", "country of origin", "pais", "origen", "pais de origen"),
    "fob_per_case": ("fob", "fob price", "fob case", "fob per case", "precio fob", "fob usd", "costo fob", "fob caja",
                     "case cost", "cost per case", "cost case", "costo por caja", "costo caja"),
    "fob_per_bottle": ("fob bottle", "fob per bottle", "fob btl", "fob botella", "costo por botella", "bottle cost",
                       "cost per bottle"),
    "unit_cost": ("cost", "purchase cost", "costo", "unit cost"),
    "freight_per_case": ("freight", "freight per case", "freight case", "flete", "flete por caja", "shipping"),
    "price_per_bottle": ("bottle price", "price per bottle", "btl price", "price btl", "precio por botella",
                         "precio botella"),
    "unit_price": ("unit price", "precio unitario"),
    "sell_price_per_case": ("price", "case price", "price per case", "sales price", "sales price rate", "wholesale price",
                            "frontline", "list price", "precio", "precio por caja", "precio caja", "precio de venta"),
}
_LOOKUP = {alias: field for field, names in ALIASES.items() for alias in names}

_CLASS_WORDS = (
    ("sparkling_wine", ("sparkling", "cava", "champagne", "prosecco", "espumante", "espumoso", "cremant", "moscato d asti")),
    ("cider", ("cider", "sidra")),
    ("beer", ("beer", "cerveza", "lager", "ale", "ipa", "stout", "pilsner")),
    ("non_alcoholic", ("non alcoholic", "sin alcohol", "water", "agua", "coffee", "cafe", "juice", "jugo", "soda", "malta")),
    ("spirits", ("spirit", "spirits", "rum", "ron", "vodka", "gin", "ginebra", "tequila", "mezcal", "whisky", "whiskey",
                 "brandy", "cognac", "liqueur", "licor", "cordial", "bourbon", "scotch", "anis", "aguardiente", "pisco")),
    ("still_wine", ("wine", "vino", "tinto", "blanco", "rosado", "red", "white", "rose", "merlot", "cabernet", "malbec",
                    "tempranillo", "rioja", "chardonnay", "sauvignon", "pinot", "syrah", "garnacha", "port", "sangria")),
)
_COUNTRIES = {
    "DO": ("dominican republic", "republica dominicana", "dr", "rd", "dominicana"), "ES": ("spain", "espana"),
    "IT": ("italy", "italia"), "FR": ("france", "francia"), "PT": ("portugal",), "DE": ("germany", "alemania"),
    "CL": ("chile",), "AR": ("argentina",), "MX": ("mexico",), "US": ("usa", "united states", "estados unidos", "u s a", "domestic"),
    "GB": ("uk", "united kingdom", "scotland", "england", "escocia", "inglaterra", "reino unido"), "IE": ("ireland", "irlanda"),
    "AU": ("australia",), "NZ": ("new zealand", "nueva zelanda"), "ZA": ("south africa", "sudafrica"),
    "CA": ("canada",), "JP": ("japan", "japon"), "NL": ("netherlands", "holland", "holanda"), "PE": ("peru",),
    "CO": ("colombia",), "UY": ("uruguay",), "GT": ("guatemala",), "NI": ("nicaragua",), "CR": ("costa rica",),
    "HN": ("honduras",), "SV": ("el salvador",), "VE": ("venezuela",), "GY": ("guyana",), "TT": ("trinidad", "trinidad and tobago"),
    "BR": ("brazil", "brasil"), "GR": ("greece", "grecia"), "AT": ("austria",), "BE": ("belgium", "belgica"),
    "PL": ("poland", "polonia"), "SE": ("sweden", "suecia"), "HU": ("hungary", "hungria"),
}
_COUNTRY_LOOKUP = {name: code for code, names in _COUNTRIES.items() for name in names}


def number(value: Any) -> Optional[Decimal]:
    """Read "$1,234.50", "1.234,50", "12.5%" or a spreadsheet number exactly."""
    if value is None or isinstance(value, bool):
        return None
    text = re.sub(r"[^\d,.\-]", "", str(value))
    if not re.search(r"\d", text):
        return None
    if "," in text and "." in text:
        text = text.replace(",", "") if text.rfind(".") > text.rfind(",") else text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".") if re.search(r",\d{1,2}$", text) else text.replace(",", "")
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def country(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if re.fullmatch(r"[A-Za-z]{2}", text) and text.upper() in _COUNTRIES:
        return text.upper()
    return _COUNTRY_LOOKUP.get(fold(value))


def product_class(value: Any) -> Optional[str]:
    text = f" {fold(value)} "
    for name, words in _CLASS_WORDS:
        if any(f" {word} " in text for word in words):
            return name
    return None


def size_ml(value: Any, *, bare: bool = False) -> Optional[Decimal]:
    """'750ml', '1.75 L', '12 oz', '75cl'. ``bare`` accepts a plain number."""
    text = unicodedata.normalize("NFKD", str(value or "")).casefold().replace(",", ".")
    found = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(ml|cl|lt|ltr|liters?|litros?|l|oz)\b", text)
    if found:
        amount, unit = Decimal(found[1]), found[2]
        ml = amount if unit == "ml" else amount * 10 if unit == "cl" else amount * Decimal("29.5735") if unit == "oz" else amount * 1000
        return ml if 20 <= ml <= 100000 else None
    if bare:
        plain = number(value)
        if plain is not None and plain > 0:
            ml = plain if plain >= 20 else plain * 1000
            return ml if 20 <= ml <= 100000 else None
    return None


def pack_and_size(text: Any) -> tuple[Optional[int], Optional[Decimal]]:
    """'12/750ml', '6x1L', '24 x 12oz', '750ml/12', '12pk 750 ml'."""
    raw = unicodedata.normalize("NFKD", str(text or "")).casefold()
    unit = r"(?:ml|cl|lt|ltr|liters?|l|oz)\b"
    for pattern in (rf"\b(\d{{1,3}})\s*(?:/|x|pk|pack|-pack|ct|btls?)\s*(\d+(?:[.,]\d+)?\s*{unit})",
                    rf"(\d+(?:[.,]\d+)?\s*{unit})\s*(?:/|x)\s*(\d{{1,3}})\b(?!\s*{unit})"):
        found = re.search(pattern, raw)
        if found:
            pack, size = (found[1], found[2]) if found[1].isdigit() else (found[2], found[1])
            if 1 <= int(pack) <= 200:
                return int(pack), size_ml(size)
    return None, size_ml(raw)


def abv_from_text(text: Any) -> Optional[Decimal]:
    raw = str(text or "")
    found = re.search(r"(\d{1,2}(?:[.,]\d{1,2})?)\s*%", raw)
    if found:
        return number(found[1])
    found = re.search(r"\b(\d{2,3})\s*proof\b", raw, re.I)
    return Decimal(found[1]) / 2 if found else None


def abv(value: Any) -> Optional[Decimal]:
    amount = number(value)
    if amount is None or amount < 0:
        return None
    # Excel stores 12.5% as 0.125.
    if 0 < amount < 1 and "%" not in str(value):
        amount *= 100
    return amount if amount <= 100 else None


# ─── Reading files ───────────────────────────────────────────────────────────

def read_table(data: bytes, filename: str) -> list[list[Any]]:
    if len(data) > MAX_BYTES:
        raise ImportFileError("The file is larger than 10 MB")
    lower = filename.lower()
    if lower.endswith((".xlsx", ".xlsm")) or data[:4] == b"PK\x03\x04":
        return _read_xlsx(data)
    if lower.endswith(".xls"):
        raise ImportFileError("Old .xls files are not supported. In Excel choose File, Save As, and pick .xlsx or CSV")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return read_text(data.decode(encoding))
        except UnicodeDecodeError:
            continue
    raise ImportFileError("The file could not be read. Save it as Excel (.xlsx) or CSV")


def _read_xlsx(data: bytes) -> list[list[Any]]:
    import zipfile

    from openpyxl import load_workbook
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(info.file_size for info in archive.infolist()) > 150 * 1024 * 1024:
                raise ImportFileError("The workbook is too large when opened")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except ImportFileError:
        raise
    except Exception as exc:
        raise ImportFileError("The Excel file could not be opened") from exc
    best: list[list[Any]] = []
    try:
        for sheet in book.worksheets[:10]:
            rows = []
            for row in sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS):
                if any(cell not in (None, "") for cell in row):
                    rows.append(list(row))
                if len(rows) > MAX_ROWS + 50:
                    raise ImportFileError(f"The file has more than {MAX_ROWS} products. Split it and import each part")
            if _score_sheet(rows) > _score_sheet(best):
                best = rows
    finally:
        book.close()
    return best


def _score_sheet(rows: list[list[Any]]) -> int:
    return max((len(match_columns(row)) for row in rows[:20]), default=0) * 10000 + min(len(rows), 9999)


def read_text(text: str) -> list[list[Any]]:
    """CSV text, or cells pasted from a spreadsheet (tabs)."""
    text = text.replace("\x00", "")
    first = "\n".join(text.splitlines()[:5])
    delimiter = max(("\t", ";", "|", ","), key=lambda d: (first.count(d) > 0, first.count(d) if d != "," else first.count(d) - 0.5))
    rows = [[cell.strip() for cell in row[:MAX_COLUMNS]] for row in csv.reader(io.StringIO(text), delimiter=delimiter)
            if any(cell.strip() for cell in row)]
    if len(rows) > MAX_ROWS + 50:
        raise ImportFileError(f"More than {MAX_ROWS} products. Split the list and import each part")
    return rows


def match_columns(header: Iterable[Any]) -> dict[str, int]:
    """field -> column index. Exact names first, then the longest contained name."""
    cells = [fold(cell) for cell in header]
    found: dict[str, int] = {}
    for index, cell in enumerate(cells):
        field = _LOOKUP.get(cell)
        if field and field not in found:
            found[field] = index
    for index, cell in enumerate(cells):
        if index in found.values() or not cell or len(cell) > 60:
            continue
        hits = [(len(alias), field) for alias, field in _LOOKUP.items()
                if len(alias) >= 3 and f" {alias} " in f" {cell} " and field not in found]
        if hits:
            found[max(hits)[1]] = index
    return found


# ─── Rows to product cards ───────────────────────────────────────────────────

def _clean(value: Any, limit: int) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in str(value if value is not None else ""))
    if re.fullmatch(r"\d+\.0", text.strip()):  # Excel turns code 1001 into 1001.0
        text = text.strip()[:-2]
    return " ".join(text.split())[:limit]


def _text(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else f"{value.normalize():f}"


def card_from_row(row: Mapping[str, Any]) -> tuple[dict, dict[str, str]]:
    """One product card plus, for guessed fields, where the guess came from."""
    name = _clean(row.get("name"), 200)
    sku = _clean(row.get("sku"), 120) or name[:120]
    guessed: dict[str, str] = {}
    card: dict[str, Any] = {"sku": sku, "name": name or sku, "brand": _clean(row.get("brand"), 80),
                            "supplier_ref": _clean(row.get("supplier_ref"), 120)}
    pack_name, size_name = pack_and_size(name)
    pack_size, size_size = pack_and_size(row.get("bottle_ml"))
    pack = number(row.get("bottles_per_case"))
    if pack is None:
        in_pack, size_pack = pack_and_size(row.get("bottles_per_case"))
        pack, size_size = in_pack, size_size or size_pack
    if pack is None:
        pack = pack_size
    if pack is None and pack_name:
        pack, guessed["bottles_per_case"] = pack_name, "product name"
    size = size_ml(row.get("bottle_ml"), bare=True) if not pack_size else size_size
    size = size or size_size
    if size is None and size_name:
        size, guessed["bottle_ml"] = size_name, "product name"
    card["bottles_per_case"] = int(pack) if pack is not None and pack == int(pack) and 1 <= pack <= 1000 else None
    card["bottle_ml"] = _text(size)
    strength = abv(row.get("abv_pct"))
    if strength is None:
        strength = abv_from_text(name)
        if strength is not None:
            guessed["abv_pct"] = "product name"
    card["abv_pct"] = _text(strength)
    kind = product_class(row.get("tax_class"))
    if kind is None:
        kind = product_class(name)
        if kind:
            guessed["tax_class"] = "product name"
    card["tax_class"] = kind
    card["origin_country"] = country(row.get("origin_country"))
    fob, per_bottle = number(row.get("fob_per_case")), number(row.get("fob_per_bottle"))
    if fob is None and per_bottle is not None and card["bottles_per_case"]:
        fob, guessed["fob_per_case"] = per_bottle * card["bottles_per_case"], "bottle cost x bottles per case"
    if fob is None and number(row.get("unit_cost")):
        fob, guessed["fob_per_case"] = number(row.get("unit_cost")), "cost column; check that it is FOB per case"
    card["fob_per_case"] = _text(fob) if fob is not None and fob > 0 else None
    for field in ("freight_per_case", "sell_price_per_case"):
        amount = number(row.get(field))
        card[field] = _text(amount) if amount is not None and (amount > 0 or field == "freight_per_case" and amount == 0) else None
    if card["sell_price_per_case"] is None:
        bottle, unit = number(row.get("price_per_bottle")), number(row.get("unit_price"))
        if bottle and bottle > 0 and card["bottles_per_case"]:
            card["sell_price_per_case"], guessed["sell_price_per_case"] = _text(bottle * card["bottles_per_case"]), "bottle price x bottles per case"
        elif unit and unit > 0:
            card["sell_price_per_case"], guessed["sell_price_per_case"] = _text(unit), "unit price column; check that it is per case"
    return card, guessed


CARD_KEYS = ("name", "brand", "supplier_ref", "tax_class", "abv_pct", "bottle_ml", "bottles_per_case", "origin_country",
             "fob_per_case", "freight_per_case", "sell_price_per_case")
_NUMERIC = {"abv_pct", "bottle_ml", "bottles_per_case", "fob_per_case", "freight_per_case", "sell_price_per_case"}


def same(field: str, a: Any, b: Any) -> bool:
    if a in (None, "") or b in (None, ""):
        return a in (None, "") and b in (None, "")
    if field in _NUMERIC:
        return Decimal(str(a)) == Decimal(str(b))
    return str(a) == str(b)


def preview(rows: list[Mapping[str, Any]], existing: Mapping[str, Mapping[str, Any]]) -> dict:
    """Compare incoming rows with saved cards. Blank cells never erase saved data."""
    from app.intelligence.pricing.fob import missing_card_fields

    out, seen, skipped = [], {}, []
    for index, row in enumerate(rows, start=1):
        card, guessed = card_from_row(row)
        if not card["sku"]:
            skipped.append({"row": index, "reason": "No product code or name"})
            continue
        if card["sku"].casefold() in seen:
            skipped.append({"row": index, "reason": f"Same product as row {seen[card['sku'].casefold()]}"})
            continue
        seen[card["sku"].casefold()] = index
        old = existing.get(card["sku"]) or {}
        merged = {k: card[k] if card[k] not in (None, "") else old.get(k) for k in CARD_KEYS}
        # A guess never overrides something a person already saved.
        for field in guessed:
            if old.get(field) not in (None, ""):
                merged[field] = old[field]
        changes = [{"field": k, "from": old.get(k), "to": merged[k]} for k in CARD_KEYS if not same(k, old.get(k), merged[k])]
        out.append({"sku": card["sku"], **merged, "status": "new" if not old else "changed" if changes else "same",
                    "changes": changes if old else [], "guessed": guessed, "missing": missing_card_fields(merged),
                    **({"qb_item_id": row["qb_item_id"]} if row.get("qb_item_id") else {})})
    return {"rows": out, "skipped": skipped, "summary": {
        "new": sum(r["status"] == "new" for r in out), "changed": sum(r["status"] == "changed" for r in out),
        "same": sum(r["status"] == "same" for r in out), "skipped": len(skipped),
        "ready": sum(not r["missing"] for r in out), "incomplete": sum(bool(r["missing"]) for r in out)}}


def rows_from_table(table: list[list[Any]]) -> tuple[list[dict], dict[str, str]]:
    """Find the header line, map its columns and return dict rows."""
    best, columns = -1, {}
    for index, row in enumerate(table[:20]):
        found = match_columns(row)
        if len(found) > len(columns):
            best, columns = index, found
    if best < 0 or not ({"sku", "name"} & set(columns)):
        raise ImportFileError("No column with the product code or name was found. The first line should have column titles")
    header = table[best]
    rows = [{field: row[i] if i < len(row) else None for field, i in columns.items()} for row in table[best + 1:]]
    rows = [r for r in rows if any(v not in (None, "") for v in r.values())]
    if len(rows) > MAX_ROWS:
        raise ImportFileError(f"More than {MAX_ROWS} products. Split the list and import each part")
    return rows, {field: _clean(header[i], 60) for field, i in columns.items()}
