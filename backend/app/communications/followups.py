"""Meeting notes → follow-up tasks (stored in ``email_followups``).

Deterministic extraction first: lines marked as actions ("Action:", "TODO",
"- [ ]", "follow up", "Acción:", "Pendiente:", "Seguimiento:") or sentences of
the form "<Name> to/will/va a <do something>". Owner and due date are taken
only when the line states them. An optional AI pass sees the notes inside
data-only markers and may only return items whose text is found in the notes,
so it cannot invent tasks.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional

from app.communications.untrusted import DATA_ONLY_PREAMBLE, fence

MAX_NOTES_CHARS = 50_000
MAX_ITEMS = 50

_MARKER_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:\[\s?\]\s*)?"
    r"(?:action(?:\s+item)?s?|todo|to-do|follow[- ]?up|next\s+step|ai|"
    r"acci[oó]n|pendiente|seguimiento|tarea|pr[oó]ximo\s+paso)\s*[:\-–](.+)$",
    re.I,
)
_CHECKBOX_RE = re.compile(r"^\s*(?:[-*•]\s*)?\[\s?\](.+)$")
_OWNER_VERB_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?@?([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+)?)\s+"
    r"(to|will|needs\s+to|should|must|va\s+a|debe|tiene\s+que|se\s+encarga\s+de)\s+(.{4,})$"
)
_OWNER_TAG_RE = re.compile(r"(?:\bowner|\bresponsable|\bassigned\s+to|\basignado\s+a)\s*[:\-]\s*@?([A-Za-zÁÉÍÓÚÑáéíóúñ][\wáéíóúñ ]{0,40}?)(?=[,;.)]|\s+(?:by|due|para|antes)\b|$)", re.I)
_AT_RE = re.compile(r"@([A-Za-zÁÉÍÓÚÑáéíóúñ][\wáéíóúñ]{1,30})")
_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_US_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "lunes": 0, "martes": 1, "miercoles": 2, "miércoles": 2, "jueves": 3, "viernes": 4,
    "sabado": 5, "sábado": 5, "domingo": 6,
}
_BY_DAY_RE = re.compile(r"\b(?:by|before|on|due|para\s+el|antes\s+del?|el)\s+(" + "|".join(_WEEKDAYS) + r")\b", re.I)
_RELATIVE = {"tomorrow": 1, "mañana": 1, "manana": 1, "next week": 7, "la proxima semana": 7,
             "la próxima semana": 7, "end of week": None, "fin de semana": None}
_NOT_OWNERS = {"we", "i", "they", "nosotros", "yo", "ellos", "the", "el", "la", "it", "this", "esto"}


@dataclass
class FollowUp:
    title: str
    owner_name: Optional[str]
    due_date: Optional[str]
    line_number: int
    source_text: str
    method: str = "rules"

    def to_dict(self) -> dict:
        return asdict(self)


def _due(text: str, meeting_date: date) -> Optional[str]:
    m = _ISO_RE.search(text)
    if m:
        try:
            return date.fromisoformat(m.group(1)).isoformat()
        except ValueError:
            return None
    m = _US_RE.search(text)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
        except ValueError:
            return None
    low = text.lower()
    m = _BY_DAY_RE.search(low)
    if m:
        target = _WEEKDAYS[m.group(1).lower()]
        delta = (target - meeting_date.weekday()) % 7 or 7
        return (meeting_date + timedelta(days=delta)).isoformat()
    for phrase, days in _RELATIVE.items():
        if re.search(rf"(?<![a-záéíóúñ]){re.escape(phrase)}(?![a-záéíóúñ])", low):
            if days is None:
                return (meeting_date + timedelta(days=(4 - meeting_date.weekday()) % 7)).isoformat()
            return (meeting_date + timedelta(days=days)).isoformat()
    return None


def _owner(text: str) -> Optional[str]:
    m = _OWNER_TAG_RE.search(text)
    if m:
        return m.group(1).strip()[:120]
    m = _AT_RE.search(text)
    if m:
        return m.group(1)[:120]
    return None


def extract_followups(notes: str, meeting_date: Optional[date] = None) -> list[FollowUp]:
    if not isinstance(notes, str):
        raise ValueError("Notes must be text")
    meeting_date = meeting_date or datetime.now(timezone.utc).date()
    found: list[FollowUp] = []
    seen: set[str] = set()
    for number, raw in enumerate(notes[:MAX_NOTES_CHARS].splitlines(), 1):
        line = raw.strip()
        if len(line) < 4:
            continue
        title = owner = None
        m = _MARKER_RE.match(line) or _CHECKBOX_RE.match(line)
        if m:
            title = m.group(1).strip()
            owner = _owner(title)
            if not owner:
                om = _OWNER_VERB_RE.match(title)
                if om and om.group(1).lower() not in _NOT_OWNERS:
                    owner = om.group(1)
        else:
            om = _OWNER_VERB_RE.match(line)
            if om and om.group(1).lower() not in _NOT_OWNERS:
                title, owner = line.lstrip("-*• ").strip(), om.group(1)
        if not title:
            continue
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(FollowUp(title=title[:500], owner_name=owner, due_date=_due(title, meeting_date),
                              line_number=number, source_text=raw.strip()[:500]))
        if len(found) >= MAX_ITEMS:
            break
    return found


AICall = Callable[[str], Awaitable[str]]


def build_ai_prompt(notes: str) -> str:
    return (
        "You extract follow-up tasks from meeting notes for a small beverage distributor.\n"
        f"{DATA_ONLY_PREAMBLE}\n\n"
        f"{fence('NOTES', notes, MAX_NOTES_CHARS)}\n\n"
        "Return ONLY a JSON array. Each item: {\"quote\": exact text copied from the notes, "
        "\"title\": short task, \"owner\": name or null}. Only include real follow-ups. "
        "Do not invent tasks, owners or dates."
    )


async def extract_with_ai(notes: str, ai_call: AICall, meeting_date: Optional[date] = None) -> list[FollowUp]:
    """AI extraction; every item must quote the notes verbatim or it is dropped."""
    meeting_date = meeting_date or datetime.now(timezone.utc).date()
    try:
        text = await ai_call(build_ai_prompt(notes))
        match = re.search(r"\[.*\]", text or "", re.S)
        data = json.loads(match.group(0)) if match else []
    except Exception:
        return []
    return checked_items(data, notes[:MAX_NOTES_CHARS], meeting_date)


def checked_items(data: object, notes: str, meeting_date: date, *,
                  owner_may_be_speaker: bool = False) -> list[FollowUp]:
    """Keep only the AI's tasks whose quoted words are really in the notes."""
    if not isinstance(data, list):
        return []
    lines = notes.splitlines()
    out: list[FollowUp] = []
    for item in data[:MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or "").strip()
        title = str(item.get("title") or "").strip()[:500]
        if len(quote) < 4 or not title:
            continue
        number = next((i for i, l in enumerate(lines, 1) if quote.lower() in l.lower()), None)
        if number is None:
            continue   # not in the notes → would be fabricated
        owner = item.get("owner")
        owner = str(owner).strip()[:120] if owner else None
        # An owner must be named in the quoted text; in a transcript ("Ana: I'll
        # send it") the speaker at the start of the line counts too.
        named_in = lines[number - 1] if owner_may_be_speaker else quote
        if owner and owner.lower() not in named_in.lower():
            owner = None
        out.append(FollowUp(title=title, owner_name=owner, due_date=_due(quote, meeting_date),
                            line_number=number, source_text=lines[number - 1].strip()[:500], method="ai"))
    return out


def merge(rule_items: list[FollowUp], ai_items: list[FollowUp]) -> list[FollowUp]:
    lines = {i.line_number for i in rule_items}
    return rule_items + [i for i in ai_items if i.line_number not in lines]
