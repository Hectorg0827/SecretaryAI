"""
QB Desktop onboarding — agentic setup flow.

Endpoints:
  POST /api/setup/qb-desktop/start    — create Conductor EndUser, return authFlowUrl
  GET  /api/setup/qb-desktop/status   — ask QuickBooks to answer; switch the company on when it does
  POST /api/setup/qb-desktop/guidance — screenshot → Claude vision → plain-English help text
"""
import base64
import logging
import uuid
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.ai.switchboard import Switchboard
from app.api.deps import get_db
from app.auth.rbac import require_permission
from app.config import get_settings

log = logging.getLogger(__name__)
router = APIRouter()
settings = get_settings()

# ── Conductor helpers ──────────────────────────────────────────────────────────

CONDUCTOR_BASE = "https://api.conductor.is/v1"


def _conductor_headers() -> dict:
    return {"Authorization": f"Bearer {settings.conductor_api_key}"}


async def _conductor_post(path: str, body: dict) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{CONDUCTOR_BASE}{path}", json=body, headers=_conductor_headers()
        )
        r.raise_for_status()
        return r.json()


async def _conductor_get(path: str, params: Optional[dict] = None, *, end_user_id: Optional[str] = None) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(
            f"{CONDUCTOR_BASE}{path}",
            params=params or {},
            headers={**_conductor_headers(), **({"Conductor-End-User-Id": end_user_id} if end_user_id else {})},
        )
        r.raise_for_status()
        return r.json()


async def conductor_end_user_belongs_to(end_user_id: str, company_id: str) -> bool:
    """
    Ownership check for a Conductor end-user ID.

    Every tenant's QuickBooks Desktop is reached with ONE operator-level
    Conductor API key plus that tenant's end-user ID, so the ID is effectively
    the key to a company's books. We create each end-user with
    `sourceId = <our company_id>` (see start_qb_desktop_setup), so an ID is only
    ever accepted for a company when Conductor confirms its sourceId is that
    company. Fails CLOSED: any error, missing key or mismatch returns False.
    """
    if not settings.conductor_api_key or not end_user_id or not company_id:
        return False
    # IDs are opaque tokens; refuse anything that could alter the request path.
    if not all(c.isalnum() or c in "_-" for c in end_user_id):
        return False
    try:
        data = await _conductor_get(f"/end-users/{end_user_id}")
    except Exception:
        log.warning("Conductor end-user ownership check failed; refusing the ID")
        return False
    return isinstance(data, dict) and str(data.get("sourceId") or "") == str(company_id)


async def quickbooks_desktop_answers(end_user_id: str) -> bool:
    """True only when the company's own QuickBooks answered just now."""
    try:
        data = await _conductor_get("/quickbooks-desktop/health-check", end_user_id=end_user_id)
    except httpx.HTTPError as exc:
        log.info("QuickBooks Desktop did not answer (%s)", type(exc).__name__)
        return False
    return isinstance(data, dict) and data.get("status") == "ok"


async def _find_end_user(company_id: str) -> Optional[str]:
    """The end-user Conductor already has for this company, if any."""
    data = await _conductor_get("/end-users")
    rows = data.get("data") if isinstance(data, dict) else None
    return next((str(row["id"]) for row in rows or [] if isinstance(row, dict)
                 and row.get("id") and str(row.get("sourceId") or "") == str(company_id)), None)


def desktop_connected(row: dict) -> bool:
    """The one rule for "QuickBooks Desktop is connected".

    A saved id only means that setup was started.
    """
    return (row.get("qb_type") == "desktop" and row.get("qb_connection_status") == "connected"
            and bool(row.get("conductor_end_user_id")))


def online_connected(row: dict) -> bool:
    return (row.get("qb_type") == "online" and row.get("qb_connection_status") == "connected"
            and bool(row.get("qbo_realm_id")))


# ── Request / response models ──────────────────────────────────────────────────

class StartSetupResponse(BaseModel):
    auth_flow_url: str
    end_user_id: str
    connection_id: str


class StatusResponse(BaseModel):
    connected: bool
    status: str  # "connected" | "pending" | "error"
    message: str
    # The company already has books to show: QuickBooks Online is connected, or
    # QuickBooks Desktop was connected before and is only closed right now.
    has_books: bool = False


class GuidanceRequest(BaseModel):
    screenshot_b64: str  # PNG encoded as base64
    step: str            # human-readable description of what we expect on screen


class GuidanceResponse(BaseModel):
    instruction: str     # plain-English next-step instruction for the user
    detected_state: str  # what Claude sees on screen
    needs_action: bool   # true if user still has something to click/do


# ── Endpoints ──────────────────────────────────────────────────────────────────

def _company_row(db, company_id: str) -> dict:
    try:
        found = (
            db.table("companies")
            .select("name,alert_email,qb_type,qb_connection_status,qbo_realm_id,conductor_end_user_id")
            .eq("id", company_id)
            .single()
            .execute()
        )
    except Exception as exc:
        log.error("QuickBooks setup could not read the company (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not read your company settings. Please try again.") from None
    return found.data if isinstance(found.data, dict) else {}


@router.post("/qb-desktop/start", response_model=StartSetupResponse)
async def start_qb_desktop_setup(
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    """
    Begin agentic QB Desktop onboarding.

    1. Creates (or reuses) a Conductor EndUser for this company.
    2. Creates an auth session which returns the authFlowUrl that the desktop
       app opens in a webview — Conductor's UI guides the user through the
       .QWC file download and Web Connector authorization.
    3. Persists the end_user_id on the companies row so future API calls can
       route requests to the right QuickBooks instance.
    """
    company_id = user["company_id"]

    if not settings.conductor_api_key:
        raise HTTPException(
            status_code=503,
            detail="Conductor API key not configured. Add CONDUCTOR_API_KEY to your environment.",
        )
    if not settings.conductor_publishable_key:
        raise HTTPException(
            status_code=503,
            detail="QuickBooks Desktop setup is not finished on this server. Add CONDUCTOR_PUBLISHABLE_KEY.",
        )

    # Check if we already have a Conductor end_user_id stored
    row = _company_row(db, company_id)
    if online_connected(row):
        raise HTTPException(
            status_code=409,
            detail="QuickBooks Online is connected. Disconnect it in Settings first, then connect QuickBooks Desktop.",
        )
    existing_end_user_id: Optional[str] = row.get("conductor_end_user_id")

    # A stored ID is only reused if Conductor confirms it is this company's.
    if existing_end_user_id and not await conductor_end_user_belongs_to(existing_end_user_id, company_id):
        log.warning("Stored Conductor end-user failed the ownership check; creating a new one")
        existing_end_user_id = None

    # Create EndUser if we don't have one
    if existing_end_user_id:
        end_user_id = existing_end_user_id
        log.info("Reusing existing Conductor EndUser %s for company %s", end_user_id, company_id)
    else:
        try:
            # Reconnecting after a disconnect: Conductor still knows the company.
            end_user_id = await _find_end_user(company_id)
            if not end_user_id:
                end_user_data = await _conductor_post(
                    "/end-users",
                    {
                        "sourceId": company_id,
                        "email": user.get("email") or row.get("alert_email") or f"company-{company_id}@lionbi.app",
                        "companyName": row.get("name") or "Lion BI customer",
                    },
                )
                end_user_id = end_user_data["id"]
            # Persist so we don't create duplicates on retry
            db.table("companies").update(
                {"conductor_end_user_id": end_user_id}
            ).eq("id", company_id).execute()
            log.info("Created Conductor EndUser %s for company %s", end_user_id, company_id)
        except httpx.HTTPError as exc:
            log.error("Conductor EndUser creation failed (%s)", type(exc).__name__)
            raise HTTPException(
                status_code=502, detail="Failed to create QuickBooks connection. Check Conductor API key."
            )

    # Create an auth session — this gives us the authFlowUrl
    try:
        session_data = await _conductor_post(
            "/auth-sessions",
            {"publishableKey": settings.conductor_publishable_key, "endUserId": end_user_id},
        )
        auth_flow_url = session_data["authFlowUrl"]
        connection_id = str(session_data.get("id") or "")
    except httpx.HTTPError as exc:
        log.error("Conductor auth session creation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Failed to start QuickBooks auth flow.")

    return StartSetupResponse(
        auth_flow_url=auth_flow_url,
        end_user_id=end_user_id,
        connection_id=connection_id,
    )


@router.get("/qb-desktop/status", response_model=StatusResponse)
async def get_qb_desktop_status(
    user: dict = Depends(require_permission("manage_users")),
    db=Depends(get_db),
):
    """
    Poll Conductor to check whether the Web Connector is active and syncing.
    The desktop wizard calls this every 5 s while waiting for the user to
    complete the authorization step in QuickBooks.
    """
    company_id = user["company_id"]
    row = _company_row(db, company_id)
    if online_connected(row):
        return StatusResponse(
            connected=False, status="pending", has_books=True,
            message="This company uses QuickBooks Online, so QuickBooks Desktop is not needed.",
        )
    if not settings.conductor_api_key:
        return StatusResponse(connected=False, status="error", message="Conductor not configured.")

    end_user_id: Optional[str] = row.get("conductor_end_user_id")
    if not end_user_id:
        return StatusResponse(
            connected=False,
            status="pending",
            message="Setup not started. Open the Lion BI desktop app to connect QuickBooks.",
        )

    was_desktop = row.get("qb_type") == "desktop"
    if await quickbooks_desktop_answers(end_user_id):
        if not desktop_connected(row):
            # The first real answer from QuickBooks is what switches the company on.
            try:
                saved = db.table("companies").update({
                    "qb_type": "desktop", "qb_connection_status": "connected",
                }).eq("id", company_id).eq("conductor_end_user_id", end_user_id).execute()
            except Exception as exc:
                log.error("QuickBooks Desktop could not be switched on (%s)", type(exc).__name__)
                raise HTTPException(status_code=503, detail="Could not save the connection. Please try again.") from None
            if not saved.data:
                raise HTTPException(status_code=409, detail="The connection changed. Please start setup again.")
        return StatusResponse(
            connected=True, status="connected", has_books=True,
            message="QuickBooks Desktop is connected.",
        )
    return StatusResponse(
        connected=False, status="pending", has_books=was_desktop,
        message=("QuickBooks is not answering. Check that QuickBooks and the Web Connector are open."
                 if was_desktop else "Waiting for QuickBooks authorization..."),
    )


@router.post("/qb-desktop/guidance", response_model=GuidanceResponse)
async def get_setup_guidance(
    body: GuidanceRequest,
    user: dict = Depends(require_permission("manage_users")),
):
    """
    Agentic visual guidance: the desktop app sends a screenshot and we use
    Claude vision to detect the current state and return a plain-English
    instruction for the (non-technical) user.

    This is the AI-assisted fallback when the user stalls during setup.
    We never click anything — we only look and explain.
    """
    try:
        # Validate it's valid base64
        image_bytes = base64.b64decode(body.screenshot_b64)
        if len(image_bytes) < 100:
            raise ValueError("Screenshot too small")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid screenshot data.")

    client = Switchboard(user["company_id"], user.get("sub"))

    prompt = f"""You are helping a small business owner connect QuickBooks Desktop to SecretaryAI.
They are non-technical. Look at their screen and give them one clear, friendly instruction.

Current setup step: {body.step}

Analyze the screenshot and respond with JSON:
{{
  "detected_state": "<one sentence describing exactly what you see on screen>",
  "instruction": "<one friendly sentence telling them exactly what to click or do next>",
  "needs_action": <true if they still need to do something, false if this step looks complete>
}}

Common states to recognize:
- QuickBooks authorization dialog: "Do you want to allow [app] to access QuickBooks?"
  → Tell them: "Click 'Yes, always; allow access even if QuickBooks is not running'"
- Web Connector password prompt
  → Tell them to enter the password shown in the setup window
- Web Connector checkbox list showing SecretaryAI
  → Tell them to check the box next to SecretaryAI and click 'Update Selected'
- Setup complete / connected indicator
  → Tell them they're all done

Respond ONLY with valid JSON, no markdown."""

    try:
        response = await client.messages.create(
            task="setup_guidance",
            model="claude-haiku-4-5-20251001",  # Fast + cheap for vision guidance
            max_tokens=300,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": body.screenshot_b64,
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        )

        import json as json_lib
        text = response.content[0].text.strip()
        parsed = json_lib.loads(text)
        return GuidanceResponse(
            instruction=parsed.get("instruction", "Please follow the instructions on screen."),
            detected_state=parsed.get("detected_state", ""),
            needs_action=bool(parsed.get("needs_action", True)),
        )

    except Exception as exc:
        log.error("Guidance vision call failed: %s", exc)
        # Graceful fallback — don't break the wizard
        return GuidanceResponse(
            instruction="Please follow the prompts shown in QuickBooks. "
                        "If you see a permission dialog, choose 'Yes, always allow access'.",
            detected_state="Unable to analyze screen.",
            needs_action=True,
        )
