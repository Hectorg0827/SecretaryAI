"""
Read one person's finished Google Meet calls and their transcripts.

Read-only, with a single permission (meetings.space.readonly). Google lists only
calls that person organized, and deletes the transcript text 30 days after a call.
Nothing here stores or logs what was said.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

import httpx

from app.config import get_settings

API = "https://meet.googleapis.com/v2"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/meetings.space.readonly"
TIMEOUT = 20
RECENT_CALLS = 10
MAX_PAGES = 100                # 10,000 spoken lines
READY = frozenset({"ENDED", "FILE_GENERATED"})
_CALL_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")


class MeetError(Exception):
    """Google could not answer."""


class MeetNotConnected(MeetError):
    """The person must connect again."""


class MeetNotEnabled(MeetError):
    """Google refused: the Meet API is off, or the account may not use it."""


def configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret and s.google_redirect_uri)


def valid_call_id(call_id: str) -> bool:
    return bool(_CALL_ID.fullmatch(call_id or ""))


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT)


async def _token(data: dict[str, str]) -> dict[str, Any]:
    s = get_settings()
    try:
        async with _client() as client:
            answer = await client.post(TOKEN_URL, data={
                **data, "client_id": s.google_client_id, "client_secret": s.google_client_secret})
        body = answer.json()
    except (httpx.HTTPError, ValueError):
        raise MeetError("Google sign-in did not answer") from None
    if not isinstance(body, dict):
        raise MeetError("Google sign-in gave an unusable answer")
    if answer.status_code == 400 and body.get("error") == "invalid_grant":
        raise MeetNotConnected("Google Meet must be connected again")
    if answer.status_code != 200 or not isinstance(body.get("access_token"), str):
        raise MeetError("Google sign-in failed")
    return body


async def finish_sign_in(code: str) -> str:
    """Exchange Google's one-time code for the long-lived key we keep."""
    body = await _token({"grant_type": "authorization_code", "code": code,
                         "redirect_uri": get_settings().google_redirect_uri})
    if SCOPE not in str(body.get("scope") or "").split():
        raise MeetNotConnected("The Google Meet permission was not given")
    refresh = body.get("refresh_token")
    if not isinstance(refresh, str) or not refresh:
        raise MeetError("Google did not return a lasting key")
    return refresh


async def access_token(refresh_token: str) -> str:
    return (await _token({"grant_type": "refresh_token", "refresh_token": refresh_token}))["access_token"]


async def _get(client: httpx.AsyncClient, token: str, path: str, **params: Any) -> dict[str, Any]:
    try:
        answer = await client.get(f"{API}/{path}", params=params, headers={"Authorization": f"Bearer {token}"})
        body = answer.json() if answer.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        raise MeetError("Google Meet did not answer") from None
    if answer.status_code == 401:
        raise MeetNotConnected("Google Meet must be connected again")
    if answer.status_code == 403:
        raise MeetNotEnabled("Google refused access to Meet")
    if answer.status_code != 200 or not isinstance(body, dict):
        raise MeetError("Google Meet could not be read")
    return body


async def _all(client: httpx.AsyncClient, token: str, path: str, field: str, size: int) -> tuple[list[dict], bool]:
    """Every item, and whether that is really all of them."""
    items: list[dict] = []
    page: Optional[str] = None
    for _ in range(MAX_PAGES):
        body = await _get(client, token, path, pageSize=size, **({"pageToken": page} if page else {}))
        items += [i for i in body.get(field) or [] if isinstance(i, dict)]
        page = body.get("nextPageToken")
        if not page:
            return items, True
    return items, False


def _names(participants: list[dict]) -> dict[str, str]:
    names = {}
    for p in participants:
        person = p.get("signedinUser") or p.get("anonymousUser") or p.get("phoneUser") or {}
        name = " ".join(str(person.get("displayName") or "").split())
        names[str(p.get("name"))] = name[:120] or "Unknown speaker"
    return names


async def recent_calls(token: str) -> list[dict]:
    """The newest finished calls, with who joined and whether there is a transcript."""
    async with _client() as client:
        found = (await _get(client, token, "conferenceRecords", pageSize=25)).get("conferenceRecords") or []
        calls = [c for c in found if isinstance(c, dict) and c.get("endTime")
                 and valid_call_id(str(c.get("name") or "").removeprefix("conferenceRecords/"))][:RECENT_CALLS]

        async def describe(call: dict) -> dict:
            (people, _), (transcripts, _) = await asyncio.gather(
                _all(client, token, f"{call['name']}/participants", "participants", 250),
                _all(client, token, f"{call['name']}/transcripts", "transcripts", 100))
            return {"id": call["name"].removeprefix("conferenceRecords/"),
                    "started_at": call.get("startTime"), "ended_at": call["endTime"],
                    "people": sorted(set(_names(people).values())),
                    "has_transcript": any(t.get("state") in READY for t in transcripts)}
        return list(await asyncio.gather(*(describe(c) for c in calls)))


async def transcript(token: str, call_id: str) -> dict:
    """What was said, one "Name: words" line per turn, in order."""
    if not valid_call_id(call_id):
        raise ValueError("Not a call id")
    call = f"conferenceRecords/{call_id}"
    async with _client() as client:
        record, (people, _), (transcripts, _) = await asyncio.gather(
            _get(client, token, call),
            _all(client, token, f"{call}/participants", "participants", 250),
            _all(client, token, f"{call}/transcripts", "transcripts", 100))
        names, lines, complete = _names(people), [], True
        for t in transcripts:
            if t.get("state") not in READY:
                continue
            entries, whole = await _all(client, token, f"{t['name']}/entries", "transcriptEntries", 100)
            complete = complete and whole
            for e in entries:
                words = " ".join(str(e.get("text") or "").split())
                if words:
                    lines.append(f"{names.get(str(e.get('participant')), 'Unknown speaker')}: {words}")
    return {"started_at": record.get("startTime"), "text": "\n".join(lines), "complete": complete}
