"""Lola chat integration: propose "Ask Maria (logistics)?" when the user's own
role cannot see the data their question needs. Proposes only; nothing is
sent until the user taps Yes (POST /api/team-link/requests).
"""
from __future__ import annotations

import logging
from typing import Optional

log = logging.getLogger(__name__)


def team_link_chat_suggestion(db, user: dict, message: str) -> Optional[dict]:
    from app.team_link import service as svc

    try:
        actor = svc.verify_actor(db, user)
        out = svc.suggest(db, actor, message)
    except Exception as exc:  # never break the chat for a suggestion
        log.info("Team Link chat suggestion skipped: %s", type(exc).__name__)
        return None
    if out["topic"] == "general" or out["can_answer_yourself"] or out["blocked"] or not out["candidates"]:
        return None
    return {
        "topic": out["topic"],
        "topic_label": out["topic_label"],
        "question": message[:2000],
        "candidates": out["candidates"],
    }
