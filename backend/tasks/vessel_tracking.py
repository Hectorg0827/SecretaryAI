"""Ocean container tracking poll — every 6 hours.

No-op unless LOGISTICS_ENABLED and VESSEL_TRACKING_ENABLED are both true and
the chosen provider key is set. ETA changes go into the append-only ledger and
to the company's own devices as a push notification; nothing is sent outside.
"""
import asyncio
import logging

from celery_app import app
from tasks.base import get_supabase, locked_task

log = logging.getLogger(__name__)


def run_vessel_tracking(db, settings, provider=None, notify=None) -> dict:
    from app.api.logistics import ingest_integration_events
    from app.intelligence.wholesale_distribution.logistics.journey import ShipmentLedger
    from app.intelligence.wholesale_distribution.logistics.store import SupabaseEventStore
    from app.intelligence.wholesale_distribution.logistics.vessel_tracking import (
        VesselTrackingPoller, get_configured_provider,
    )

    provider = provider or get_configured_provider(settings)
    if provider is None:
        return {"skipped": "vessel tracking disabled or not configured"}
    poller = VesselTrackingPoller(db, provider, ingest_integration_events)
    summary = {"companies": 0, "alerts": 0, "errors": 0}
    companies = db.table("companies").select("id").execute().data or []
    for company in companies:
        cid = str(company.get("id") or "")
        if not cid:
            continue
        try:
            ledger = ShipmentLedger.load(cid, SupabaseEventStore(db))
            poller.sync_subscriptions(cid, ledger.shipments())
            result = poller.poll_company(cid)
        except Exception as exc:  # noqa: BLE001 — one tenant never stops the rest
            summary["errors"] += 1
            log.warning("vessel tracking failed for a company (%s)", type(exc).__name__)
            continue
        summary["companies"] += 1
        summary["errors"] += result.errors
        summary["alerts"] += len(result.alerts)
        if result.alerts and notify is not None:
            notify(db, cid, result.alerts)
    return summary


def _push_alerts(db, company_id: str, alerts) -> None:
    from app.api.notifications import send_push_notifications

    worst = max(alerts, key=lambda a: abs(a.delay_days or 0))
    body = worst.message if len(alerts) == 1 else f"{worst.message} ({len(alerts) - 1} more shipment ETA change(s).)"
    try:
        asyncio.run(send_push_notifications(
            db=db, company_id=company_id, title="Shipment arrival date changed", body=body,
            data={"type": "vessel_eta_change", "count": len(alerts)},
        ))
    except Exception as exc:  # noqa: BLE001
        log.warning("ETA change notification failed (%s)", type(exc).__name__)


@app.task(name="tasks.vessel_tracking.poll_all", bind=True, max_retries=1)
@locked_task("vessel_tracking", ttl_seconds=3600)
def poll_all(self):
    from app.config import get_settings

    return run_vessel_tracking(get_supabase(), get_settings(), notify=_push_alerts)
