"""
Remember what the AI said about an email, so the inbox does not pay to read the
same email again every time it opens.

Kept in Redis for two weeks, then gone. Each entry is encrypted, because a
summary repeats what the email said, and belongs to one company and one exact
email text: if the email or the question we ask about it changes, it is read
again. If Redis is down, every email is simply read as before.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Optional

from app.config import get_settings
from app.utils.encryption import decrypt, encrypt

log = logging.getLogger(__name__)

KEEP_SECONDS = 14 * 24 * 3600
TIMEOUT_SECONDS = 1
# Raise this when the wording of the request to the AI changes.
PROMPT_VERSION = "1"
PRIORITIES = frozenset({"high", "medium", "low"})


def valid(analysis: object) -> Optional[dict]:
    """The three fields we use, or None when the AI's answer is not usable."""
    if not isinstance(analysis, dict) or analysis.get("priority") not in PRIORITIES:
        return None
    if not isinstance(analysis.get("summary"), str) or not isinstance(analysis.get("action_needed"), str):
        return None
    return {name: analysis[name] for name in ("priority", "summary", "action_needed")}


def _key(company_id: str, email: dict) -> str:
    seen_by_ai = [str(company_id), PROMPT_VERSION, str(email.get("id")), str(email.get("from")),
                  str(email.get("subject")), str(email.get("snippet") or "")[:300]]
    return "email-analysis:" + hashlib.sha256(json.dumps(seen_by_ai).encode()).hexdigest()


def _redis():
    import redis

    return redis.from_url(get_settings().redis_url, decode_responses=True,
                          socket_connect_timeout=TIMEOUT_SECONDS, socket_timeout=TIMEOUT_SECONDS)


def _load(keys: list[str]) -> list[Optional[dict]]:
    client = _redis()
    try:
        found = client.mget(keys)
    finally:
        client.close()
    out: list[Optional[dict]] = []
    for value in found:
        try:
            out.append(valid(json.loads(decrypt(value, get_settings().secret_key))) if value else None)
        except Exception:  # an old encryption key or a damaged entry: read the email again
            out.append(None)
    return out


def _save(entries: dict[str, dict]) -> None:
    client = _redis()
    try:
        with client.pipeline(transaction=False) as pipe:
            for key, analysis in entries.items():
                pipe.set(key, encrypt(json.dumps(analysis), get_settings().secret_key), ex=KEEP_SECONDS)
            pipe.execute()
    finally:
        client.close()


async def load(company_id: Optional[str], emails: list[dict]) -> list[Optional[dict]]:
    """What is already known about each email, in order; None where nothing is."""
    if not company_id or not emails:
        return [None] * len(emails)
    try:
        return await asyncio.to_thread(_load, [_key(company_id, e) for e in emails])
    except Exception as exc:
        log.warning("Saved email analyses unavailable: %s", type(exc).__name__)
        return [None] * len(emails)


async def save(company_id: Optional[str], emails: list[dict], analyses: list[dict]) -> None:
    if not company_id or not emails:
        return
    try:
        await asyncio.to_thread(_save, {_key(company_id, e): a for e, a in zip(emails, analyses)})
    except Exception as exc:
        log.warning("Email analyses were not saved: %s", type(exc).__name__)
