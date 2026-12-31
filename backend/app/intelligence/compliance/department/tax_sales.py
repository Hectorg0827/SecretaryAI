"""QuickBooks sales -> lines for a state excise report (fixed rules, no AI).

Only reads. Everything that could make the report wrong (a sale with no
delivery state, a product with no alcohol percentage, a line with no quantity)
becomes a problem a person must fix; nothing is guessed or left out silently.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from app.intelligence.pricing.product_import import abv_from_text, pack_and_size, product_class
from app.intelligence.pricing.rate_library import TAX_CLASS_CATEGORY

NEEDED = (("tax_class", "type of product"), ("abv_pct", "alcohol %"), ("bottle_ml", "bottle size"),
          ("bottles_per_case", "bottles per case"))
_STATE_NAMES = {"new york": "NY", "new jersey": "NJ", "florida": "FL"}


def state_code(value: Any) -> Optional[str]:
    text = " ".join(str(value or "").replace(".", "").split())
    if len(text) == 2 and text.isalpha():
        return text.upper()
    if text.casefold() in _STATE_NAMES:
        return _STATE_NAMES[text.casefold()]
    return text.upper() if text else None


def in_new_york_city(postal: Any) -> Optional[bool]:
    """True/False from a ZIP code; None when there is no usable ZIP code."""
    digits = str(postal or "").strip()[:5]
    if len(digits) != 5 or not digits.isdigit():
        return None
    return digits[:3] in {"100", "101", "102", "103", "104", "111", "112", "113", "114", "116"} or digits in {"11004", "11005"}


def missing_details(card: Optional[Mapping]) -> list[str]:
    if not card:
        return [label for _, label in NEEDED]
    if card.get("tax_class") == "non_alcoholic":
        return []
    return [label for name, label in NEEDED if card.get(name) in (None, "")]


def guess_details(name: str) -> dict:
    """What a product name suggests, for a person to check. Never used as fact."""
    pack, size = pack_and_size(name)
    strength = abv_from_text(name)
    return {"tax_class": product_class(name), "abv_pct": None if strength is None else f"{strength.normalize():f}",
            "bottle_ml": None if size is None else f"{size.normalize():f}", "bottles_per_case": pack}


def match_cards(products: Iterable[Mapping], cards: Iterable[Mapping]) -> dict[str, Mapping]:
    """QuickBooks product id -> saved product card (linked id first, then the same code)."""
    cards = list(cards)
    by_item = {str(c["qb_item_id"]): c for c in cards if c.get("qb_item_id")}
    by_sku = {str(c["sku"]).casefold(): c for c in cards}
    out = {}
    for product in products:
        item_id = str(product["id"])
        card = by_item.get(item_id) or by_sku.get(str(product.get("sku") or product.get("name") or "").casefold())
        if card is not None:
            out[item_id] = card
    return out


def build_lines(documents: Iterable[Mapping], *, state: str, products: Iterable[Mapping],
                cards: Iterable[Mapping]) -> dict:
    """Net bottles sold per product into ``state`` plus the problems found.

    A document is {kind, sign, number, state, zip, lines:[{item_id, name,
    quantity}]}; credits and refunds have sign -1 and reduce the quantity.
    """
    products = {str(p["id"]): p for p in products}
    matched = match_cards(products.values(), cards)
    sold: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    problems: list[dict] = []
    no_state, no_zip, no_quantity = [], [], []
    counted = other_state = not_products = 0
    for doc in documents:
        where = state_code(doc.get("state"))
        lines = [ln for ln in doc.get("lines") or []]
        product_lines = [ln for ln in lines if str(ln.get("item_id")) in products]
        not_products += len(lines) - len(product_lines)
        taxed = [ln for ln in product_lines
                 if (matched.get(str(ln["item_id"])) or {}).get("tax_class") != "non_alcoholic"]
        if not taxed:
            continue
        if where is None:
            no_state.append(str(doc.get("number") or "?"))
            continue
        if where != state:
            other_state += 1
            continue
        counted += 1
        area = ""
        if state == "NY":
            city = in_new_york_city(doc.get("zip"))
            if city is None and any(_city_taxed(matched.get(str(ln["item_id"]))) for ln in taxed):
                no_zip.append(str(doc.get("number") or "?"))
                continue
            area = "NYC" if city else ""
        for line in taxed:
            if line.get("quantity") is None:
                no_quantity.append(str(doc.get("number") or "?"))
                continue
            sold[(str(line["item_id"]), area)] += Decimal(str(line["quantity"])) * int(doc.get("sign", 1))

    out_lines, incomplete = [], {}
    for (item_id, area), quantity in sorted(sold.items(), key=lambda kv: (str(products[kv[0][0]].get("name")), kv[0][1])):
        product, card = products[item_id], matched.get(item_id)
        name = str(product.get("name") or product.get("sku") or item_id)
        missing = missing_details(card)
        if missing:
            incomplete[item_id] = {"item_id": item_id, "name": name, "missing": missing}
            continue
        if quantity == 0:
            continue
        if quantity < 0:
            problems.append({"reason": "more_returned_than_sold", "message":
                             f"{name}: more was returned than sold in this period. Check with your accountant how to report it."})
            continue
        per_unit = 1 if card.get("qb_unit") == "bottle" else int(card["bottles_per_case"])
        out_lines.append({
            "sku": str(card.get("sku") or product.get("sku") or "")[:80], "description": name[:200],
            "product_category": TAX_CLASS_CATEGORY.get(str(card["tax_class"])), "tax_class": card["tax_class"],
            "container_ml": str(card["bottle_ml"]), "units": f"{quantity * per_unit:f}", "abv_pct": str(card["abv_pct"]),
            "line_jurisdiction": state, "area": area,
        })
    for item in incomplete.values():
        problems.append({"reason": "product_details_missing", "item_id": item["item_id"],
                         "message": f"{item['name']}: add {', '.join(item['missing'])}."})
    for reason, numbers, text in (
            ("delivery_state_missing", no_state, "have no delivery state in QuickBooks"),
            ("zip_code_missing", no_zip, "have no ZIP code, so New York City tax cannot be checked"),
            ("quantity_missing", no_quantity, "have a product line with no quantity")):
        if numbers:
            unique = list(dict.fromkeys(numbers))
            shown = ", ".join(unique[:10]) + (f" and {len(unique) - 10} more" if len(unique) > 10 else "")
            problems.append({"reason": reason, "message": f"{len(unique)} sales {text}: {shown}."})
    return {"lines": out_lines, "problems": problems, "products_missing_details": list(incomplete.values()),
            "summary": {"sales_counted": counted, "sales_to_other_states": other_state,
                        "lines_not_products": not_products}}


def _city_taxed(card: Optional[Mapping]) -> bool:
    """Whether New York City could add tax (unknown products count as yes)."""
    if not card or missing_details(card):
        return True
    category = TAX_CLASS_CATEGORY.get(str(card.get("tax_class")))
    return category == "beer" or (category == "spirits" and Decimal(str(card["abv_pct"])) > 24)
