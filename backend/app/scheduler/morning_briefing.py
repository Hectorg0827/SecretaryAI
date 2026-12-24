"""
Morning briefing generator — runs daily for each active company.
Scheduled via Celery beat.
"""
import logging
import os
from datetime import datetime, timezone

import httpx
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail

from app.config import get_settings
from app.ai.model_router import model_for
from app.ai.switchboard import Switchboard
from app.ai.system_prompts import MORNING_BRIEFING_PROMPT
from app.i18n import ENGLISH, SPANISH, normalize_language, t

settings = get_settings()
log = logging.getLogger(__name__)


def _secret_str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _direct_briefing_send_enabled() -> bool:
    """Fail closed. Staging email must use the allowlisted pilot, not Celery."""
    return (
        os.getenv("SECRETARYAI_DEPLOYMENT_ENV", "").lower() == "production"
        and os.getenv("SECRETARYAI_EMAIL_DELIVERY_MODE", "").lower() == "live"
        and os.getenv("SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED", "") == "1"
    )


async def generate_morning_briefing(
    company_id: str,
    company_name: str,
    preferred_language: str,
    data_summary: str,
    recipient_email: str,
) -> str:
    """Generate and deliver the daily morning briefing."""
    client = Switchboard(company_id)
    language = normalize_language(preferred_language) or ENGLISH

    prompt = MORNING_BRIEFING_PROMPT.format(
        company_name=company_name,
        preferred_language=_prompt_language(language),
        data_summary=data_summary,
    )

    response = await client.messages.create(
        task="morning_briefing",
        model=model_for("morning_briefing"),
        max_tokens=512,
        messages=[{"role": "user", "content": prompt}],
    )

    briefing_text = response.content[0].text

    # Only authorized production send attempts can reach the mail provider.
    # A staging worker cannot bypass the dedicated allowlisted staging pilot.
    provider_accepted = False
    resend_key = _secret_str(settings.resend_api_key) or _secret_str(settings.resed_api_key)
    sendgrid_key = _secret_str(settings.sendgrid_api_key)
    if _direct_briefing_send_enabled() and recipient_email and (resend_key or sendgrid_key):
        subject = t("briefing.subject", language, company_name=company_name)
        html_body = _to_html(briefing_text, language)
        try:
            if resend_key:
                async with httpx.AsyncClient(timeout=10.0) as http_client:
                    res = await http_client.post(
                        "https://api.resend.com/emails",
                        headers={
                            "Authorization": f"Bearer {resend_key}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "from": settings.from_email,
                            "to": [recipient_email],
                            "subject": subject,
                            "html": html_body,
                            "text": briefing_text,
                        },
                    )
                if res.status_code in (200, 201):
                    try:
                        res_body = res.json()
                    except ValueError:
                        res_body = None
                    if isinstance(res_body, dict) and res_body.get("id"):
                        provider_accepted = True
                        log.info("Morning briefing accepted by Resend for company %s", company_id)
                    else:
                        log.warning("Morning briefing Resend acceptance unconfirmed for %s", company_id)
                else:
                    log.warning("Morning briefing Resend status=%s for %s", res.status_code, company_id)
            else:
                message = Mail(
                    from_email=settings.from_email,
                    to_emails=recipient_email,
                    subject=subject,
                    html_content=html_body,
                )
                sg = SendGridAPIClient(sendgrid_key)
                sg_response = sg.send(message)
                if getattr(sg_response, "status_code", None) == 202:
                    provider_accepted = True
                    log.info("Morning briefing accepted by provider for company %s", company_id)
                else:
                    log.warning("Morning briefing provider acceptance unconfirmed for %s", company_id)
        except Exception as exc:
            # Treat exceptions as ambiguous. Never assert a successful send.
            # Class name only: a traceback would repeat the provider's error text.
            log.error("Morning briefing provider call failed for company %s: %s",
                      company_id, type(exc).__name__)
    else:
        log.info("Morning briefing email not authorized or not configured for %s", company_id)

    # ── Persist to DB ──────────────────────────────────────────────────────────
    try:
        from app.api.deps import get_db
        db = get_db()
        db.table("morning_briefings").insert({
            "company_id": company_id,
            "briefing_text": briefing_text,
            "recipient_email": recipient_email,
            "sent_at": datetime.now(timezone.utc).isoformat() if provider_accepted else None,
            "language": preferred_language,
        }).execute()
    except Exception as exc:
        log.error("Could not store morning briefing for %s: %s", company_id, type(exc).__name__)

    return briefing_text


def _prompt_language(language: str) -> str:
    """Language instruction for the model. Spanish means Latin-American
    business Spanish, the register our importer/distributor customers use."""
    if language == SPANISH:
        return (
            "Spanish (Latin-American business Spanish; write the whole briefing in "
            "Spanish, using terms such as existencias, cuentas por cobrar, "
            "contenedor, distribuidor)"
        )
    return ENGLISH


def _to_html(text: str, language: str = ENGLISH) -> str:
    """Convert plain-text briefing to simple HTML for email delivery."""
    lines = text.split("\n")
    html_lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            html_lines.append("<br>")
        elif stripped.startswith("# "):
            html_lines.append(f"<h2 style='color:#1e293b'>{stripped[2:]}</h2>")
        elif stripped.startswith("## "):
            html_lines.append(f"<h3 style='color:#334155'>{stripped[3:]}</h3>")
        elif stripped.startswith("- ") or stripped.startswith("* "):
            html_lines.append(f"<li>{stripped[2:]}</li>")
        else:
            html_lines.append(f"<p style='margin:4px 0'>{stripped}</p>")
    body = "\n".join(html_lines)
    return (
        f"<div lang='{'es' if language == SPANISH else 'en'}' "
        "style='font-family:sans-serif;max-width:600px;color:#1e293b'>"
        f"{body}"
        "</div>"
    )
