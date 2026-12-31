"""Tell the right departments, in the app and on their chosen channels.

Every message is also written to the in-app feed. Outside channels (phone,
email, text) follow each person's settings, quiet hours, the server switches
and the automation pause, all enforced by ``dispatch_alert``. Amounts and
costs stay in the app; messages say what to open.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Iterable

from app.pricing_desk.store import people

log = logging.getLogger(__name__)

DEPARTMENT_ROLES = {
    "compliance": ("compliance",),
    "pricing": ("pricing_billbacks",),
    "finance": ("finance_controller",),
    "leadership": ("owner", "manager"),
}
LABELS = {"compliance": "Compliance", "pricing": "Pricing", "finance": "Finance", "leadership": "Leadership"}


def recipients(db, company_id: str, departments: Iterable[str]) -> list[str]:
    """People in those departments. A department nobody holds goes to leadership."""
    ids: list[str] = []
    for department in departments:
        found = people(db, company_id, DEPARTMENT_ROLES[department])
        ids += found or people(db, company_id, DEPARTMENT_ROLES["leadership"])
    return list(dict.fromkeys(ids))


def tell(db, company_id: str, departments: Iterable[str], *, kind: str, title: str, body: str, key: str,
         urgent: bool = False) -> int:
    """Send once per ``key``. Never raises: the record itself is already saved."""
    departments = list(departments)
    try:
        if db.table("feed_events").select("id").eq("company_id", company_id).eq("entity_id", key[:200]).limit(1).execute().data:
            return 0  # already told
    except Exception:
        log.warning("Pricing desk feed could not be read")
    try:
        db.table("feed_events").insert({
            "company_id": company_id, "event_type": kind, "title": title[:200],
            "body": f"For {', '.join(LABELS[d] for d in departments)}. {body}"[:1000],
            "priority": "high" if urgent else "medium", "entity_id": key[:200],
        }).execute()
    except Exception:
        log.warning("Pricing desk feed entry could not be written")
    try:
        ids = recipients(db, company_id, departments)
        if not ids:
            return 0
        from app.alert_delivery.channels import ALL_CHANNELS, channel_enabled
        from app.alert_delivery.dispatcher import dispatch_alert
        from app.config import get_settings

        if not any(channel_enabled(get_settings(), channel) for channel in ALL_CHANNELS):
            return 0  # no outside channel is switched on; the feed entry is the alert

        async def send() -> int:
            report = await dispatch_alert(
                db, company_id=company_id, alert_type=kind, severity="urgent" if urgent else "routine",
                title=title, body=body, idempotency_key=key, user_ids=ids)
            return report.sent
        return asyncio.run(send())
    except Exception as exc:
        log.warning("Pricing desk alert could not be sent (%s)", type(exc).__name__)
        return 0
