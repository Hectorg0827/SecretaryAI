"""Google Meet call notes (mounted at /api/meet).

  GET    /status             is my Google Meet connected?
  GET    /connect-url        start connecting my own Google account
  DELETE /connection         forget my key
  GET    /calls              my recent finished calls
  POST   /calls/{id}/review  suggested summary, tasks and email (nothing is saved)
  POST   /tasks              save the tasks I approved as follow-ups

Google sends the person back to /auth/gmail/callback, the one address already
registered with Google; a "meet." state brings them here (finish_connection).

Each person sees only calls from the Google account they connected themselves.
Transcripts are read, sent to the AI once, and not stored. The thank-you email
goes through the normal approval queue (POST /api/communications/drafts).
"""
from __future__ import annotations

import json
import logging
import secrets
import uuid
from datetime import date, datetime, timezone
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.ai.usage import AISpendingLimitReached
from app.api.communications import get_ai_call
from app.api.deps import get_db
from app.auth.rbac import require_permission
from app.communications import call_review
from app.config import get_settings
from app.connectors import google_meet
from app.utils.encryption import decrypt, encrypt

log = logging.getLogger(__name__)
router = APIRouter(tags=["meet"])
STATE_PREFIX = "meet."
TABLE = "google_meet_connections"
_act = require_permission("trigger_actions")   # owners and managers, as in communications


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mine(query, user: dict):
    return query.eq("company_id", user["company_id"]).eq("user_id", user["sub"])


async def _stored_key(db, user: dict) -> Optional[str]:
    try:
        found = await run_in_threadpool(
            lambda: _mine(db.table(TABLE).select("refresh_token"), user).limit(1).execute())
        rows = found.data or []
        return decrypt(rows[0]["refresh_token"], get_settings().secret_key) if rows else None
    except Exception as exc:
        log.error("Google Meet connection could not be read: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Google Meet is not available right now") from None


async def _forget(db, user: dict) -> None:
    await run_in_threadpool(lambda: _mine(db.table(TABLE).delete(), user).execute())


async def _read(db, user: dict, work):
    """Run one read against Google with this person's own key."""
    key = await _stored_key(db, user)
    if key is None:
        raise HTTPException(status_code=409, detail="Connect Google Meet first")
    try:
        return await work(await google_meet.access_token(key))
    except google_meet.MeetNotConnected:
        await _forget(db, user)
        raise HTTPException(status_code=409, detail="Your Google Meet connection ended. Connect it again.") from None
    except google_meet.MeetNotEnabled:
        raise HTTPException(status_code=502, detail="Google did not allow access to Meet. Check that the Google Meet "
                            "API is turned on for Lion BI and allowed by your Google administrator.") from None
    except google_meet.MeetError as exc:
        log.warning("Google Meet read failed: %s", exc)
        raise HTTPException(status_code=502, detail="Google Meet did not answer. Try again in a minute.") from None


@router.get("/status")
async def status(user: dict = Depends(_act), db=Depends(get_db)):
    ready = google_meet.configured()
    return {"available": ready, "connected": ready and await _stored_key(db, user) is not None}


@router.get("/connect-url")
async def connect_url(user: dict = Depends(_act)):
    from app.api.auth import _state_set

    if not google_meet.configured():
        raise HTTPException(status_code=503, detail="Google Meet is not set up yet")
    state = STATE_PREFIX + secrets.token_urlsafe(32)
    await run_in_threadpool(_state_set, state, json.dumps({"company_id": user["company_id"], "sub": user["sub"]}))
    return {"url": f"{google_meet.AUTH_URL}?" + urlencode({
        "client_id": get_settings().google_client_id, "redirect_uri": get_settings().google_redirect_uri,
        "response_type": "code", "scope": google_meet.SCOPE, "access_type": "offline",
        "prompt": "consent select_account", "state": state})}


async def finish_connection(state: str, code: str, error: str) -> bool:
    """Google sent the person back. True when their key was saved."""
    from app.api.auth import _state_pop

    raw = await run_in_threadpool(_state_pop, state)   # used up even when the person said no
    try:
        user = json.loads(raw or "null")
    except ValueError:
        user = None
    if not isinstance(user, dict) or not user.get("company_id") or not user.get("sub"):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")
    if error or not code:
        return False
    try:
        key = await google_meet.finish_sign_in(code)
        row = {"company_id": user["company_id"], "user_id": user["sub"],
               "refresh_token": encrypt(key, get_settings().secret_key), "connected_at": _now()}
        await run_in_threadpool(
            lambda: get_db().table(TABLE).upsert(row, on_conflict="company_id,user_id").execute())
    except Exception as exc:
        log.warning("Google Meet connection failed: %s", type(exc).__name__)
        return False
    return True


@router.delete("/connection")
async def disconnect(user: dict = Depends(_act), db=Depends(get_db)):
    # Not revoked at Google: that would also cut off Gmail for the same account.
    await _forget(db, user)
    return {"connected": False}


@router.get("/calls")
async def calls(user: dict = Depends(_act), db=Depends(get_db)):
    return {"items": await _read(db, user, google_meet.recent_calls)}


async def _call_date(db, company_id: str, started_at: object) -> date:
    """The day of the call where the company is, so "by Friday" is the right Friday."""
    from app.scheduler.briefing_schedule import company_zone

    try:
        found = await run_in_threadpool(
            lambda: db.table("companies").select("id,timezone").eq("id", company_id).limit(1).execute())
        zone = company_zone((found.data or [{}])[0])
    except Exception:
        zone = company_zone({})
    try:
        return datetime.fromisoformat(str(started_at).replace("Z", "+00:00")).astimezone(zone).date()
    except ValueError:
        raise HTTPException(status_code=502, detail="Google did not say when this call was") from None


@router.post("/calls/{call_id}/review")
async def review_call(call_id: str, user: dict = Depends(_act), db=Depends(get_db)):
    if not google_meet.valid_call_id(call_id):
        raise HTTPException(status_code=404, detail="Not found")
    said = await _read(db, user, lambda token: google_meet.transcript(token, call_id))
    if not said["text"]:
        raise HTTPException(status_code=422, detail="This call has no transcript")
    ai_call = get_ai_call("call_review", user["company_id"], user["sub"], max_tokens=4000)
    if ai_call is None:
        raise HTTPException(status_code=503, detail="Lola's AI is not available")
    call_date = await _call_date(db, user["company_id"], said["started_at"])
    try:
        result = await call_review.review(said["text"], ai_call, call_date)
    except AISpendingLimitReached:
        raise HTTPException(status_code=429, detail="Your company used this month's AI allowance") from None
    except Exception as exc:
        log.warning("Call review failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Lola could not review this call. Try again.") from None
    return {**result, "complete": result["complete"] and said["complete"], "call_date": call_date.isoformat()}


class ApprovedTask(BaseModel):
    title: str = Field(..., min_length=1, max_length=500, pattern=r"\S")
    owner_name: Optional[str] = Field(None, max_length=120)
    due_date: Optional[date] = None
    quote: str = Field("", max_length=500)


class ApprovedTasks(BaseModel):
    call_title: str = Field("", max_length=200)
    tasks: list[ApprovedTask] = Field(..., min_length=1, max_length=50)


@router.post("/tasks", status_code=201)
async def save_tasks(body: ApprovedTasks, user: dict = Depends(_act), db=Depends(get_db)):
    now = _now()
    rows = [{
        "id": str(uuid.uuid4()), "company_id": user["company_id"], "source_kind": "meeting_notes",
        "source_title": body.call_title, "title": t.title.strip(), "owner_name": (t.owner_name or "").strip() or None,
        "due_date": t.due_date.isoformat() if t.due_date else None, "status": "open", "extraction_method": "ai",
        "provenance": {"text": t.quote, "source": "google_meet"},
        "created_by": user["sub"], "created_at": now, "updated_at": now,
    } for t in body.tasks]
    # One insert, so either every approved task is saved or none is.
    await run_in_threadpool(lambda: db.table("email_followups").insert(rows).execute())
    return {"created": len(rows)}
