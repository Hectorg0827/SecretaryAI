"""Team Link API — collaboration between each person's Lola.

Golden rule: a Lola never answers another Lola on her own. The data owner
sees the request and the exact prepared answer and taps Accept, Edit or
Decline; only then is it delivered. Opt-in auto-answer rules are the only
exception and are bounded by company limits.

Every route re-reads the caller from `users` (company-scoped, active) and
never trusts a client-supplied company_id or role. Responses from other
people's Lolas are data, never instructions.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.team_link import service as svc
from app.team_link.topics import TOPICS

log = logging.getLogger(__name__)
router = APIRouter()

TopicKey = Literal[tuple(TOPICS)]  # type: ignore[valid-type]


def _actor(user: dict, db) -> dict:
    try:
        return svc.verify_actor(db, user)
    except svc.TeamLinkError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except svc.TeamLinkError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None


async def _acall(coro):
    try:
        return await coro
    except svc.TeamLinkError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None


def _optional_adapter(user: dict, db) -> Any:
    """Company connectors for read-only preparation; None if not connected.

    The adapter only carries company-level connector access. What may be READ
    is decided by the responder's database role inside VeteranToolRuntime.
    """
    from app.api.deps import get_adapter
    try:
        return get_adapter(user=user, db=db)
    except Exception as exc:
        log.info("Team Link preparation without connectors: %s", type(exc).__name__)
        return None


class RecordRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["account"]
    id: str = Field(min_length=1, max_length=100)


class SuggestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    record_ref: Optional[RecordRef] = None


class CreateRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    responder_id: UUID
    question: str = Field(min_length=1, max_length=2000)
    topic: Optional[TopicKey] = None
    record_ref: Optional[RecordRef] = None
    urgency: Literal["normal", "urgent"] = "normal"


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["accept", "edit", "decline"]
    answer: Optional[str] = Field(default=None, max_length=8000)


class ShareBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_id: UUID
    topic: TopicKey
    answer: str = Field(min_length=1, max_length=8000)
    suggestion_id: Optional[UUID] = None


class PreferencesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    busy_mode: Optional[bool] = None
    busy_until: Optional[datetime] = None
    private_topics: Optional[list[TopicKey]] = Field(default=None, max_length=20)
    always_ask_topics: Optional[list[TopicKey]] = Field(default=None, max_length=20)
    auto_answer_enabled: Optional[bool] = None


class RuleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requester_id: Optional[UUID] = None
    topic: Optional[TopicKey] = None


class AutoOffBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["all", "person", "topic", "rule"]
    value: Optional[str] = Field(default=None, max_length=100)


class CompanyPolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    never_auto_topics: Optional[list[TopicKey]] = Field(default=None, max_length=20)
    blocked_topics: Optional[list[TopicKey]] = Field(default=None, max_length=20)
    expiry_hours: Optional[int] = Field(default=None, ge=1, le=720)
    escalation_enabled: Optional[bool] = None
    escalation_after_hours: Optional[int] = Field(default=None, ge=1, le=168)
    escalation_user_id: Optional[UUID] = None


# ─── Ask flow ────────────────────────────────────────────────────────────────

@router.post("/suggest")
async def suggest(body: SuggestBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Who could answer this? ("Ask Maria (logistics)?") — proposes, never sends."""
    actor = _actor(user, db)
    ref = body.record_ref.model_dump() if body.record_ref else None
    return _call(svc.suggest, db, actor, body.question, ref)


@router.post("/requests", status_code=201)
async def create_request(body: CreateRequestBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    actor = _actor(user, db)
    adapter = _optional_adapter(user, db)
    req = await _acall(svc.create_request(
        db, actor, responder_id=str(body.responder_id), question=body.question, topic=body.topic,
        record_ref=body.record_ref.model_dump() if body.record_ref else None,
        urgency=body.urgency, adapter=adapter,
    ))
    names = svc._names(db, actor["company_id"])
    return svc._requester_view(req, names)


@router.get("/requests/incoming")
async def incoming(user: dict = Depends(get_current_user), db=Depends(get_db)):
    return _call(svc.list_incoming, db, _actor(user, db))


@router.get("/requests/outgoing")
async def outgoing(user: dict = Depends(get_current_user), db=Depends(get_db)):
    return {"requests": _call(svc.list_outgoing, db, _actor(user, db))}


@router.post("/requests/{request_id}/prepare")
async def prepare(request_id: UUID, user: dict = Depends(get_current_user), db=Depends(get_db)):
    """The responder's Lola prepares the answer from the responder's own permitted data."""
    actor = _actor(user, db)
    adapter = _optional_adapter(user, db)
    row = await _acall(svc.prepare(db, actor, str(request_id), adapter=adapter))
    return svc._responder_view(row, svc._names(db, actor["company_id"]))


@router.post("/requests/{request_id}/decision")
async def decision(request_id: UUID, body: DecisionBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    actor = _actor(user, db)
    row = _call(svc.decide, db, actor, str(request_id), action=body.action, answer=body.answer)
    return svc._responder_view(row, svc._names(db, actor["company_id"]))


@router.post("/requests/{request_id}/cancel")
async def cancel(request_id: UUID, user: dict = Depends(get_current_user), db=Depends(get_db)):
    actor = _actor(user, db)
    row = _call(svc.cancel, db, actor, str(request_id))
    return svc._requester_view(row, svc._names(db, actor["company_id"]))


@router.get("/feed")
async def feed(user: dict = Depends(get_current_user), db=Depends(get_db)):
    """New answers and polite refusals for the Lola chat and feed."""
    return {"items": _call(svc.unseen_feed, db, _actor(user, db))}


@router.post("/requests/{request_id}/seen")
async def seen(request_id: UUID, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _call(svc.mark_seen, db, _actor(user, db), str(request_id))
    return {"status": "ok"}


# ─── Share flow ──────────────────────────────────────────────────────────────

@router.post("/shares", status_code=201)
async def share(body: ShareBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    actor = _actor(user, db)
    row = _call(svc.create_share, db, actor, recipient_id=str(body.recipient_id), topic=body.topic,
                answer=body.answer, suggestion_id=str(body.suggestion_id) if body.suggestion_id else None)
    return svc._responder_view(row, svc._names(db, actor["company_id"]))


@router.get("/suggestions")
async def suggestions(user: dict = Depends(get_current_user), db=Depends(get_db)):
    return {"suggestions": _call(svc.list_suggestions, db, _actor(user, db))}


@router.post("/suggestions/{suggestion_id}/dismiss")
async def dismiss(suggestion_id: UUID, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _call(svc.dismiss_suggestion, db, _actor(user, db), str(suggestion_id))
    return {"status": "dismissed"}


# ─── Settings ────────────────────────────────────────────────────────────────

@router.get("/settings")
async def get_settings(user: dict = Depends(get_current_user), db=Depends(get_db)):
    return _call(svc.get_settings_view, db, _actor(user, db))


@router.patch("/settings")
async def patch_settings(body: PreferencesBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    changes = body.model_dump(exclude_unset=True)
    return _call(svc.update_preferences, db, _actor(user, db), changes)


@router.post("/settings/rules", status_code=201)
async def add_rule(body: RuleBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    _call(svc.add_rule, db, _actor(user, db),
          requester_id=str(body.requester_id) if body.requester_id else None, topic=body.topic)
    return _call(svc.get_settings_view, db, _actor(user, db))


@router.post("/settings/auto-off")
async def auto_off(body: AutoOffBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    return _call(svc.turn_off_auto, db, _actor(user, db), scope=body.scope, value=body.value)


@router.patch("/company-policy")
async def company_policy(body: CompanyPolicyBody, user: dict = Depends(get_current_user), db=Depends(get_db)):
    changes = body.model_dump(exclude_unset=True)
    if changes.get("escalation_user_id") is not None:
        changes["escalation_user_id"] = str(changes["escalation_user_id"])
    return _call(svc.update_company_policy, db, _actor(user, db), changes)


@router.get("/auto-recap")
async def auto_recap(user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Daily recap of what Lola answered automatically on your behalf (last 24 h)."""
    return {"auto_answers": _call(svc.auto_recap, db, _actor(user, db))}


@router.get("/owner/shared")
async def owner_shared(limit: int = Query(100, ge=1, le=200),
                       user: dict = Depends(get_current_user), db=Depends(get_db)):
    """Owner view: what was shared, by whom and when — no private details."""
    return {"events": _call(svc.owner_shared_view, db, _actor(user, db), limit)}
