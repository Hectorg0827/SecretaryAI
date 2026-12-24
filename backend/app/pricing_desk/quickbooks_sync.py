"""Two-way product sync with QuickBooks: enter once, in either place.

What moves: product name, product code and selling price. Costs are read when
a product is first imported and are never written back (QuickBooks works out
its own from bills).

Rules
* Each side is compared with the values at the last sync. If only one side
  changed, that change is copied. If both changed, nothing is overwritten: the
  product is marked as a conflict and a person picks.
* Where a product has an approved price, that price is the truth. A different
  price typed into QuickBooks is flagged, never pulled in.
* Before creating anything, an existing product with the same code or name is
  linked instead. Creation carries an idempotency key.
* Writing needs three switches: the server setting, the company's own switch
  and automation not being paused. Nothing is ever deleted or made inactive.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from app.intelligence.pricing.integrity import to_decimal
from app.intelligence.pricing.product_import import CARD_KEYS, card_from_row, fold
from app.pricing_desk import store

log = logging.getLogger(__name__)
CENT = Decimal("0.01")
_NAMESPACE = uuid.UUID("5b0a7a0e-6a51-4c1c-9d2b-8c1f7a3f5e10")


def money(value: Any) -> Optional[str]:
    amount = to_decimal(value) if value not in (None, "") else None
    return None if amount is None or amount <= 0 else str(amount.quantize(CENT))


@dataclass
class Plan:
    pull: list[dict] = field(default_factory=list)       # QuickBooks -> Lion BI
    push: list[dict] = field(default_factory=list)       # Lion BI -> QuickBooks (update)
    create: list[dict] = field(default_factory=list)     # new in QuickBooks
    add: list[dict] = field(default_factory=list)        # new in Lion BI
    link: list[dict] = field(default_factory=list)       # same product, first link
    conflicts: list[dict] = field(default_factory=list)
    unchanged: int = 0

    def counts(self) -> dict:
        return {"from_quickbooks": len(self.pull) + len(self.add), "to_quickbooks": len(self.push) + len(self.create),
                "linked": len(self.link), "conflicts": len(self.conflicts), "unchanged": self.unchanged}


def approved_prices(book: Iterable[Mapping[str, Any]], *, market: str, on: date) -> dict[str, str]:
    """sku -> the one approved list price in the home market; unclear ones are left out."""
    found: dict[str, dict[tuple, Mapping[str, Any]]] = {}
    for row in book:
        if row["market_code"] != market or row.get("customer_ref") or str(row["effective_from"])[:10] > on.isoformat():
            continue
        if row.get("effective_to") and str(row["effective_to"])[:10] < on.isoformat():
            continue
        key = (row["package_label"], row["channel"])
        best = found.setdefault(row["sku"], {})
        if key not in best or str(row["effective_from"]) > str(best[key]["effective_from"]):
            best[key] = row
    return {sku: str(Decimal(str(next(iter(rows.values()))["list_price_per_case"])).quantize(CENT))
            for sku, rows in found.items() if len(rows) == 1}


def _to_unit(price: Optional[str], card: Mapping[str, Any]) -> Optional[str]:
    """Case price as QuickBooks holds it (some companies sell by the bottle)."""
    if price is None or card.get("qb_unit") != "bottle":
        return price
    pack = card.get("bottles_per_case")
    return str((Decimal(price) / int(pack)).quantize(CENT)) if pack else None


def _to_case(price: Optional[str], card: Mapping[str, Any]) -> Optional[str]:
    if price is None or card.get("qb_unit") != "bottle":
        return price
    pack = card.get("bottles_per_case")
    return str((Decimal(price) * int(pack)).quantize(CENT)) if pack else None


def make_plan(cards: list[dict], items: list[dict], approved: Mapping[str, str]) -> Plan:
    """Pure decision step: nothing is read or written here."""
    plan = Plan()
    items = [i for i in items if i.get("active", True)]
    by_id = {i["id"]: i for i in items}
    taken = {c["qb_item_id"] for c in cards if c.get("qb_item_id")}
    by_code: dict[str, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    for item in items:
        if item["id"] in taken:
            continue
        if fold(item.get("sku")):
            by_code.setdefault(fold(item["sku"]), []).append(item)
        by_name.setdefault(fold(item["name"]), []).append(item)
    for card in cards:
        price = approved.get(card["sku"]) or money(card.get("sell_price_per_case"))
        ours = {"name": card["name"], "sku": card["sku"], "price": _to_unit(price, card)}
        item = by_id.get(card.get("qb_item_id") or "")
        if card.get("qb_item_id") and item is None:
            plan.conflicts.append({"sku": card["sku"], "why": "This product is no longer active in QuickBooks", "ours": ours, "theirs": None})
            continue
        if item is None:
            same = by_code.get(fold(card["sku"])) or by_name.get(fold(card["name"])) or []
            same = [s for s in same if s["id"] not in taken]
            if len(same) > 1:
                plan.conflicts.append({"sku": card["sku"], "why": "Two QuickBooks products look the same", "ours": ours, "theirs": None})
                continue
            if not same:
                plan.create.append({"sku": card["sku"], "values": ours})
                continue
            item = same[0]
            taken.add(item["id"])
            plan.link.append({"sku": card["sku"], "item_id": item["id"]})
        theirs = {"name": item["name"], "sku": item.get("sku") or "", "price": money(item.get("price"))}
        last = card.get("qb_last_synced") or None
        pull, push, both = {}, {}, []
        for name in ("name", "sku", "price"):
            if ours[name] == theirs[name]:
                continue
            if name == "price" and card["sku"] in approved:
                if last is not None and theirs[name] != last.get(name):
                    both.append(name)
                else:
                    push[name] = ours[name]
            elif name == "sku":
                # The code identifies the product in Lion BI, so it only moves out.
                push[name] = ours[name]
            elif ours[name] is None:
                pull[name] = theirs[name]
            elif theirs[name] is None:
                push[name] = ours[name]
            elif last is None:
                both.append(name)
            elif ours[name] == last.get(name):
                pull[name] = theirs[name]
            elif theirs[name] == last.get(name):
                push[name] = ours[name]
            else:
                both.append(name)
        if both:
            plan.conflicts.append({"sku": card["sku"], "item_id": item["id"], "fields": both, "ours": ours, "theirs": theirs,
                                   "why": "QuickBooks has a different price than the approved one" if both == ["price"] and card["sku"] in approved
                                   else "This product is different in Lion BI and QuickBooks"})
        elif not pull and not push:
            plan.unchanged += 1
            if last != ours:
                plan.pull.append({"sku": card["sku"], "item_id": item["id"], "values": {}, "snapshot": theirs})
        else:
            if pull:
                plan.pull.append({"sku": card["sku"], "item_id": item["id"], "values": pull, "snapshot": {**theirs, **push}})
            if push:
                plan.push.append({"sku": card["sku"], "item_id": item["id"], "values": push, "snapshot": {**theirs, **push}})
    known = {fold(c["sku"]) for c in cards}
    for item in items:
        if item["id"] in taken or fold(item.get("sku") or item["name"]) in known:
            continue
        card, guessed = card_from_row({"sku": item.get("sku") or item["name"], "name": item["name"], "brand": item.get("brand"),
                                       "sell_price_per_case": item.get("price"), "unit_cost": item.get("cost")})
        # A QuickBooks cost may be landed or per bottle; a person confirms FOB.
        card["fob_per_case"] = None
        known.add(fold(card["sku"]))
        plan.add.append({"card": {k: card[k] for k in ("sku", *CARD_KEYS)}, "item_id": item["id"],
                         "guessed": [g for g in guessed if g != "fob_per_case"],
                         "snapshot": {"name": item["name"], "sku": item.get("sku") or "", "price": money(item.get("price"))}})
    return plan


def writes_allowed(db, company_id: str, settings: Mapping[str, Any]) -> tuple[bool, str]:
    from app.config import get_settings
    from app.safety.kill_switch import KillSwitch

    if not get_settings().quickbooks_product_sync_enabled:
        return False, "Sending to QuickBooks is switched off on the server"
    if not settings.get("quickbooks_sync"):
        return False, "Sending to QuickBooks is switched off for your company"
    if KillSwitch(db).is_paused(company_id):
        return False, "Automation is paused"
    return True, ""


def _saved(card_sku: str, item_id: str, snapshot: dict, state: str = "in_sync", note: str = "") -> dict:
    return {"qb_item_id": item_id, "qb_last_synced": snapshot, "qb_synced_at": store.now_iso(), "qb_sync_state": state, "qb_sync_note": note[:300]}


async def sync(db, adapter, company_id: str, actor: Optional[str], *, on: date) -> dict:
    """Read QuickBooks, copy safe changes both ways, mark the rest."""
    settings = store.read_settings(db, company_id)
    cards = store.read_cards(db, company_id)
    by_sku = {c["sku"]: c for c in cards}
    items = await adapter.get_product_items()
    market = (settings.get("posting_states") or ["NY"])[0]
    plan = make_plan(cards, items, approved_prices(store.read_book(db, company_id), market=market, on=on))
    can_write, why_not = writes_allowed(db, company_id, settings)
    failed: list[dict] = []
    linked = {row["sku"]: row["item_id"] for row in plan.link}
    pushed = {row["sku"] for row in plan.push}

    for row in plan.add:
        store.upsert_card(db, company_id, actor, {**{k: v for k, v in row["card"].items() if v is not None},
                                                  **_saved(row["card"]["sku"], row["item_id"], row["snapshot"])})
    for row in plan.pull:
        values = {}
        if "name" in row["values"]:
            values["name"] = row["values"]["name"]
        if "price" in row["values"]:
            case_price = _to_case(row["values"]["price"], by_sku[row["sku"]])
            if case_price:
                values["sell_price_per_case"] = case_price
        if row["sku"] not in pushed:
            values.update(_saved(row["sku"], row["item_id"], row["snapshot"]))
        if values:
            store.update_card(db, company_id, row["sku"], values)
    for row in plan.conflicts:
        store.update_card(db, company_id, row["sku"], {
            "qb_sync_state": "conflict", "qb_sync_note": row["why"][:300], **({"qb_item_id": row["item_id"]} if row.get("item_id") else {})})
    sent = 0
    for row in [*plan.push, *plan.create]:
        item_id = row.get("item_id")
        if not can_write:
            store.update_card(db, company_id, row["sku"], {"qb_sync_state": "to_quickbooks", "qb_sync_note": why_not,
                                                           **({"qb_item_id": item_id} if row["sku"] in linked else {})})
            continue
        store.audit(db, company_id, "quickbooks_product_write_requested", actor,
                    {"sku": row["sku"], "action": "update" if item_id else "create", "fields": sorted(row["values"])})
        try:
            if item_id:
                result = await adapter.update_product_item(item_id, row["values"])
            else:
                key = str(uuid.uuid5(_NAMESPACE, f"{company_id}:{row['sku']}"))
                result = await adapter.create_product_item(row["values"], idempotency_key=key)
            snapshot = {"name": result["name"], "sku": result.get("sku") or "", "price": money(result.get("price"))}
            wanted = row["values"]
            wrong = [k for k in wanted if wanted[k] is not None and (snapshot[k] or "") != (wanted[k] or "")]
            if wrong:
                raise RuntimeError("QuickBooks saved something different")
            store.update_card(db, company_id, row["sku"], _saved(row["sku"], result["id"], snapshot))
            sent += 1
        except Exception as exc:
            log.warning("QuickBooks product write failed (%s)", type(exc).__name__)
            note = exc.message if isinstance(exc, ProductSyncError) else "QuickBooks did not accept this product. Try again, or check it there"
            failed.append({"sku": row["sku"], "why": note})
            store.update_card(db, company_id, row["sku"], {"qb_sync_state": "failed", "qb_sync_note": note[:300]})
    store.audit(db, company_id, "quickbooks_product_sync", actor, {**plan.counts(), "sent": sent, "failed": len(failed)})
    return {**plan.counts(), "sent": sent, "waiting": 0 if can_write else len(plan.push) + len(plan.create), "failed": failed,
            "conflict_rows": plan.conflicts, "sending_on": can_write, "sending_off_reason": why_not}


class ProductSyncError(RuntimeError):
    """A QuickBooks refusal with a message that is safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def settle_conflict(db, company_id: str, sku: str, keep: str, item: Mapping[str, Any]) -> None:
    """A person picked a side; the next sync copies it across."""
    card = next((c for c in store.read_cards(db, company_id) if c["sku"] == sku), None)
    if card is None:
        raise ProductSyncError("Product not found")
    theirs = {"name": item["name"], "sku": item.get("sku") or "", "price": money(item.get("price"))}
    values: dict[str, Any] = {"qb_item_id": item["id"], "qb_sync_state": "to_quickbooks" if keep == "lion_bi" else "in_sync", "qb_sync_note": ""}
    if keep == "quickbooks":
        values["name"] = theirs["name"]
        price = _to_case(theirs["price"], card)
        if price:
            values["sell_price_per_case"] = price
    # Treat QuickBooks' values as "last synced": only our side now differs.
    values.update(qb_last_synced=theirs, qb_synced_at=store.now_iso())
    store.update_card(db, company_id, sku, values)
