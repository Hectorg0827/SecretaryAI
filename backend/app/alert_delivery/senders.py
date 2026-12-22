"""One send function per channel, with a common signature.

    await send(settings, recipient, rendered, *, db, company_id, language, severity, title, body)

`recipient` is the user row (push / email) or the active contact point
(sms / whatsapp / telegram). Tests replace these with fakes via the
dispatcher's `senders` argument.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from app.alert_delivery.channels import (
    EMAIL, PUSH, SMS, TELEGRAM, WHATSAPP, clean_text, whatsapp_provider,
)
from app.alert_delivery.providers import SendResult
from app.alert_delivery.providers import meta_whatsapp, telegram, twilio

Sender = Callable[..., Awaitable[SendResult]]


async def send_push(settings, recipient, rendered, *, db, company_id, severity, **_):
    from app.api.notifications import send_push_notifications

    accepted = await send_push_notifications(
        db=db,
        company_id=company_id,
        title=rendered["subject"],
        body=rendered["text"],
        data={"kind": "alert", "severity": severity},
        user_ids=[recipient["id"]],
    )
    # send_push_notifications hides provider detail; treat refusal as final.
    return SendResult(ok=True) if accepted else SendResult(ok=False, error_code="push_not_accepted")


async def send_email(settings, recipient, rendered, *, company_id, **_):
    from app.actions.email_actions import send_alert_email

    email = (recipient.get("email") or "").strip()
    if not email:
        return SendResult(ok=False, error_code="no_email")
    result = await send_alert_email(
        {"to_email": email, "subject": rendered["subject"], "body": rendered["text"]},
        company_id,
    )
    if result.get("status") == "sent":
        return SendResult(ok=True)
    code = result.get("status_code")
    retryable = isinstance(code, int) and (code == 429 or code >= 500)
    return SendResult(ok=False, retryable=retryable, error_code=f"email_{code or 'error'}")


async def send_sms(settings, recipient, rendered, **_):
    return await twilio.send_message(settings, channel=SMS, to=recipient["address"], body=rendered["text"])


async def send_whatsapp(settings, recipient, rendered, *, language="en", title="", body="", **_):
    if whatsapp_provider(settings) == "meta":
        return await meta_whatsapp.send_template(
            settings,
            to=recipient["address"],
            template=settings.meta_whatsapp_alert_template or "",
            language=language,
            parameters=[clean_text(title, 160) or "-", clean_text(body, 900) or "-"],
        )
    return await twilio.send_message(
        settings, channel=WHATSAPP, to=recipient["address"],
        content_sid=settings.twilio_whatsapp_alert_content_sid or "",
        content_variables={"1": clean_text(title, 160) or "-", "2": clean_text(body, 900) or "-"},
    )


async def send_telegram(settings, recipient, rendered, **_):
    return await telegram.send_message(settings, chat_id=recipient["address"], text=rendered["text"])


DEFAULT_SENDERS: dict[str, Sender] = {
    PUSH: send_push,
    EMAIL: send_email,
    SMS: send_sms,
    WHATSAPP: send_whatsapp,
    TELEGRAM: send_telegram,
}


async def send_direct_text(settings: Any, channel: str, address: str, text: str, *, language: str = "en",
                           code: str | None = None) -> SendResult:
    """Send a service message (verification code, confirmation) to one address."""
    if channel == SMS:
        return await twilio.send_message(settings, channel=SMS, to=address, body=text)
    if channel == WHATSAPP:
        if code is None:
            # Free-form WhatsApp text is only allowed inside the 24-hour
            # session; service messages here are codes, so nothing else is sent.
            return SendResult(ok=False, error_code="whatsapp_freeform_not_used")
        if whatsapp_provider(settings) == "meta":
            return await meta_whatsapp.send_template(
                settings, to=address, template=settings.meta_whatsapp_code_template or "",
                language=language, parameters=[code],
            )
        return await twilio.send_message(
            settings, channel=WHATSAPP, to=address,
            content_sid=settings.twilio_whatsapp_code_content_sid or "", content_variables={"1": code},
        )
    if channel == TELEGRAM:
        return await telegram.send_message(settings, chat_id=address, text=text)
    return SendResult(ok=False, error_code="unsupported_channel")
