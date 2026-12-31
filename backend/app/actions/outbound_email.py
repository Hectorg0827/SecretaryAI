"""Which approved drafts go out by email, and what exactly is sent.

Three draft types become an email after a person approves them:

* ``email_reply``               — a reply to a customer: ``{to, subject, body}``
* ``purchase_order``            — an order to a supplier: structured fields plus
                                  a rendered ``{to, subject, body}``
* ``draft_collection_reminder`` — a payment reminder: ``{to_email, subject, body}``

The approval route freezes ``to/subject/body`` into the immutable execution
snapshot, and the worker sends exactly that snapshot. Nothing here sends.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Optional

SENDABLE_ACTION_TYPES = frozenset({"email_reply", "purchase_order", "draft_collection_reminder"})

# One plain address: no lists, display names or header characters. Mirrors
# the check in secretary_internal.approve_and_queue_outbound_email.
_ADDRESS = re.compile(r"^[^@,;<>\s]{1,64}@[^@,;<>\s]+\.[^@,;<>\s]+$")

_PO_TEMPLATES = {
    "en": {
        "subject": "Purchase order: {qty} x {product}",
        "body": (
            "Hello,\n\n"
            "Please accept this purchase order:\n\n"
            "Product: {product}\n"
            "Quantity: {qty}\n"
            "{notes_line}"
            "\nPlease reply to confirm the order and the expected delivery date.\n\n"
            "Thank you,\n{company}"
        ),
    },
    "es": {
        "subject": "Orden de compra: {qty} x {product}",
        "body": (
            "Hola:\n\n"
            "Por favor acepte esta orden de compra:\n\n"
            "Producto: {product}\n"
            "Cantidad: {qty}\n"
            "{notes_line}"
            "\nPor favor responda para confirmar el pedido y la fecha de entrega.\n\n"
            "Gracias,\n{company}"
        ),
    },
}


def valid_address(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= 320 and bool(_ADDRESS.fullmatch(value.strip()))


def recipient_of(content: Mapping[str, Any]) -> str:
    """The single recipient a draft is addressed to ('' when missing)."""
    for key in ("to", "to_email"):
        value = content.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _one_line(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def compose_purchase_order_email(
    *, product_name: Any, qty: Any, notes: Any = None,
    supplier_email: Optional[str] = None, company_name: Optional[str] = None,
    language: str = "en",
) -> dict:
    """Render the supplier email for a purchase order (the approver sees it)."""
    template = _PO_TEMPLATES.get(language, _PO_TEMPLATES["en"])
    product = _one_line(product_name, 200) or "item"
    quantity = str(qty) if isinstance(qty, int) and not isinstance(qty, bool) and qty > 0 else "?"
    note = _one_line(notes, 500)
    label = "Notes" if language != "es" else "Notas"
    values = {
        "product": product,
        "qty": quantity,
        "notes_line": f"{label}: {note}\n" if note else "",
        "company": _one_line(company_name, 120) or ("Purchasing" if language != "es" else "Compras"),
    }
    return {
        "to": (supplier_email or "").strip(),
        "subject": template["subject"].format(**values)[:300],
        "body": template["body"].format(**values),
    }


def missing_send_fields(action_type: str, content: Mapping[str, Any]) -> list[str]:
    """Fields a person must fill in before this draft can be approved and sent."""
    missing: list[str] = []
    if not valid_address(recipient_of(content)):
        missing.append("to")
    body = content.get("body")
    if not isinstance(body, str) or not body.strip():
        missing.append("body")
    subject = content.get("subject", "")
    if not isinstance(subject, str) or "\n" in subject or "\r" in subject or len(subject) > 998:
        missing.append("subject")
    if action_type == "purchase_order":
        qty = content.get("qty")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
            missing.append("qty")
    return missing


def refresh_purchase_order_email(content: Mapping[str, Any]) -> dict:
    """Re-render a PO's subject/body from its fields (after an edit), keeping ``to``."""
    rendered = compose_purchase_order_email(
        product_name=content.get("product_name"), qty=content.get("qty"),
        notes=content.get("notes"), supplier_email=recipient_of(content),
        company_name=content.get("company_name"),
        language=str(content.get("language") or "en"),
    )
    return {**dict(content), **rendered}
