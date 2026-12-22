"""Draft (never send) friendly payment reminders in English or Spanish.

Built on ``app.intelligence.collections.prioritize_ar_collections``. A draft is
only produced for customers with collectible overdue money, no billing dispute
and no active promise to pay. The text states only amounts and invoice counts
from QuickBooks; it makes no legal claims, threatens nothing and mentions no
fees. Drafts go to the approval queue (draft_and_wait); a person reviews them.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping

from app.intelligence.finance._money import clean_text, money

LANGUAGES = ("en", "es")
_ELIGIBLE = frozenset({"critical", "high", "medium"})

_TEMPLATES = {
    "en": {
        "subject": "Friendly reminder: open balance with {company}",
        "body": (
            "Hello {customer},\n\n"
            "Our records show {count} invoice(s) past due, totaling {currency} {amount}.\n"
            "If you have already sent payment, thank you, and please disregard this note. "
            "If anything looks wrong, just reply and we will review it together.\n\n"
            "Thank you for your business,\n{company}"
        ),
    },
    "es": {
        "subject": "Recordatorio amable: saldo pendiente con {company}",
        "body": (
            "Hola {customer}:\n\n"
            "Nuestros registros muestran {count} factura(s) vencida(s), por un total de {currency} {amount}.\n"
            "Si ya realizó el pago, muchas gracias y por favor ignore este mensaje. "
            "Si algo no parece correcto, responda a este correo y lo revisaremos juntos.\n\n"
            "Gracias por su preferencia,\n{company}"
        ),
    },
}


def eligible_for_reminder(priority_row: Mapping[str, Any]) -> tuple[bool, str]:
    if priority_row.get("priority") not in _ELIGIBLE:
        return False, "not_overdue_enough"
    if not isinstance(priority_row.get("collectible_overdue_amount"), Decimal) or \
            priority_row["collectible_overdue_amount"] <= 0:
        return False, "nothing_collectible"
    if priority_row.get("promise_status") == "active":
        return False, "active_promise_to_pay"
    return True, "eligible"


def draft_reminder(
    priority_row: Mapping[str, Any],
    *,
    language: str,
    currency: str,
    company_name: str,
    customer_email: str | None,
    overdue_invoice_count: int,
    source_system: str,
    as_of: str,
) -> dict:
    if language not in LANGUAGES:
        raise ValueError("Unsupported reminder language")
    template = _TEMPLATES[language]
    customer = clean_text(priority_row.get("customer_name"), 80) or "Customer"
    company = clean_text(company_name, 80) or "our team"
    amount = money(priority_row["collectible_overdue_amount"])
    values = {"customer": customer, "company": company, "currency": currency,
              "amount": amount, "count": overdue_invoice_count}
    return {
        "kind": "collection_reminder",
        "channel": "email",
        "language": language,
        "customer_id": str(priority_row["customer_id"]),
        "customer_name": customer,
        "to_email": customer_email,
        "recipient_missing": not customer_email,
        "subject": template["subject"].format(**values),
        "body": template["body"].format(**values),
        "amount_overdue": amount,
        "currency": currency,
        "overdue_invoice_count": overdue_invoice_count,
        "priority": priority_row.get("priority"),
        "reasons": list(priority_row.get("reasons") or []),
        "source_system": source_system,
        "as_of": as_of,
        "accounting_reconciled": False,
        "external_send_authorized": False,
    }
