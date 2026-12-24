"""Compare approved prices with where they are published.

Sources: QuickBooks (read directly), and price files from the New York SLA
posting, SevenFifty, Provi, Beverage Media or any other publication. Files
are uploaded or pasted by a person: the public SLA lookup blocks automated
readers and the marketplaces need a login, so Lola does not scrape them.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from app.intelligence.pricing.product_import import fold, number, pack_and_size, size_ml

SOURCES = {"quickbooks": "QuickBooks", "sla_ny": "New York SLA posting", "sevenfifty": "SevenFifty", "provi": "Provi",
           "beverage_media": "Beverage Media", "other": "Other publication"}
CENT = Decimal("0.01")


def expected_prices(book: Iterable[Mapping[str, Any]], cards: Mapping[str, Mapping[str, Any]], *, market: str, month: date) -> list[dict]:
    """The approved list price per product in one market on the 1st of a month."""
    best: dict[tuple, Mapping[str, Any]] = {}
    for row in book:
        if row["market_code"] != market or row.get("customer_ref"):
            continue
        if str(row["effective_from"])[:10] > month.isoformat() or (row.get("effective_to") and str(row["effective_to"])[:10] < month.isoformat()):
            continue
        key = (row["sku"], row["package_label"], row["channel"])
        if key not in best or (str(row["effective_from"]), row["revision"]) > (str(best[key]["effective_from"]), best[key]["revision"]):
            best[key] = row
    out = []
    for (sku, label, channel), row in sorted(best.items()):
        card = cards.get(sku) or {}
        out.append({"sku": sku, "name": card.get("name") or sku, "package_label": label, "channel": channel, "qb_item_id": card.get("qb_item_id"),
                    "bottles_per_case": card.get("bottles_per_case"), "bottle_ml": card.get("bottle_ml"), "qb_unit": card.get("qb_unit") or "case",
                    "price": Decimal(str(row["list_price_per_case"])).quantize(CENT)})
    return out


def _words(text: Any) -> set[str]:
    text = re.sub(r"\b\d+\s*(?:/|x)?\s*\d*\s*(?:ml|cl|l|lt|oz)\b", " ", fold(text))
    return {w for w in text.split() if len(w) > 2 or w.isdigit()}


def _find(item: Mapping[str, Any], rows: list[dict], used: set[int]) -> tuple[Optional[int], bool]:
    """(row, certain). Code first, then exact name, then one clear likeness."""
    for index, row in enumerate(rows):
        if index not in used and row.get("sku") and fold(row["sku"]) == fold(item["sku"]):
            return index, True
    for index, row in enumerate(rows):
        if index not in used and row.get("name") and fold(row["name"]) == fold(item["name"]):
            return index, True
    want, scores = _words(item["name"]), []
    for index, row in enumerate(rows):
        have = _words(row.get("name"))
        if index in used or not want or not have:
            continue
        size = size_ml(row.get("bottle_ml"), bare=True) or pack_and_size(row.get("name"))[1]
        if size and item.get("bottle_ml") and abs(size - Decimal(str(item["bottle_ml"]))) > 1:
            continue
        scores.append((len(want & have) / len(want | have), index))
    scores.sort(reverse=True)
    if scores and scores[0][0] >= 0.6 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= 0.15):
        return scores[0][1], False
    return None, False


def compare(expected: list[dict], rows: list[dict]) -> dict:
    """match | different | missing | unclear for every approved price."""
    used: set[int] = set()
    out = []
    for item in expected:
        base = {"sku": item["sku"], "name": item["name"], "channel": item["channel"], "approved_price": str(item["price"])}
        index, certain = _find(item, rows, used)
        if index is None:
            out.append({**base, "result": "missing", "published_price": None})
            continue
        used.add(index)
        row = rows[index]
        found, pack = number(row.get("sell_price_per_case")), item.get("bottles_per_case")
        bottle = number(row.get("price_per_bottle") or row.get("unit_price"))
        if found is None and bottle is not None and pack:
            found = bottle * int(pack)
        base.update(published_name=str(row.get("name") or row.get("sku") or "")[:200], certain=certain)
        if found is None:
            out.append({**base, "result": "unclear", "published_price": None, "why": "No price could be read"})
            continue
        found = found.quantize(CENT)
        # A bottle price is rounded to the cent, so allow half a cent per bottle.
        rounding = CENT / 2 * int(pack) if pack else CENT * 0
        if found == item["price"]:
            out.append({**base, "result": "match", "published_price": str(found)})
        elif pack and bottle is not None and (found - item["price"]).copy_abs() <= rounding:
            out.append({**base, "result": "match", "published_price": str(found), "why": "Published per bottle"})
        elif pack and int(pack) > 1 and (found * int(pack) - item["price"]).copy_abs() <= rounding:
            out.append({**base, "result": "match", "published_price": str(found), "why": "Published per bottle"})
        else:
            out.append({**base, "result": "different" if certain else "unclear", "published_price": str(found),
                        "difference": str(found - item["price"]), **({} if certain else {"why": "The names are similar but not the same"})})
    counts = {k: sum(r["result"] == k for r in out) for k in ("match", "different", "missing", "unclear")}
    return {"results": out, "summary": {**counts, "approved_products": len(expected), "published_rows": len(rows),
                                        "only_published": len(rows) - len(used)}}


def quickbooks_rows(items: Iterable[Mapping[str, Any]], expected: list[dict]) -> list[dict]:
    """QuickBooks items as published rows, converted to a case price."""
    linked = {e["qb_item_id"]: e for e in expected if e.get("qb_item_id")}
    rows = []
    for item in items:
        match = linked.get(item["id"])
        price = number(item.get("price"))
        if match and price is not None and match["qb_unit"] == "bottle" and match.get("bottles_per_case"):
            price = price * int(match["bottles_per_case"])
        rows.append({"sku": match["sku"] if match else item.get("sku"), "name": item.get("name"), "sell_price_per_case": price})
    return rows
