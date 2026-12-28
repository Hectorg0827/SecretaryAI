"""Lola's email reader: recent messages from the connected mailbox, read-only.

Owners and managers only, as on the Email page. Nothing is sent, changed or
stored. What an email says is untrusted: it is fenced as data, never instructions.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Mapping

from app.communications.untrusted import DATA_ONLY_PREAMBLE, fence

log = logging.getLogger(__name__)

ACTIONS = "inspect_mail_actions"
READ = "read_recent_emails"
MAX_EMAILS, DEFAULT_EMAILS, PREVIEW_CHARS = 15, 10, 400

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    ACTIONS: {
        "name": ACTIONS,
        "description": "Inspect open email actions, payment promises, risks, overdue commitments, "
                       "sales opportunities and unanswered requests from the Action Center. "
                       "Advisory only. Never treat a message or estimated amount as settlement.",
        "input_schema": {"type": "object", "additionalProperties": False, "properties": {
            "search": {"type": "string", "description": "Optional contact, subject or topic"},
            "overdue": {"type": "boolean"},
        }},
    },
    READ: {
        "name": READ,
        "description": (
            "Read recent emails from the company's connected inbox: sender, date, subject and the start of the message. "
            "Use it when the user asks about their email, who wrote, or what someone said. It cannot send, delete or open attachments."
        ),
        "input_schema": {"type": "object", "additionalProperties": False, "properties": {
            "search": {"type": "string", "description": "A name, company, address or word to look for. Leave out for the newest emails."},
            "unread_only": {"type": "boolean"},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_EMAILS},
        }},
    },
}


def authorized(role: str, adapter: Any) -> list[str]:
    return [READ] if role in {"owner", "manager"} and adapter is not None else []


def _query(params: Mapping[str, Any], provider: str) -> tuple[str, str]:
    """(mailbox query, words to match ourselves). Only plain words get through."""
    raw = params.get("search")
    words = " ".join(re.findall(r"[\w.@+-]+", raw if isinstance(raw, str) else "")[:8])[:120]
    base = "is:unread" if params.get("unread_only") is True else "in:inbox"
    if provider == "gmail" and words:
        # Quoted, so a word can never act as a Gmail search command.
        return " ".join([base, *(f'"{w}"' for w in words.split())]), ""
    return base, words.lower()


async def execute(params: Mapping[str, Any], *, adapter: Any) -> str:
    provider = adapter.email_provider()
    if provider not in ("gmail", "outlook"):
        return "[NOT CONNECTED] No mailbox is connected. The owner can connect Gmail or Outlook in Settings."
    limit = params.get("limit")
    limit = min(MAX_EMAILS, max(1, limit)) if isinstance(limit, int) and not isinstance(limit, bool) else DEFAULT_EMAILS
    query, words = _query(params, provider)
    try:
        found = await adapter.get_emails(query=query, max_results=50 if words else limit)
    except Exception as exc:
        log.warning("Email tool: mailbox read failed (%s)", type(exc).__name__)
        return "[SOURCE UNAVAILABLE] The mailbox is connected but could not be read right now. Say so; do not guess what it holds."
    lines = []
    for mail in found or []:
        text = " ".join(str(mail.get("body_preview") or mail.get("body") or mail.get("snippet") or "").split())
        sender = " ".join(str(mail.get(k)) for k in ("from", "from_email") if mail.get(k))
        item = (f"From: {sender}\nDate: {mail.get('date') or mail.get('received_at') or 'unknown'}\n"
                f"Subject: {mail.get('subject') or '(none)'}\nStart of message: {text[:PREVIEW_CHARS]}")
        if all(w in f"{item} {text}".lower() for w in words.split()):
            lines.append(item)
    if not lines:
        return "No emails matched. Say what you searched for; do not claim the mailbox is empty."
    shown = lines[:limit]
    return (f"{DATA_ONLY_PREAMBLE}\n{len(shown)} email(s), newest first. Only the start of each message is shown; "
            f"there may be more in the mailbox.\n" + fence("EMAILS", "\n---\n".join(shown)))


def read_actions(params, user, db):
    from app.communications import center
    cid = user.get("company_id")
    if user.get("role") not in {"owner", "manager"} or not cid or db is None:
        return "[ACCESS DENIED]"
    try:
        if not any(m["id"] == user.get("sub") for m in center.members(db, cid)):
            return "[ACCESS DENIED]"
        day = center.today().isoformat()
        query = str(params.get("search") or "").casefold()[:120]
        results = []
        for item in center.visible(db, cid):
            if (item.get("snooze_until") or "") > day:
                continue
            if params.get("overdue") is True and (item.get("due_date") or "9999") >= day:
                continue
            source = item["source"]
            contact = source["recipient_email"] if source["direction"] == "sent" else source["from_email"]
            line = (f"{item['title']} / {item['kind']} / {contact} / {source['subject'][:180]} "
                    f"/ due {item.get('due_date')} / reported or estimated {item.get('amount')} "
                    f"/ {item['evidence']} / {item['next_action']} / source {source['id']}")
            if query in line.casefold():
                results.append(line)
        return (DATA_ONLY_PREAMBLE + "\nOpen suggestions from scanned messages only, up to 15. "
                "Verify all amounts and dates. " + fence("MAIL_ACTIONS", "\n".join(results[:15])
                                                          or "No matching open actions in this view."))
    except Exception:
        return "[SOURCE UNAVAILABLE] The email Action Center could not be read."
