"""Reply and new-email drafts in English or Spanish.

A draft is only text for review. It is placed in the existing ``drafts``
approval queue as ``action_type='email_reply'`` with ``{to, subject, body}``,
so it can only leave through ``POST /api/actions/approve/{id}`` — which needs
the ``approve_actions`` permission, passes the tenant PolicyEngine, and queues
an immutable payload through the durable execution gateway. Nothing here talks
to Gmail, Outlook or any mail provider.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from app.communications.untrusted import DATA_ONLY_PREAMBLE, fence

LANGUAGES = ("en", "es")
_EMAIL_FORBIDDEN = frozenset(" \t\r\n\f\v<>,;@")

AICall = Callable[[str], Awaitable[str]]


class DraftValidationError(ValueError):
    pass


def valid_recipient(address: str) -> bool:
    """Linear-time check (no regex) so hostile input cannot cause slow matching."""
    if not isinstance(address, str) or not 3 <= len(address) <= 320:
        return False
    local, sep, domain = address.strip().partition("@")
    if not sep or not local or not domain:
        return False
    if any(ch in _EMAIL_FORBIDDEN for ch in local) or any(ch in _EMAIL_FORBIDDEN for ch in domain):
        return False
    head, dot, tail = domain.rpartition(".")
    return bool(dot and head and tail)


def reply_subject(subject: str, language: str) -> str:
    subject = (subject or "").strip()
    if re.match(r"^(re|rv|fw|fwd)\s*:", subject, re.I):
        return subject[:998]
    prefix = "RE: " if language == "es" else "Re: "
    return (prefix + subject)[:998] if subject else ("RE:" if language == "es" else "Re:")


# Templates acknowledge and promise a follow-up; they never state a fact,
# price, date or amount that the user has not supplied.
_TEMPLATES = {
    "en": {
        "greeting": "Hello {name},",
        "customer_problem": "Thank you for letting us know, and I'm sorry for the trouble. "
                            "We are looking into it now and will get back to you with next steps.",
        "order": "Thank you for your order request. We are reviewing it and will confirm "
                 "availability and delivery details shortly.",
        "supplier_update": "Thank you for the update. We are reviewing it on our side and will "
                           "reply if we have any questions.",
        "shipping_broker": "Thank you for the notice. We have received it and will follow up "
                           "on any action needed on our side.",
        "compliance": "Thank you for the notice. We have received it and are reviewing the "
                      "requirements.",
        "other": "Thank you for your email. We will get back to you shortly.",
        "signoff": "Best regards,",
    },
    "es": {
        "greeting": "Hola {name}:",
        "customer_problem": "Gracias por avisarnos y lamentamos el inconveniente. Ya lo estamos "
                            "revisando y le enviaremos los próximos pasos.",
        "order": "Gracias por su pedido. Lo estamos revisando y en breve le confirmaremos "
                 "disponibilidad y detalles de entrega.",
        "supplier_update": "Gracias por la actualización. La estamos revisando y le escribiremos "
                           "si tenemos alguna pregunta.",
        "shipping_broker": "Gracias por el aviso. Lo hemos recibido y daremos seguimiento a "
                           "cualquier acción necesaria de nuestra parte.",
        "compliance": "Gracias por el aviso. Lo hemos recibido y estamos revisando los requisitos.",
        "other": "Gracias por su correo. Le responderemos en breve.",
        "signoff": "Saludos cordiales,",
    },
}


def template_body(language: str, category: str, recipient_name: str = "", sender_name: str = "") -> str:
    t = _TEMPLATES["es" if language == "es" else "en"]
    name = (recipient_name or "").strip() or ("estimado cliente" if language == "es" else "there")
    body = [t["greeting"].format(name=name), "", t.get(category, t["other"]), "", t["signoff"]]
    if sender_name:
        body.append(sender_name.strip())
    return "\n".join(body)


def build_reply_prompt(*, language: str, original_from: str, original_subject: str,
                       original_body: str, instructions: str = "") -> str:
    lang = "Spanish" if language == "es" else "English"
    email_data = f"From: {original_from}\nSubject: {original_subject}\nBody:\n{original_body[:6000]}"
    return (
        "You draft email replies for a small beverage importer/distributor. "
        f"Write the reply in {lang}, professional and short (3-6 sentences).\n"
        f"{DATA_ONLY_PREAMBLE}\n"
        "Do not invent prices, quantities, dates, amounts, tracking numbers, bank or "
        "payment details. If a fact is needed and not given by the user's note, say "
        "the team will confirm it.\n\n"
        "The user's own note for this reply (trusted, from the signed-in user):\n"
        f"{(instructions or 'none')[:2000]}\n\n"
        f"{fence('EMAIL', email_data)}\n\n"
        "Write ONLY the reply body: greeting, message, sign-off. No subject line."
    )


def build_new_email_prompt(*, language: str, purpose: str, recipient_name: str = "") -> str:
    lang = "Spanish" if language == "es" else "English"
    return (
        "You draft business emails for a small beverage importer/distributor. "
        f"Write in {lang}, professional and short.\n"
        "Do not invent prices, quantities, dates, amounts, tracking numbers, bank or "
        "payment details that the user did not give.\n\n"
        f"Recipient name: {(recipient_name or 'unknown')[:200]}\n"
        f"What the user wants to say (trusted note from the signed-in user):\n{purpose[:4000]}\n\n"
        "Write ONLY the body: greeting, message, sign-off. No subject line."
    )


@dataclass
class ComposedDraft:
    to: str
    subject: str
    body: str
    language: str
    generated_by: str     # ai | template | user

    def content(self, **extra) -> dict:
        data = {"to": self.to, "subject": self.subject, "body": self.body,
                "language": self.language, "generated_by": self.generated_by}
        data.update({k: v for k, v in extra.items() if v is not None})
        return data


def _clean_ai_body(text: str) -> Optional[str]:
    if not isinstance(text, str):
        return None
    body = re.sub(r"^\s*(subject|asunto)\s*:.*\n", "", text.strip(), flags=re.I).strip()
    if not body or len(body) > 20_000:
        return None
    return body


async def compose(*, to: str, subject: str, language: str, prompt: Optional[str],
                  fallback_category: str = "other", recipient_name: str = "",
                  body: Optional[str] = None, ai_call: Optional[AICall] = None) -> ComposedDraft:
    if not valid_recipient(to):
        raise DraftValidationError("Recipient email address is not valid")
    if language not in LANGUAGES:
        raise DraftValidationError("Language must be 'en' or 'es'")
    if len(subject or "") > 998:
        raise DraftValidationError("Subject is too long")
    if body is not None:
        if not body.strip() or len(body) > 200_000:
            raise DraftValidationError("Body must not be empty")
        return ComposedDraft(to.strip(), subject or "", body, language, "user")
    if ai_call is not None and prompt:
        try:
            ai_body = _clean_ai_body(await ai_call(prompt))
        except Exception:
            ai_body = None
        if ai_body:
            return ComposedDraft(to.strip(), subject or "", ai_body, language, "ai")
    return ComposedDraft(to.strip(), subject or "", template_body(language, fallback_category, recipient_name),
                         language, "template")
