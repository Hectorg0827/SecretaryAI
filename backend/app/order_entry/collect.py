"""Gather orders into order entry and match them. Never enters or sends anything."""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from app.bill_backs import requests
from app.communications.triage import classify_by_rules, normalize_provider_message
from app.intelligence.sales_ops.common import clean
from app.intelligence.sales_ops.order_match import Catalog, build_match, code, parse_short_order
from app.order_entry import check_back, mail, read, store
from app.utils.company_date import company_today

log = logging.getLogger(__name__)
FIRST_LOOK = timedelta(days=2)
OVERLAP = timedelta(minutes=15)


def ai_reader(company_id: str) -> Optional[read.AICall]:
    from app.config import get_settings
    key = getattr(get_settings(), "anthropic_api_key", "") or ""
    if not key or key.startswith("test-"):
        return None

    async def ask(content: list[dict]) -> str:
        from app.ai.model_router import model_for
        from app.ai.switchboard import Switchboard
        response = await Switchboard(company_id, None).messages.create(
            task="read_order", model=model_for("read_order"), max_tokens=8000, messages=[{"role": "user", "content": content}])
        return "".join(getattr(b, "text", "") or "" for b in response.content)
    return ask


class Books:
    """What an order is matched against: QuickBooks customers, products and approved prices."""

    def __init__(self, customers: list[dict], items: list[dict], book: list[dict], remembered: dict, today: Any):
        self.customers, self.catalog, self.book = customers, Catalog(items), book
        self.remembered, self.today = remembered, today

    @classmethod
    async def load(cls, db, company_id: str, adapter: Any) -> "Books":
        customers = await adapter.get_customer_addresses()
        items = await adapter.get_order_catalog()
        try:
            book = store.rows(db.table("pricing_price_book").select(
                "sku,customer_ref,list_price_per_case,effective_from,effective_to,revision,status,currency,market_code,channel,"
                "package_label").eq("company_id", company_id).eq("status", "approved").execute())
        except Exception:
            log.warning("Price book unavailable for order entry")
            book = []
        return cls(customers, items, book, store.remembered_words(db, company_id), company_today(db, company_id))

    def match(self, asked: Mapping[str, Any], choices: Mapping[str, Any] | None = None) -> dict:
        first = build_match(asked=asked, customers=self.customers, catalog=self.catalog, book=self.book, choices=choices, on=self.today)
        words = self.remembered.get(first["customer"]["customer_id"])
        if not words:
            return first
        return build_match(asked=asked, customers=self.customers, catalog=self.catalog, book=self.book, remembered=words,
                           choices=choices, on=self.today)


def match_fields(match: Mapping[str, Any]) -> dict:
    """Order row columns that follow from a match, so the ship check and reports keep working."""
    customer = match["customer"]
    lines = [{"sku": line["sku"] or line["item_name"] or line["asked"] or "?", "description": line["item_name"] or line["asked"],
              "qty": line["qty"] or "0", "unit_price": line["price"], "parsed_unverified": line["status"] != "matched"}
             for line in match["lines"] if not line.get("removed")]
    return {"match_result": match, "lines": lines, "account_ref": customer["customer_id"], "account_name": customer["name"][:150],
            "ship_state": customer["state"] if len(customer["state"]) == 2 else ""}


def _ref(message_id: str, n: int) -> str:
    base = message_id if len(message_id) <= 120 else "sha256:" + hashlib.sha256(message_id.encode()).hexdigest()
    return base if n == 0 else f"{base}#{n + 1}"


def _might_be_order(message: mail.Message, provider: str, rules: list[dict], customers: set[str], team: Mapping[str, dict]) -> bool:
    if check_back.is_answer(message.subject):
        return False
    email = normalize_provider_message(provider, {
        "id": message.id, "from": message.from_name, "from_email": message.from_email, "subject": message.subject,
        "body": message.body, "attachments": [f.name for f in message.files]})
    if classify_by_rules(email, rules).category == "order":
        return True
    # Reps and customers often send only "2 brugal 4 presidente", or just a file.
    if message.from_email in customers or message.from_email in team:
        return bool(parse_short_order(read.newest_text(message.body))["lines"]) or any(
            read.suffix(f.name) in read.READABLE for f in message.files)
    return False


async def _read_message(message: mail.Message, ask: Optional[read.AICall]) -> list[dict]:
    """The orders in one message: one for each order file, or one from the text."""
    text = read.newest_text(message.body)
    problems, orders, unread = [], [], False
    for file in message.files:
        kind = read.suffix(file.name)
        if file.skipped:
            problems.append(f"{clean(file.name, 80)} was not read: {file.skipped}")
            unread = True
            continue
        if kind not in read.READABLE:
            problems.append(f"{clean(file.name, 80)} was not read: this kind of file cannot be read")
            unread = unread or kind in (".doc", ".docx", ".xls", ".heic", ".tif", ".tiff", ".zip", ".rtf")
            continue
        if kind in read.PICTURES and file.size < read.MIN_PICTURE:
            continue
        try:
            found = await read.read_file(file.name, await file.load(), ask)
        except read.Unreadable as exc:
            problems.append(f"{clean(file.name, 80)} was not read: {exc}")
            unread = True
            continue
        if found["is_order"]:
            orders.append({**found, "file": clean(file.name, 120)})
    body = await read.read_text(text, ask, label="email")
    if not orders:
        if not body["is_order"] and not problems:
            return []
        orders = [{**body, "file": ""}]
    else:
        for order in orders:
            order["customer"] = order["customer"] or body.get("customer", "")
            order["place"] = order["place"] or body.get("place", "")
            if body["is_order"] and body["lines"]:
                order["warnings"] = [*order["warnings"], "The email text also mentions products; read it too"]
    for order in orders:
        order["warnings"] = [*order["warnings"], *problems]
        if unread and not order.get("incomplete"):
            order["incomplete"] = "A file on this email was not read, so something may be missing"
        order["po_number"] = order.get("po_number") or read.po_number(message.subject)
    return orders


async def _emails(db, company_id: str, adapter: Any, since: datetime, customers: list[dict], ask: Optional[read.AICall]) -> dict:
    provider = adapter.email_provider()
    if not provider:
        return {"email": "not_connected", "read": 0, "new": 0}
    messages = await mail.recent(adapter, since)
    team = {str(u.get("email") or "").lower(): u for u in store.rows(
        db.table("users").select("id,email,full_name,role").eq("company_id", company_id).eq("is_active", True).execute())}
    try:
        rules = store.rows(db.table("email_sender_rules").select("*").eq("company_id", company_id).execute())
    except Exception:
        rules = []
    known = {str(c.get("email") or "").lower() for c in customers} - {""}
    new = bill_backs = lost = answers = 0
    try:
        read_bill_backs = requests.read_settings(db, company_id)["read_email"]
    except Exception:
        log.warning("Bill back settings unavailable")
        read_bill_backs = False
    # Oldest first, so the last thing a rep wrote is the one that counts.
    for message in reversed(messages):
        try:
            if check_back.take_answer(db, company_id, message):
                answers += 1
                continue
        except Exception as exc:
            log.warning("One rep answer could not be kept (%s)", type(exc).__name__)
            lost += 1
            continue
        if read_bill_backs:
            try:
                if await requests.take(db, company_id, message, _ref(message.id, 0), ask, set(team)):
                    bill_backs += 1
                    continue
            except Exception as exc:
                log.warning("One bill back email could not be kept (%s)", type(exc).__name__)
                lost += 1
                continue
        if not _might_be_order(message, provider, rules, known, team):
            continue
        if store.rows(db.table("order_queue").select("id").eq("company_id", company_id).eq("source", "email")
                      .eq("source_ref", _ref(message.id, 0)).limit(1).execute()):
            continue
        try:
            orders = await _read_message(message, ask)
        except Exception as exc:
            # Never drop a possible order: a person opens the email instead.
            log.warning("One order email could not be read (%s)", type(exc).__name__)
            orders = [{"lines": [], "warnings": ["This email could not be read. Open it in your mailbox and add the products here"],
                       "file": ""}]
        sender = team.get(message.from_email)
        records = []
        for n, order in enumerate(orders):
            # A team member's own address says nothing about which customer it is for.
            asked = {"customer": order.get("customer", ""), "place": order.get("place", ""),
                     "email": "" if sender else message.from_email, "lines": order["lines"],
                     "incomplete": order.get("incomplete") or ""}
            origin = f"From: {message.from_name} <{message.from_email}>" + (f" | File: {order['file']}" if order["file"] else "")
            records.append({
                "company_id": company_id, "source": "email", "source_ref": _ref(message.id, n), "status": "needs_review",
                "asked": asked, "po_number": clean(order.get("po_number"), 40), "requested_date": order.get("requested_date"),
                "notes": clean(origin, 1000), "raw_excerpt": f"Subject: {clean(message.subject, 200)}\n{message.body}".replace("\x00", "")[:2000],
                "intake_warnings": order["warnings"], "lines": [], "check_back_thread": message.thread_id[:300],
                "assigned_rep_id": sender["id"] if sender and sender.get("role") == "sales_rep" else None,
                "created_by": sender["id"] if sender else None})
        if records:
            new += len(store.rows(db.table("order_queue").upsert(
                records, on_conflict="company_id,source,source_ref", ignore_duplicates=True).execute()))
    if lost:
        # Start from the same point next time; what was already kept is skipped.
        raise RuntimeError(f"{lost} email(s) not kept")
    return {"email": "read", "read": len(messages), "new": new, "bill_backs": bill_backs, "answers": answers}


def _repeat_warning(order: Mapping[str, Any], others: list[dict]) -> Optional[str]:
    """The same purchase order, or the same goods, already waiting or entered."""
    mine = order["match_result"]
    goods = sorted((line["item_id"], line["qty"]) for line in mine["lines"] if line.get("item_id"))
    for other in others:
        if other["id"] == order["id"] or str(other.get("status")) == "cancelled" \
                or str(other.get("created_at") or "") > str(order.get("created_at") or ""):
            continue
        customer = mine["customer"]["customer_id"]
        if not customer or str(other.get("account_ref") or "") != customer:
            continue
        if order.get("po_number") and code(other.get("po_number")) == code(order["po_number"]):
            return f"Possible repeat: PO {order['po_number']} is already in order entry"
        theirs = sorted((line.get("item_id"), line.get("qty")) for line in (other.get("match_result") or {}).get("lines") or []
                        if line.get("item_id"))
        if goods and goods == theirs:
            return "Possible repeat: the same products and quantities are already in order entry"
    return None


def rematch(db, company_id: str, order: dict, books: Books, *, recent: list[dict], extra: Mapping[str, Any] | None = None) -> dict:
    """Match one order again and save it. Refuses if it was entered meanwhile."""
    choices = (extra or {}).get("match_choices", order.get("match_choices")) or {}
    match = books.match((extra or {}).get("asked") or order.get("asked") or asked_from_lines(order), choices)
    order = {**order, "match_result": match}
    repeat = _repeat_warning(order, recent)
    match["repeat"] = repeat or ""
    if repeat and not choices.get("not_repeat"):
        match["ready"] = False
        match["problems"] = [repeat, *match["problems"]]
    incomplete = ((extra or {}).get("asked") or order.get("asked") or {}).get("incomplete") or ""
    match["incomplete"] = incomplete
    if incomplete and not choices.get("complete_ok"):
        match["ready"] = False
        match["problems"] = [incomplete, *match["problems"]]
    if order.get("check_back") == "confirmed" and choices.get("asked_about") and choices["asked_about"] != check_back.fingerprint(match):
        # The rep said yes to something else.
        order.update(check_back="changed", check_back_note=check_back.EDITED)
        extra = {**(extra or {}), "check_back": "changed", "check_back_note": check_back.EDITED}
    check_back.hold(match, str(order.get("check_back") or "none"), choices, order.get("check_back_note") or "")
    if order.get("status") in ("checked", "on_hold"):
        # The stock, price and licence check was for the old details.
        extra = {**(extra or {}), "status": "new", "check_result": None, "checked_at": None, "hold_reason": ""}
    changes = {**match_fields(match), **(extra or {}), "collected_at": order.get("collected_at") or store.now_iso(), "updated_at": store.now_iso()}
    written = store.rows(db.table("order_queue").update(changes).eq("company_id", company_id).eq("id", order["id"])
                         .in_("entry_state", ("none", "failed")).eq("status", order["status"]).execute())
    if len(written) != 1:
        raise RuntimeError("The order changed meanwhile")
    return written[0]


def asked_from_lines(order: Mapping[str, Any]) -> dict:
    """Orders typed as item number and cases, or imported from Shopify."""
    return {"customer": order.get("account_name") or "", "place": "", "email": "", "customer_id": order.get("account_ref") or "",
            "lines": [{"qty": line.get("qty"), "text": line.get("description") or line.get("sku") or "", "sku": line.get("sku") or "",
                       "unit": "", "unit_price": line.get("unit_price")} for line in order.get("lines") or []]}


def recent_orders(db, company_id: str, now: datetime) -> list[dict]:
    return store.rows(db.table("order_queue").select("id,status,account_ref,po_number,match_result,created_at")
                      .eq("company_id", company_id).gte("created_at", (now - timedelta(days=21)).isoformat()).limit(1000).execute())


async def collect(db, company_id: str, adapter: Any, *, now: Optional[datetime] = None, ask: Optional[read.AICall] = None) -> dict:
    """One run: read new emails, then match every order not matched yet."""
    now = now or datetime.now(timezone.utc)
    settings = store.read_settings(db, company_id)
    last = settings.get("last_collected_at")
    since = datetime.fromisoformat(str(last).replace("Z", "+00:00")) - OVERLAP if last else now - FIRST_LOOK
    errors: list[str] = []
    books: Optional[Books] = None
    try:
        books = await Books.load(db, company_id, adapter)
    except Exception as exc:
        log.warning("QuickBooks unavailable for order entry (%s)", type(exc).__name__)
        errors.append("QuickBooks could not be read, so orders are not matched yet")
    result: dict[str, Any] = {"email": "failed", "read": 0, "new": 0}
    mail_ok = True
    try:
        result = await _emails(db, company_id, adapter, since, books.customers if books else [], ask)
    except Exception as exc:
        log.warning("Order emails not fully read (%s)", type(exc).__name__)
        mail_ok = False
        errors.append("Some emails could not be read; they will be tried again")
    matched = ready = asked = 0
    if books:
        recent = recent_orders(db, company_id, now)
        for order in sorted(store.open_orders(db, company_id), key=lambda o: str(o.get("created_at") or "")):
            if order.get("collected_at") or order.get("entry_state") == "sending":
                continue
            try:
                saved = rematch(db, company_id, order, books, recent=recent)
            except Exception as exc:
                log.warning("One order was not matched (%s)", type(exc).__name__)
                errors.append("One order could not be matched")
                continue
            recent = [r for r in recent if r["id"] != saved["id"]] + [saved]
            if settings["check_back_emails"] and saved.get("source") == "email" and saved.get("assigned_rep_id") and saved.get("check_back") == "none" \
                    and not (saved.get("match_choices") or {}).get("asked_about"):
                try:
                    saved = await check_back.ask(db, company_id, saved, "lola")
                    asked += 1
                except check_back.AskError as exc:
                    log.info("Rep not asked: %s", exc)
                    errors.append("One rep could not be asked to confirm" + ("; it will be tried again" if exc.again else ": the order has no active rep email or no products"))
                    if exc.again:
                        db.table("order_queue").update({"collected_at": None}).eq("company_id", company_id).eq("id", saved["id"]).eq("check_back", "none").execute()
            matched += 1
            ready += bool((saved.get("match_result") or {}).get("ready"))
    result.update(matched=matched, ready=ready, asked=asked)
    try:
        if requests.read_settings(db, company_id)["read_email"]:
            await requests.match_waiting(db, company_id, adapter)
    except Exception as exc:
        log.warning("Bill back requests not matched (%s)", type(exc).__name__)
        errors.append("Bill back requests could not be matched yet")
    values: dict[str, Any] = {"last_result": {**result, "at": now.isoformat()}, "last_error": "; ".join(dict.fromkeys(errors))[:300]}
    if mail_ok:
        values["last_collected_at"] = now.isoformat()
    store.save_settings(db, company_id, values)
    return {**result, "errors": errors}
