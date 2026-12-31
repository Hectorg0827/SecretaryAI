"""Ask a sales rep by email "is this right?", and read the answer.

The email waits in Pending Approvals like every other email. It goes only to
the rep the order belongs to. A plain YES settles what was asked; anything else
is shown to order entry in the rep's own words. An answer never enters an order.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Mapping, Optional

from app.intelligence.sales_ops.common import clean
from app.intelligence.sales_ops.order_match import ASSUMED, UNCLEAR, check_back_message, fold
from app.order_entry import read, store

log = logging.getLogger(__name__)
SUBJECT = "please confirm this order"
WAITING, ANSWERED = "Waiting for the rep to confirm", "The rep asked for a change. Correct the order, then press Done"
EDITED = "The order changed after the rep confirmed it"
_CODE = re.compile(r"\[R-([0-9A-F]{8})-([0-9A-F]{8})\]", re.I)
_REPLY = re.compile(r"^(?:(?:re|rv|fwd?|aw|sv)\s*:\s*)+", re.I)
_WORD = r"(?:yes|yeah|yep|ok|okay|correct|confirmed|confirm|right|perfect|good|all good|s[ií]|correcto|confirmado|perfecto|todo bien)"
_YES = re.compile(rf"^{_WORD}(?:[\s,.!]+(?:{_WORD}|sir|thanks|thank you|gracias))*[\s.!]*$", re.I)
_THANKS = re.compile(r"^(?:thanks|thank you|thx|gracias|saludos|regards|best)[\s,.!]*$", re.I)
_END = re.compile(r"^(?:--|__|sent from|enviado desde|get outlook)", re.I)


class AskError(RuntimeError):
    """The rep was not asked; the message is safe to show. ``again``: worth trying later."""

    def __init__(self, message: str, again: bool = False):
        super().__init__(message)
        self.again = again


def code_of(order: Mapping[str, Any]) -> str:
    """Names the order and exactly what was asked, so a late yes to an older email cannot pass for a new one."""
    return f"R-{str(order['id'])[:8]}-{fingerprint(order['match_result'])[:8]}".upper()


def fingerprint(match: Mapping[str, Any]) -> str:
    """Customer, products and quantities: what a rep says yes to."""
    goods = sorted((x.get("item_id") or x.get("asked") or "", str(x.get("qty") or "")) for x in match["lines"] if not x.get("removed"))
    return hashlib.sha256(json.dumps([match["customer"]["customer_id"], goods]).encode()).hexdigest()


def hold(match: dict, state: str, choices: Mapping[str, Any], note: str = "") -> None:
    """While the rep has not settled it, the order is not ready."""
    waiting = {"asked": WAITING, "changed": EDITED if note == EDITED else ANSWERED}.get(state, "")
    match["rep_wait"] = "" if choices.get("rep_ok") else waiting
    if match["rep_wait"]:
        match["ready"] = False
        match["problems"] = [match["rep_wait"], *match["problems"]]


def said_yes(body: str, rep_name: str) -> bool:
    lines = [x.strip() for x in read.newest_text(body).splitlines() if x.strip()]
    if not lines or len(lines[0]) > 80 or not _YES.match(lines[0]):
        return False
    name = set(fold(rep_name).split())
    for line in lines[1:]:
        if _END.match(line):
            return True
        # Anything we do not know may be a change, so a person reads it.
        if not _THANKS.match(line) and not (name and set(fold(line).split()) <= name):
            return False
    return True


def _rep(db, company_id: str, order: Mapping[str, Any]) -> Optional[dict]:
    if not order.get("assigned_rep_id"):
        return None
    found = store.rows(db.table("users").select("id,email,full_name").eq("company_id", company_id).eq("id", order["assigned_rep_id"])
                       .eq("is_active", True).execute())
    return found[0] if found and found[0].get("email") else None


def _accounts(db, company_id: str, rep_id: str) -> tuple[set[str], set[str]]:
    """(this rep's customers, other reps' customers)."""
    mine, others, start = set(), set(), 0
    while True:
        page = store.rows(db.table("accounts").select("qb_customer_id,assigned_rep_id").eq("company_id", company_id).order("id").range(start, start + 999).execute())
        for a in page:
            if a.get("qb_customer_id") and a.get("assigned_rep_id"):
                (mine if str(a["assigned_rep_id"]) == str(rep_id) else others).add(str(a["qb_customer_id"]))
        if len(page) < 1000:
            return mine, others
        start += 1000


async def ask(db, company_id: str, order: Mapping[str, Any], actor: str) -> dict:
    """Write the email for one order. Returns the order as saved."""
    from app.actions.engine import ActionEngine

    match = order.get("match_result")
    if not match or not any(not x.get("removed") for x in match["lines"]):
        raise AskError("There is nothing to ask yet. Add the products first")
    rep = _rep(db, company_id, order)
    if not rep:
        raise AskError("This order has no active sales rep with an email address")
    theirs, others = _accounts(db, company_id, rep["id"])
    # A rep is never shown other reps' customers.
    customer = {**match["customer"], "candidates": [c for c in match["customer"]["candidates"] if c["customer_id"] in theirs]}
    if customer["customer_id"] in others:
        customer.update(status=UNCLEAR, name="", address="", note="It is not one of your accounts. Reply with the full name and address")
    shown = {**match, "customer": customer}
    message = check_back_message(shown, rep_name=clean(rep.get("full_name"), 60).split(" ")[0])
    choices = {**(order.get("match_choices") or {}), "asked_about": fingerprint(match)}
    for old in ("rep_ok", "asked_draft", "asked_body"):
        choices.pop(old, None)
    waiting = {**match, "problems": [p for p in match["problems"] if p not in (WAITING, ANSWERED, EDITED)]}
    hold(waiting, "asked", choices)
    before = {k: order.get(k) for k in ("check_back", "check_back_note", "check_back_at", "match_choices", "match_result")}

    def save(values: Mapping[str, Any], seen: Any) -> list[dict]:
        return store.rows(db.table("order_queue").update({**values, "updated_at": store.now_iso()}).eq("company_id", company_id).eq("id", order["id"])
                          .eq("updated_at", seen).in_("entry_state", ("none", "failed")).in_("status", ("needs_review", "new", "checked", "on_hold")).execute())
    saved = save({"check_back": "asked", "check_back_note": "", "check_back_at": store.now_iso(), "match_choices": choices, "match_result": waiting}, order["updated_at"])
    if len(saved) != 1:
        raise AskError("The order changed meanwhile. Reload and try again")
    try:
        done = await ActionEngine(db).process("email_reply", {
            "to": rep["email"], "subject": f"{message['subject']} [{code_of(order)}]", "body": message["body"],
            "source": "order_check_back", "requested_by": actor}, company_id, actor)
        if not done.get("draft_id"):
            raise RuntimeError("no draft")
    except Exception as exc:
        log.warning("Rep check-back not written (%s)", type(exc).__name__)
        save(before, saved[0]["updated_at"])
        raise AskError("The email could not be written. If automation is paused, turn it on first", again=True) from exc
    # Remember which email it was: a person may still edit it while approving.
    linked = save({"match_choices": {**choices, "asked_draft": done["draft_id"], "asked_body": _digest(message["body"])}}, saved[0]["updated_at"])
    return linked[0] if linked else saved[0]


def _digest(body: Any) -> str:
    return hashlib.sha256(" ".join(str(body or "").split()).encode()).hexdigest()


def _sent_as_written(db, company_id: str, choices: Mapping[str, Any]) -> bool:
    """Did the rep get exactly what we wrote? An edited email may have asked about something else."""
    if not choices.get("asked_draft"):
        return False
    found = store.rows(db.table("drafts").select("id,content").eq("company_id", company_id).eq("id", choices["asked_draft"]).execute())
    return len(found) == 1 and _digest((found[0].get("content") or {}).get("body")) == choices.get("asked_body")


def is_answer(subject: str) -> bool:
    return _REPLY.sub("", subject.strip()).lower().startswith(SUBJECT)


def take_answer(db, company_id: str, message: Any) -> bool:
    """Keep a rep's reply on its order. False when it is not an answer to one of our questions."""
    code = _CODE.search(message.subject)
    if not code or not is_answer(message.subject):
        return False
    senders = store.rows(db.table("users").select("id,email,full_name").eq("company_id", company_id).eq("is_active", True).execute())
    rep = next((u for u in senders if str(u.get("email") or "").lower() == message.from_email), None)
    if not rep:
        return False
    orders = store.rows(db.table("order_queue").select("*").eq("company_id", company_id).eq("assigned_rep_id", rep["id"])
                        .in_("check_back", ("asked", "confirmed", "changed")).order("created_at", desc=True).limit(1000).execute())
    order = next((o for o in orders if str(o["id"])[:8].upper() == code.group(1).upper() and o.get("status") != "cancelled"), None)
    if not order:
        return False
    choices = dict(order.get("match_choices") or {})
    seen = hashlib.sha256(message.id.encode()).hexdigest()[:16]
    if seen in (choices.get("answers") or []):
        return True
    choices["answers"] = [*(choices.get("answers") or []), seen][-20:]
    match, words = order["match_result"], clean(read.newest_text(message.body), 900)
    documents = [f for f in message.files if read.suffix(f.name) not in read.PICTURES or f.size >= read.MIN_PICTURE]     # a small picture is a signature
    yes, same = said_yes(message.body, rep.get("full_name") or "") and not documents, code_of(order).endswith(code.group(2).upper())
    as_written = yes and same and _sent_as_written(db, company_id, choices)
    if as_written:
        state = "confirmed"
        choices["asked_about"] = fingerprint(match)
        choices.pop("rep_ok", None)
        # The rep saw these exact names, so what we had worked out is settled.
        if match["customer"]["status"] == ASSUMED and match["customer"]["customer_id"] not in _accounts(db, company_id, rep["id"])[1]:
            choices["customer_id"] = match["customer"]["customer_id"]
        lines = {k: dict(v) for k, v in (choices.get("lines") or {}).items()}
        for line in match["lines"]:
            if not line.get("removed") and line["status"] == ASSUMED and line["item_id"]:
                lines.setdefault(str(line["n"]), {})["item_id"] = line["item_id"]
        choices["lines"] = lines
    else:
        state = "changed"
        choices.pop("rep_ok", None)
        if yes and same:
            words = f"{words} (The email was edited before it was sent, so compare it with this order)"
        elif yes:
            words = f"{words} (The order was changed after we asked, so ask again)"
        elif documents:
            words = f"{words} (There is a file on the reply; open it in your mailbox)"
    values = {"check_back": state, "check_back_note": words or "The reply has no text. Open it in your mailbox", "check_back_at": store.now_iso(),
              "match_choices": choices, "updated_at": store.now_iso()}
    if order.get("entry_state") in ("none", "failed"):
        if state == "changed":
            # On hold from this moment, even if QuickBooks cannot be read right now.
            held = {**match, "problems": [p for p in match["problems"] if p not in (WAITING, ANSWERED, EDITED)]}
            hold(held, state, choices)
            values["match_result"] = held
        values["collected_at"] = None        # match it again in this same run
    saved = store.rows(db.table("order_queue").update(values).eq("company_id", company_id).eq("id", order["id"]).eq("updated_at", order["updated_at"])
                       .eq("entry_state", order["entry_state"]).execute())
    if len(saved) != 1:
        raise RuntimeError("The order changed meanwhile")
    return True
