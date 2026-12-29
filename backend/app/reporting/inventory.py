"""Scope-safe inventory indicators; billed quantities are not physical movements."""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from app.connectors.invoice_integrity import decimal_field
from app.reporting.engine import allow, MAX_ROWS

CENT = Decimal("0.01")
ADJUSTMENTS = {"DiscountLineDetail", "SubTotalLineDetail", "DescriptionOnly", "TaxLineDetail"}


def _id(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing source identity")
    return value


def _decimal(value, signed=False):
    v = decimal_field(value, "Inventory source quantity or amount", signed=signed)
    if abs(v) >= Decimal("1000000000000"):
        raise ValueError("Inventory source out of range")
    return v


def _text(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid item text")
    return value or None


def _items(items, grant):
    if not isinstance(items, list):
        raise ValueError("Inventory coverage unavailable")
    found = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid item")
        ident = _id(item.get("id"))
        if not grant.permits_id(ident):
            continue
        if ident in found or item.get("type") != "Inventory" or item.get("active") is not True:
            raise ValueError("Invalid active inventory identity")
        found[ident] = item
        if len(found) > MAX_ROWS:
            raise ValueError("Too many inventory items")
    return found


def _lines(lines, seen):
    if not isinstance(lines, list):
        raise ValueError("Billed line coverage unavailable")
    for line in lines:
        if not isinstance(line, dict):
            raise ValueError("Invalid billed line")
        kind = line.get("DetailType")
        if kind in ADJUSTMENTS:
            continue
        ident = _id(line.get("Id"))
        if ident in seen:
            raise ValueError("Duplicate billed line")
        seen.add(ident)
        if kind == "GroupLineDetail":
            group = line.get("GroupLineDetail")
            children = group.get("Line") if isinstance(group, dict) else None
            if not isinstance(children, list) or not children or any(
                    not isinstance(c, dict) or c.get("DetailType") == "GroupLineDetail" for c in children):
                raise ValueError("Unsupported bundle coverage")
            yield from _lines(children, seen)
        elif kind == "SalesItemLineDetail":
            detail = line.get("SalesItemLineDetail")
            ref = detail.get("ItemRef") if isinstance(detail, dict) else None
            item = _id(ref.get("value") if isinstance(ref, dict) else None)
            if item != "SHIPPING_ITEM_ID":
                yield item, detail.get("Qty")
        else:
            raise ValueError("Unknown billed line type")


def _fmt(v):
    return None if v is None else format(v, "f")


def _base(item):
    return {"name": _id(item.get("name")), "sku": _text(item.get("sku")),
            "brand": _text(item.get("brand")) or "(unassigned)",
            "quantity_on_hand": _decimal(item.get("qty"), signed=True)}


def movement_rows(source, definition, grant, start: date, end: date):
    allow(definition, grant)
    if definition.dataset != "inventory_movement" or (end-start).days != 29:
        raise ValueError("Invalid inventory movement period")
    items = _items(source["items"], grant)
    docs = source["documents"]
    if set(docs) != {"Invoice", "SalesReceipt"}:
        raise ValueError("Billed source incomplete")
    units = dict.fromkeys(items, Decimal(0))
    unknown = set()
    seen = set()
    for kind, records in docs.items():
        if not isinstance(records, list):
            raise ValueError("Invalid billing source")
        for doc in records:
            if not isinstance(doc, dict):
                raise ValueError("Invalid billing record")
            ident = (kind, _id(doc.get("Id")))
            if ident in seen or not start <= date.fromisoformat(doc["TxnDate"]) <= end:
                raise ValueError("Duplicate or outside-period billing record")
            seen.add(ident)
            total = _decimal(doc.get("TotalAmt"))
            note = doc.get("PrivateNote")
            if total == 0 and isinstance(note, str) and note.lstrip().casefold().startswith("voided"):
                continue
            raw = doc.get("Line")
            if total and not raw:
                raise ValueError("Missing billed lines")
            for item, qty in _lines(raw, set()):
                if item not in items:
                    continue
                try:
                    units[item] += max(Decimal(0), _decimal(qty, signed=True))
                except ValueError:
                    unknown.add(item)
    rows = []
    for ident,item in items.items():
        data = _base(item)
        on_hand = data["quantity_on_hand"]
        reorder = _decimal(item["reorder"]) if item.get("reorder") is not None else None
        gross = None if ident in unknown else units[ident]
        cover = (on_hand * 30 / gross).quantize(CENT, rounding=ROUND_HALF_UP) if gross and on_hand >= 0 else None
        movement = ("Unknown" if gross is None else "No billed units" if gross == 0
                    else "Negative stock" if on_hand < 0 else "Low cover (≤30d)" if on_hand * 30 <= gross * 30
                    else "High cover (>90d)" if on_hand * 30 > gross * 90 else "Moderate cover")
        reorder_status = ("Negative stock" if on_hand < 0 else "Out of stock" if on_hand == 0
                          else "Threshold unavailable" if reorder is None
                          else "At or below reorder point" if on_hand <= reorder else "Above reorder point")
        data.update(reorder_point=reorder,billed_units_30d=gross,cover_days=cover,
                    movement_status=movement,reorder_status=reorder_status)
        rows.append([_fmt(data[k]) if isinstance(data[k], Decimal) else data[k] for k in definition.columns])
    return rows


def valuation_rows(source, definition, grant):
    allow(definition, grant)
    if definition.dataset != "inventory_valuation" or not grant.currency:
        raise ValueError("Invalid valuation grant")
    items = _items(source, grant)
    rows, groups = [], {}
    for ident,item in items.items():
        data = _base(item)
        on_hand = data["quantity_on_hand"]
        try:
            cost = _decimal(item.get("cost"))
            if cost <= 0:
                cost = None
        except ValueError:
            cost = None
        value = (on_hand * cost).quantize(CENT, rounding=ROUND_HALF_UP) if cost is not None and on_hand >= 0 else None
        supplier = _text(item.get("supplier")) or "(unassigned)"
        data.update(supplier=supplier,unit_purchase_cost=cost,estimated_stock_value=value,uncosted_items=int(value is None))
        group = definition.group_by
        if group == "name":
            rows.append([_fmt(data[k]) if isinstance(data[k], Decimal) else data[k] for k in definition.columns])
            continue
        key = data["brand"] if group == "brand" else item.get("supplier_id")
        if group == "supplier":
            if key is None:
                if supplier != "(unassigned)":
                    raise ValueError("Preferred supplier identity unavailable")
                key = "(unassigned)"
            else:
                _id(key)
        g = groups.setdefault(key, {group:data[group],"estimated_stock_value":Decimal(0),"uncosted_items":0})
        if g[group] != data[group]:
            raise ValueError("Conflicting valuation group labels")
        g["uncosted_items"] += int(value is None)
        if value is not None:
            g["estimated_stock_value"] += value
    for g in groups.values():
        if g["uncosted_items"]:
            g["estimated_stock_value"] = None
        rows.append([_fmt(g[k]) if isinstance(g[k], Decimal) else g[k] for k in definition.columns])
    return rows
