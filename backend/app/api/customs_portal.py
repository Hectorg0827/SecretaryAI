"""Connect a customs-broker portal and read the shipment table it shows.

The browser signs in and reads. It cannot send any other form: the submit
guard blocks every request that could change something on the portal.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.deps import get_db
from app.auth.rbac import get_current_user, require_permission
from app.config import get_settings
from app.connectors import customs_portal_login as portal
from app.playwright_runner.runner import PlaywrightRunner, forget_sign_in
from app.safety.kill_switch import AutomationPausedError
from app.utils.audit import write_audit_event
from app.utils.public_host import is_public_host
from app.utils.rate_limiter import RedisRateLimiter, require_rate_limit

log = logging.getLogger(__name__)
router = APIRouter()
_ROLES = {"owner", "manager", "back_office"}
_CHECK_SECONDS = 90
_check_limiter = RedisRateLimiter(max_calls=3, window_seconds=300, prefix="rl:customs-portal")
_save_limiter = RedisRateLimiter(max_calls=10, window_seconds=300, prefix="rl:customs-portal-save")


class PortalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    url: str = Field(min_length=8, max_length=1000)
    username: str = Field(min_length=1, max_length=300)
    password: str = Field(min_length=1, max_length=300)


def _member(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") not in _ROLES:
        raise HTTPException(403, "Your role cannot use the customs portal")
    return user


def _company(db, company_id: str) -> dict:
    try:
        rows = (db.table("companies").select("id, " + ", ".join(portal.COLUMNS))
                .eq("id", company_id).limit(1).execute().data)
    except Exception as exc:
        log.error("Customs portal read failed (%s)", type(exc).__name__)
        raise HTTPException(503, "The customs portal is unavailable right now") from exc
    if not rows:
        raise HTTPException(404, "Company not found")
    return dict(rows[0])


def _save(db, user: dict, values: dict, event: str) -> None:
    try:
        db.table("companies").update(values).eq("id", user["company_id"]).execute()
    except Exception as exc:
        log.error("Customs portal change failed (%s)", type(exc).__name__)
        raise HTTPException(503, "The change could not be saved. Try again.") from exc
    # A saved sign-in belongs to the previous login.
    forget_sign_in(user["company_id"])
    write_audit_event(db, company_id=user["company_id"], event_type=event,
                      actor_id=user["sub"], metadata={"provider": "customs_portal"})


@router.get("")
async def portal_status(user: dict = Depends(_member), db=Depends(get_db)):
    row = _company(db, user["company_id"])
    connected = bool(row.get("customs_portal_url") and row.get("customs_portal_password"))
    return {"connected": connected,
            "name": row.get("customs_portal_name") if connected else None,
            "host": urlsplit(row["customs_portal_url"]).hostname if connected else None}


@router.put("", dependencies=[Depends(require_rate_limit(_save_limiter))])
async def save_portal(body: PortalBody, user: dict = Depends(require_permission("manage_users")),
                      db=Depends(get_db)):
    try:
        url = portal.clean_portal_url(body.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if not await asyncio.to_thread(is_public_host, urlsplit(url).hostname or ""):
        raise HTTPException(422, "That website could not be found. Check the address.")
    _save(db, user, portal.sealed(url, body.name, body.username, body.password,
                                  get_settings().secret_key), "connection_added")
    return {"status": "saved"}


@router.delete("")
async def remove_portal(user: dict = Depends(require_permission("manage_users")), db=Depends(get_db)):
    _save(db, user, dict.fromkeys(portal.COLUMNS), "connection_removed")
    return {"status": "disconnected"}


async def _read_portal(company: dict, login: dict) -> dict:
    async with PlaywrightRunner({"id": company["id"]}) as runner:
        return await runner.run_workflow("customs_portal", login)


@router.post("/check", dependencies=[Depends(require_rate_limit(_check_limiter))])
async def check_portal(user: dict = Depends(_member), db=Depends(get_db)):
    """Sign in now and return the shipment table as the portal shows it."""
    company = _company(db, user["company_id"])
    try:
        login = portal.opened(company, get_settings().secret_key)
    except ValueError:
        raise HTTPException(409, "The customs portal is not connected. The owner can connect it.") from None
    try:
        result = await asyncio.wait_for(_read_portal(company, login), _CHECK_SECONDS)
    except AutomationPausedError:
        raise HTTPException(423, "Automation is paused for your company") from None
    except Exception as exc:
        # The browser's own message can contain addresses or page text.
        log.warning("Customs portal check failed (%s)", type(exc).__name__)
        raise HTTPException(502, "The portal could not be read. It may be down, slow, or built in a "
                                 "way the app cannot read.") from None
    # A page that tries to send something else is blocked; what it already showed is still readable.
    result = result.get("partial_result", result)
    return {"signed_in": bool(result.get("signed_in")), "rows": result.get("shipments") or []}
