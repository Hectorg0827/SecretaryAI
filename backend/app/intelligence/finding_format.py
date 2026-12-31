"""Format every Lola finding as 2-3 short lines plus source links.

Line 1 - what happened.  Line 2 - why it matters.  Line 3 - one suggested step.

Sources point to the record or report the finding came from: an internal app
page for a business record, or an official URL that was stored with the
record. Lola never invents a legal fact or an official link: legal and
compliance findings are flagged "needs a person to confirm" and show the
official link only when one is on file (https only).
"""
from __future__ import annotations

from urllib.parse import quote, urlparse

_MAX = 240

# alert type -> (why it matters, default next step, internal page)
_TYPE_TEXT: dict[str, tuple[str, str, str]] = {
    "low_stock": ("Running out means lost orders and unhappy accounts.",
                  "Review the stock level and draft a purchase order if needed.", "/inventory"),
    "draft_purchase_order": ("Running out means lost orders and unhappy accounts.",
                             "Review the stock level and draft a purchase order if needed.", "/inventory"),
    "dormant_account": ("A customer who stops ordering is revenue at risk.",
                        "Reach out to the account to check in.", "/accounts"),
    "overdue_invoice": ("Unpaid invoices tie up cash the business needs.",
                        "Send a friendly payment reminder.", "/finance"),
    "anomaly": ("An unusual change can be an early sign of a problem.",
                "Look at the numbers behind it before acting.", "/insights"),
    "first_order": ("A first order is the best moment to build the relationship.",
                    "Send a thank-you and confirm delivery details.", "/accounts"),
    "inventory": ("Running out means lost orders and unhappy accounts.",
                  "Review the stock level and draft a purchase order if needed.", "/inventory"),
    "health_event": ("A customer who orders less is revenue at risk.",
                     "Reach out to the account to check in.", "/accounts"),
    "email": ("A customer or supplier is waiting on a reply.",
              "Read the email and reply or ask Lola for a draft.", "/inbox"),
    "approval": ("Nothing goes out until a person approves it.",
                 "Review the draft and approve, edit or reject it.", "/inbox"),
    "compliance": ("Missing a license or permit deadline can stop sales.",
                   "Have a person confirm the date with the regulator before acting.", "/compliance"),
    "logistics": ("A late shipment can cause a stockout.",
                  "Check the shipment status with the forwarder.", "/logistics"),
}

LEGAL_PREFIXES = ("compliance", "legal", "license", "permit", "cola", "price_posting", "regulatory")
NEEDS_CONFIRMATION_TEXT = "Needs a person to confirm"


def _clean(value, limit: int = _MAX) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    text = " ".join(text.split())
    return text[:limit]


def safe_official_url(url) -> str | None:
    """Return the URL only when it is a well-formed https link."""
    if not isinstance(url, str) or len(url) > 2000:
        return None
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.netloc or any(c.isspace() for c in url.strip()):
        return None
    return url.strip()


def is_legal_type(alert_type: str) -> bool:
    return str(alert_type or "").lower().startswith(LEGAL_PREFIXES)


def _type_family(alert_type: str) -> str:
    alert_type = str(alert_type or "").lower()
    if alert_type in _TYPE_TEXT:
        return alert_type
    if is_legal_type(alert_type):
        return "compliance"
    for family in ("inventory", "logistics", "health_event", "email", "approval"):
        if alert_type.startswith(family) or family in alert_type:
            return family
    if "stock" in alert_type:
        return "inventory"
    if "container" in alert_type or "shipment" in alert_type:
        return "logistics"
    return ""


def format_finding(
    *,
    alert_type: str,
    title: str,
    detail: str = "",
    action_label: str | None = None,
    record_path: str | None = None,
    record_label: str = "Open the record",
    official_url: str | None = None,
) -> dict:
    """Build the 3-line finding. ``record_path`` must be an internal app path."""
    family = _type_family(alert_type)
    why, step, page = _TYPE_TEXT.get(family, (
        "Lola flagged this from your business records.",
        "Open the record and decide whether it needs action.", "/",
    ))
    what = _clean(title)
    if detail:
        what = _clean(f"{what}: {_clean(detail)}") if what else _clean(detail)
    legal = is_legal_type(alert_type)
    if action_label and not legal:
        step = _clean(action_label, 120)
        if not step.endswith("."):
            step += "."

    sources = []
    path = record_path if isinstance(record_path, str) and record_path.startswith("/") \
        and not record_path.startswith("//") else page
    sources.append({"label": record_label, "url": path, "kind": "record"})
    official = safe_official_url(official_url)
    if official:
        sources.append({"label": "Official source", "url": official, "kind": "official"})

    finding = {
        "what_happened": what or "Lola found something to review.",
        "why_it_matters": why,
        "suggested_step": step,
        "sources": sources,
        "needs_human_confirmation": legal,
        "confirmation_note": None,
        "official_url": official,
    }
    if legal:
        finding["confirmation_note"] = (
            f"{NEEDS_CONFIRMATION_TEXT}: Lola does not give legal advice. "
            + ("Check the official source before acting." if official else
               "No official link is on file; confirm with the regulator before acting.")
        )
    return finding


def format_feed_event(event: dict) -> dict:
    data = event.get("action_data") if isinstance(event.get("action_data"), dict) else {}
    official = data.get("official_url") or data.get("renewal_url")
    entity = _clean(event.get("entity_id"), 120)
    family = _type_family(event.get("event_type", ""))
    page = _TYPE_TEXT.get(family, ("", "", "/"))[2]
    record_path = f"{page}?focus={quote(entity, safe='')}" if entity and page != "/" else page
    return format_finding(
        alert_type=str(event.get("event_type") or ""),
        title=event.get("title") or "",
        detail=event.get("body") or "",
        action_label=event.get("action_label"),
        record_path=record_path,
        official_url=official,
    )


def format_compliance_alert(alert: dict) -> dict:
    name = _clean(alert.get("item_name"), 120)
    days = alert.get("days_until")
    when = ""
    if isinstance(days, int):
        when = f" (expires in {days} day{'s' if days != 1 else ''})" if days >= 0 else \
            f" (expired {abs(days)} day{'s' if days != -1 else ''} ago)"
    return format_finding(
        alert_type=f"compliance_{_clean(alert.get('alert_type'), 40) or 'alert'}",
        title=f"{name or 'Compliance item'}{when}",
        detail=_clean(alert.get("message")),
        record_path="/compliance",
        record_label="Open Compliance",
        official_url=alert.get("renewal_url"),
    )
