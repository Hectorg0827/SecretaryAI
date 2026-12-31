"""Turn "order from santo faro 120 gold 1.75, 60 blanco 750" into a checked order.

The supplier comes from the name, or from who sells us the products. Costs come
from QuickBooks. Nothing is guessed: whatever is unclear waits for a person.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping, Optional, Sequence

from app.bill_backs.core import key
from app.intelligence.sales_ops.common import clean, dec
from app.intelligence.sales_ops.order_match import ASSUMED, MATCHED, UNCLEAR, Catalog, match_customer, match_products, parse_short_order

CENT = Decimal("0.01")
HOME = "USD"
MAX_LINES = 200
NO_ADDRESS = "Write where to deliver it, or \"We will pick it up\""
_LEAD = re.compile(r"^(?:(?:please|pls|lola|we|i|need|want|to|make|place|send|write|new|the|an?|order|orders|purchase|po|proforma|from|for|with|supplier|"
                   r"pedido|orden|hacer|quiero|necesito|un|una|al?|de|para)\b[\s:,.-]*)+", re.I)


def number_of(order_id: Any) -> str:
    """Our own purchase order number, so an interrupted try can always be found."""
    return f"PO-{str(order_id)[:8].upper()}"


def version(content: Mapping[str, Any]) -> str:
    """A fingerprint of everything on the order, so a yes counts only for what was on the screen."""
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def read(text: str) -> dict:
    """Split typed text into who it is for and the lines. No AI needed."""
    flat = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)          # 1,200 cases
    found = parse_short_order(flat)
    said = clean(" ".join(x for x in (found.get("customer"), found.get("place")) if x), 200)
    return {"supplier": said, "lines": (found.get("lines") or [])[:MAX_LINES]}


def _match_supplier(said: str, suppliers: Sequence[Mapping[str, Any]]) -> Optional[dict]:
    best = None
    for words in dict.fromkeys((_LEAD.sub("", said).strip(), said)):
        if not words:
            continue
        found = match_customer(words, "", "", suppliers)
        if found["status"] != UNCLEAR:
            return found
        best = best or (found if found["candidates"] else None)
    return best


def _supplier(asked: Mapping[str, Any], choices: Mapping[str, Any], suppliers: Sequence[Mapping[str, Any]], sources: Mapping[str, Sequence[str]],
              hits: Sequence[Mapping[str, Any]]) -> dict:
    by_id, by_name = {s["id"]: s for s in suppliers}, {key(s["name"]): s for s in suppliers}

    def answer(status: str, found: Optional[Mapping[str, Any]], note: str, options: Sequence[Mapping[str, Any]] = ()) -> dict:
        return {"status": status, "id": found["id"] if found else "", "name": found["name"] if found else "", "note": note,
                "currency": (found.get("currency") or HOME) if found else HOME, "candidates": [{"id": o["id"], "name": o["name"]} for o in options]}

    if choices.get("supplier_id"):
        found = by_id.get(str(choices["supplier_id"]))
        return answer(MATCHED, found, "") if found else answer(UNCLEAR, None, "That supplier is no longer in QuickBooks. Pick one")
    named = _match_supplier(clean(asked.get("supplier"), 200), suppliers) if asked.get("supplier") else None
    if named and named["status"] != UNCLEAR:
        found = by_id[named["customer_id"]]
        sure = named["status"] == MATCHED or choices.get("supplier_ok")
        return answer(MATCHED if sure else ASSUMED, found, "" if sure else "The name is written differently", [by_id[c["customer_id"]] for c in named["candidates"]])
    sold = [{key(n) for n in sources.get(h["item"]["id"]) or []} & set(by_name) for h in hits if h["item"]]
    sold = [s for s in sold if s]
    options = [by_name[n] for n in sorted(set().union(*sold))] if sold else []
    if named:
        return answer(UNCLEAR, None, "More than one supplier has a name like that. Pick one", [by_id[c["customer_id"]] for c in named["candidates"]])
    common = set.intersection(*sold) if sold else set()
    if len(common) == 1:
        found = by_name[next(iter(common))]
        # A name was written that we do not know: a person confirms the one the products point to.
        if _LEAD.sub("", clean(asked.get("supplier"), 200)).strip() and not choices.get("supplier_ok"):
            return answer(ASSUMED, found, "Found by the products; the name you wrote is not in QuickBooks", options)
        return answer(MATCHED, found, "Found by the products")
    if len(options) > 1 and not common:
        return answer(UNCLEAR, None, "These products come from more than one supplier. Write one order for each", options)
    return answer(UNCLEAR, None, "Pick the supplier", options)


def build(asked: Mapping[str, Any], *, catalog: Catalog, suppliers: Sequence[Mapping[str, Any]], sources: Mapping[str, Sequence[str]],
          emails: Mapping[str, str], choices: Mapping[str, Any] | None = None, on: Optional[date] = None, ship_to: str = "") -> dict:
    """The whole order with everything that is still open. ``emails``: supplier id -> address used before; ``ship_to``: where the last order went."""
    choices = choices or {}
    picked, source = choices.get("lines") or {}, list(asked.get("lines") or [])
    hits = match_products(source, catalog)
    supplier = _supplier(asked, choices, suppliers, sources, hits)
    if supplier["name"]:
        # "750" can fit several products; the supplier's own come first.
        own = Catalog([i for i in catalog.items if key(supplier["name"]) in {key(n) for n in sources.get(i["id"]) or []}])
        if own.items:
            theirs = match_products(source, own)
            hits = [a if a["status"] == MATCHED and b["status"] != MATCHED or (b["status"] == UNCLEAR and a["status"] != UNCLEAR)
                    or (not b["candidates"] and not b["item"]) else b for a, b in zip(hits, theirs)]
    problems = [] if supplier["status"] == MATCHED else [supplier["note"]]
    lines, total, seen = [], Decimal("0"), set()
    for i, (line, hit) in enumerate(zip(source, hits)):
        pick = picked.get(str(i)) or {}
        words = clean(line.get("text"), 200)
        if pick.get("remove"):
            lines.append({"n": i, "asked": words, "removed": True})
            continue
        item, status, note = hit["item"], hit["status"], hit["note"]
        if pick.get("item_id"):
            item = catalog.by_id.get(str(pick["item_id"]))
            status, note = (MATCHED, "") if item else (UNCLEAR, "That product is no longer in QuickBooks. Pick one")
        elif pick.get("ok") and status == ASSUMED:
            status, note = MATCHED, ""
        issues, confirm = [] if status == MATCHED else [note], status == ASSUMED
        if item and supplier["name"] and not pick.get("ok"):
            known = sources.get(item["id"]) or []
            if known and key(supplier["name"]) not in {key(n) for n in known}:
                issues.append(f"We buy this from {' or '.join(known[:3])}")
                confirm = True
            if item["id"] in seen:
                issues.append("This product is already on the order")
                confirm = True
        if item:
            seen.add(item["id"])
        qty = dec(pick.get("qty") if pick.get("qty") not in (None, "") else line.get("qty"))
        if qty is None or qty <= 0 or qty > 1_000_000:
            qty = None
            issues.append("Enter the number of cases")
        elif line.get("unit") == "bottle" and pick.get("qty") in (None, ""):
            issues.append("You wrote bottles; enter the number of cases")
        # A QuickBooks cost is in dollars. A supplier paid in other money needs the cost typed in.
        last = dec((item or {}).get("cost")) if supplier["currency"] == HOME else None
        last = last if last is not None and last > 0 else None
        written = dec(line.get("unit_price")) if supplier["currency"] == HOME else None
        # A cost typed for a supplier paid in one currency says nothing in another.
        cost = dec(pick.get("cost")) if pick.get("cost") not in (None, "") and (pick.get("cost_in") or HOME) == supplier["currency"] else None
        if cost is None and item:
            if written is not None and last is not None and written != last:
                issues.append(f"You wrote ${written}; the cost in QuickBooks is ${last}. Enter the right one")
            else:
                cost = written if written is not None and written > 0 else last
                if cost is None:
                    issues.append("No cost in QuickBooks; enter the cost" if supplier["currency"] == HOME else f"Enter the cost in {supplier['currency']}")
        amount = (qty * cost).quantize(CENT, ROUND_HALF_UP) if qty is not None and cost is not None else None
        total += amount or 0
        problems += [f"{words[:60] or 'Line ' + str(i + 1)}: {x}" for x in issues]
        lines.append({"n": i, "asked": words, "status": status, "item_id": item["id"] if item else "", "item_name": item["name"] if item else "",
                      "sku": item["sku"] if item else "", "qty": format(qty.normalize(), "f") if qty is not None else "",
                      "cost": format(cost, "f") if cost is not None else None, "last_cost": format(last, "f") if last is not None else None,
                      "amount": str(amount) if amount is not None else None, "issues": issues, "can_confirm": confirm and bool(item),
                      "candidates": [{"item_id": c["item_id"], "name": c["name"]} for c in hit["candidates"]]})
    if not any(not line.get("removed") for line in lines):
        problems.append("No products could be read. Add them below")
    deliver = clean(choices.get("ship_to") if choices.get("ship_to") is not None else ship_to, 300)
    if not deliver:
        problems.append(NO_ADDRESS)
    wanted = clean(choices.get("wanted_by"), 10)
    if wanted and on and wanted < on.isoformat():
        problems.append("The date you want it by has passed")
    return {"supplier": {**supplier, "email": emails.get(supplier["id"]) or ""}, "lines": lines, "problems": problems, "ready": not problems,
            "total": str(total.quantize(CENT)), "wanted_by": wanted, "ship_to": deliver, "note": clean(choices.get("note"), 500)}


def message(number: str, wanted_by: str = "", note: str = "", ship_to: str = "") -> str:
    """What the supplier reads on the purchase order."""
    out = ["Please send us your proforma invoice for this order, with your prices, quantities, payment terms and ship date.",
           "Please do not ship before we confirm the proforma."]
    if ship_to:
        out.append(f"Deliver to: {ship_to}")
    if wanted_by:
        out.append(f"We would like to receive it by {wanted_by}.")
    if note:
        out.append(note)
    out.append(f"Please mention {number} in your reply.")
    return "\n".join(out)


def order_values(order: Mapping[str, Any], on: date) -> dict:
    """What goes to QuickBooks. Fixed at the moment of approval."""
    result, number = order["result"], number_of(order["id"])
    return {"number": number, "vendor_id": result["supplier"]["id"], "supplier": result["supplier"]["name"], "currency": result["supplier"]["currency"],
            "date": on.isoformat(), "memo": message(number, result["wanted_by"], result["note"], result["ship_to"]), "ship_to": result["ship_to"], "total": result["total"],
            "lines": [{"item_id": x["item_id"], "name": x["item_name"] + (f" (our code {x['sku']})" if x["sku"] else ""), "qty": x["qty"], "cost": x["cost"], "amount": x["amount"]}
                      for x in result["lines"] if not x.get("removed")]}


def follow_up(order: Mapping[str, Any], company: str) -> dict:
    """The email that asks for a late proforma. A person approves it before it goes."""
    number = order.get("qb_po_number") or number_of(order["id"])
    return {"to": order["sent_to"], "subject": f"Following up: proforma for order {number}",
            "body": f"Hello,\n\nWe sent you order {number} on {order['sent_on']} and have not received the proforma invoice yet.\n\n"
                    f"Could you send it, or tell us when we can expect it? Please mention {number} in your reply.\n\nThank you,\n{company}"}
