"""Optional, read-only checks against operational sources. Never route on fuzzy identity."""
import logging
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

log = logging.getLogger(__name__)
SKU = re.compile(r"\bsku\s*[:#=-]?\s*([\w.-]{2,50})(?![\w.-])", re.I)
QTY = re.compile(r"\b(?:qty|quantity|cantidad)\s*[:=]?\s*(\d{1,6})\b(?![.,]\d)", re.I)


def stock_note(text, stock):
    codes = {code.casefold().rstrip(".") for code in SKU.findall(text)}
    if len(codes) != 1:
        return "Verify each SKU before quoting or releasing stock."
    matches = stock.get(next(iter(codes)), [])
    if len(matches) != 1:
        return "No unique QuickBooks SKU match. Check the inventory record."
    item = matches[0]
    quantities = QTY.findall(text)
    note = f"QuickBooks SKU {item.sku} · on hand {item.quantity_on_hand} · list price {item.unit_price}."
    try:
        if len(quantities) == 1 and Decimal(str(item.quantity_on_hand)) < int(quantities[0]):
            note += " Possible shortfall."
    except InvalidOperation:
        pass
    return note + " Confirm units, reservations and customer terms."


def promo_note(text, promos):
    matches = [p for p in promos if len((p["promotion"].get("name") or "").strip()) >= 5
               and p["promotion"]["name"].strip().casefold() in text.casefold()]
    if len(matches) != 1:
        return "No unique unclaimed promotion by name. Check previous claims and terms."
    promo = matches[0]
    note = f"Possible unclaimed promotion · {promo['promotion']['name']} · {promo['supplier']}."
    if promo.get("claim_by"):
        note += f" Claim by {promo['claim_by']}."
    if promo.get("questions"):
        note += " Agreement information is incomplete."
    return note + " Confirm the account and activity dates."


async def enrich(db, cid, actions, rows, adapter, day):
    sources = {r["id"]: (r.get("subject") or "") + "\n" + (r.get("snippet") or "") +
               "\n" + (r.get("extracted_text") or "") for r in rows}
    stock = promos = None
    sales = {"order", "opportunity", "pricing"}
    if adapter and any(a["kind"] in sales and SKU.search(sources[a["triage_id"]]) for a in actions):
        try:
            inventory = await adapter.get_inventory_qb()
            index = defaultdict(list)
            for item in inventory:
                if item.sku:
                    index[item.sku.strip().casefold()].append(item)
            stock = index
        except Exception:
            log.warning("Mail center: inventory comparison unavailable")
    if any(a["kind"] == "billback" for a in actions):
        try:
            from app.bill_backs.service import unclaimed
            promos = unclaimed(db, cid, on=day)
        except Exception:
            log.warning("Mail center: promotion comparison unavailable")
    checked = datetime.now(timezone.utc).isoformat(timespec="minutes")
    for action in actions:
        text = sources[action["triage_id"]]
        kind = action["kind"]
        if kind in sales and SKU.search(text):
            note = stock_note(text, stock) if stock is not None else "Inventory comparison unavailable."
        elif kind == "billback":
            note = promo_note(text, promos) if promos is not None else "Promotion comparison unavailable."
        else:
            continue
        action["details"]["evidence"] += f" {note} Checked {checked}."
