"""
A finished call's transcript → a suggested summary, tasks and thank-you email.

Everything returned is a suggestion for a person to check. A task is kept only
if the words it is based on are really in the transcript.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Optional

from app.communications.followups import AICall, checked_items
from app.communications.untrusted import DATA_ONLY_PREAMBLE, fence, neutralize

MAX_TRANSCRIPT_CHARS = 400_000   # several hours of talking
MAX_SUMMARY_POINTS = 8


class ReviewFailed(Exception):
    """The AI gave no usable answer."""


def build_prompt(transcript: str) -> str:
    return (
        "You review a business call for a small beverage importer/distributor.\n"
        f"{DATA_ONLY_PREAMBLE}\n\n"
        f"{fence('CALL', transcript, MAX_TRANSCRIPT_CHARS)}\n\n"
        "Each line is \"speaker: words\". Speech recognition makes mistakes; if a number, price, "
        "date or name is unclear, say it is unclear.\n"
        "Write in the main language of the call (English or Spanish). Return ONLY this JSON:\n"
        '{"language": "en" or "es",\n'
        ' "summary": [3 to 8 short sentences: decisions, prices or quantities discussed, open questions],\n'
        ' "tasks": [{"quote": exact words copied from ONE line, "title": short task, '
        '"owner": the person who will do it, or null}],\n'
        ' "email": {"subject": "...", "body": "a short thank-you email to the other company: what was agreed '
        'and next steps, ending with a closing but no name"}}\n'
        "Only include tasks someone really agreed to or asked for. Never invent facts, tasks, owners or dates. "
        "Do not judge how anyone performed. Leave private or personal remarks out of everything."
    )


async def review(transcript: str, ai_call: AICall, call_date: date) -> dict:
    # The same text the AI sees, so its quotes can be found again.
    seen = neutralize(transcript, MAX_TRANSCRIPT_CHARS)
    answer = await ai_call(build_prompt(seen))
    match = re.search(r"\{.*\}", answer or "", re.S)
    try:
        data = json.loads(match.group(0)) if match else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("summary"), list):
        raise ReviewFailed()
    summary = [s.strip()[:600] for s in data["summary"] if isinstance(s, str) and s.strip()][:MAX_SUMMARY_POINTS]
    if not summary:
        raise ReviewFailed()
    tasks = checked_items(data.get("tasks"), seen, call_date, owner_may_be_speaker=True)
    return {
        "language": "es" if data.get("language") == "es" else "en",
        "summary": summary,
        "tasks": [{"title": t.title, "owner_name": t.owner_name, "due_date": t.due_date, "quote": t.source_text}
                  for t in tasks],
        "email": _email(data.get("email")),
        "complete": len(transcript) <= MAX_TRANSCRIPT_CHARS,
    }


def _email(value: object) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    subject, body = value.get("subject"), value.get("body")
    if not isinstance(subject, str) or not isinstance(body, str) or not body.strip():
        return None
    return {"subject": " ".join(subject.split())[:200], "body": body.strip()[:8000]}
