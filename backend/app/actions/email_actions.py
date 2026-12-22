"""
Email action handlers — draft and send emails via Resend or SendGrid.
Direct sends require 'notify' level (pre-approved alert types).
Customer-facing emails always go through draft_and_wait.
"""
import logging
import re

import httpx
import sendgrid
from sendgrid.helpers.mail import Mail

from app.config import get_settings

settings = get_settings()
log = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _secret_str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _recipient_allowed(to_email: str) -> tuple[bool, str]:
    """Validate an auto-alert recipient: well-formed address + optional domain
    allow-list. Prevents an unvalidated payload from emailing arbitrary addresses."""
    if not _EMAIL_RE.match(to_email):
        return False, "Invalid recipient address"
    allow = [d.strip().lower() for d in (settings.alert_email_allowlist or "").split(",") if d.strip()]
    if allow:
        domain = to_email.rsplit("@", 1)[-1].lower()
        if domain not in allow:
            return False, "Recipient domain not permitted for alert emails"
    return True, ""


def _outbound_watchdog():
    """Factory so tests can substitute the watchdog; production uses the service client."""
    from app.api.deps import get_db
    from app.safety.outbound_watchdog import OutboundWatchdog

    return OutboundWatchdog(get_db())


async def send_alert_email(payload: dict, company_id: str) -> dict:
    """Send a pre-approved alert email (NOTIFY level)."""
    to_email = payload.get("to_email")
    subject = payload.get("subject", "SecretaryAI Alert")
    body = payload.get("body", "")

    if not to_email:
        return {"status": "error", "message": "No recipient specified"}

    from app.safety.kill_switch import automation_paused
    if automation_paused(company_id):
        return {"status": "blocked", "message": "Automation is paused"}

    ok, reason = _recipient_allowed(str(to_email))
    if not ok:
        return {"status": "error", "message": reason}

    resend_key = _secret_str(settings.resend_api_key) or _secret_str(settings.resed_api_key)
    sendgrid_key = _secret_str(settings.sendgrid_api_key)
    if not resend_key and not sendgrid_key:
        return {"status": "error", "message": "Email provider not configured"}

    # Independent outbound watchdog on the real delivery path: allowlist,
    # sensitive data, financial data to outsiders, rate limit, kill switch.
    # NOTIFY alerts are pre-approved by the autonomy rules, recorded as a
    # standing approval reference; recipients still have to be team members
    # or on the company allowlist.
    from app.safety.outbound_watchdog import OutboundMessage
    try:
        verdict = _outbound_watchdog().check(OutboundMessage(
            company_id=company_id, channel="email", recipients=(str(to_email),),
            subject=str(subject), body=str(body),
            approval_id="standing:notify_alert", action_ref=payload.get("alert_type"),
            actor="alert_email",
        ))
    except Exception:
        log.error("Outbound watchdog unavailable for company %s; alert not sent", company_id)
        return {"status": "blocked", "message": "Outbound safety check unavailable"}
    if not verdict.allowed:
        return {"status": "blocked", "message": "Blocked by outbound safety check",
                "rule": verdict.rule}

    try:
        if resend_key:
            async with httpx.AsyncClient(timeout=10.0) as http_client:
                response = await http_client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {resend_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "from": settings.from_email,
                        "to": [str(to_email)],
                        "subject": subject,
                        "text": body,
                    },
                )
            if response.status_code in (200, 201):
                return {"status": "sent", "status_code": response.status_code}
            return {"status": "error", "status_code": response.status_code, "message": "Email delivery rejected"}

        sg = sendgrid.SendGridAPIClient(api_key=sendgrid_key)
        message = Mail(
            from_email=settings.from_email,
            to_emails=to_email,
            subject=subject,
            plain_text_content=body,
        )
        response = sg.send(message)
        return {"status": "sent", "status_code": response.status_code}
    except Exception as exc:
        log.error("Alert email failed for company %s: %s", company_id, type(exc).__name__)
        return {"status": "error", "message": "Email delivery failed"}


async def create_draft_email(payload: dict) -> dict:
    """Create a draft email for user review (DRAFT_AND_WAIT level)."""
    return {
        "type": "email_draft",
        "to": payload.get("to", ""),
        "subject": payload.get("subject", ""),
        "body": payload.get("body", ""),
        "note": "Review and edit before sending. SecretaryAI will not send this automatically.",
    }
