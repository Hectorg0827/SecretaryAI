"""Compliance alert task — runs daily at 8 AM UTC."""
import asyncio
import logging
from celery_app import app
from tasks.base import get_supabase, task_lock, locked_task, automation_paused_for

log = logging.getLogger(__name__)


async def _notify_compliance(
    db, company_id: str, critical: int, warning: int, language: str = "English"
) -> None:
    """
    Send a push notification to all devices in the company when there are
    critical or warning compliance alerts. Text follows the company's
    preferred language (English or Spanish).
    """
    from app.i18n import t
    from app.scheduler.alert_routing import dispatch_company_alert

    async def _routed_push(*, db, company_id, title, body, data):
        # Honours each user's quiet hours; critical alerts are urgent and go now.
        await dispatch_company_alert(db, company_id, title=title, body=body,
                                     data=data, alert_type="compliance_alert")

    if critical > 0:
        parts = [t("compliance.critical.part", language, count=critical)]
        if warning > 0:
            parts.append(t("compliance.warning.part", language, count=warning))
        plural = "many" if (critical + warning) > 1 else "one"
        body = t(f"compliance.critical.body.{plural}", language, parts=", ".join(parts))
        await _routed_push(
            db=db,
            company_id=company_id,
            title=t("compliance.critical.title", language),
            body=body,
            data={"type": "compliance_alert", "critical": critical, "warning": warning},
        )
    elif warning > 0:
        plural = "many" if warning > 1 else "one"
        await _routed_push(
            db=db,
            company_id=company_id,
            title=t("compliance.warning.title", language),
            body=t(f"compliance.warning.body.{plural}", language, count=warning),
            data={"type": "compliance_alert", "critical": 0, "warning": warning},
        )


@app.task(name="tasks.compliance_alerts.check_all", bind=True, max_retries=2)
@locked_task("compliance_alerts", ttl_seconds=3600)
def check_all(self):
    """
    Run the compliance alert check for every active company.
    Results are stored in report_snapshots for review in the Compliance UI.
    Critical and warning alerts also trigger push notifications.
    """
    db = get_supabase()

    # Fetch all companies (compliance applies regardless of QB connection status)
    companies_result = db.table("companies").select("id,name,preferred_language").execute()
    companies = companies_result.data or []

    summary = {"processed": 0, "errors": 0, "total_critical": 0, "total_warning": 0, "notified": 0}

    from app.scheduler.compliance_alert_check import check_compliance_alerts

    for company in companies:
        if automation_paused_for(db, company["id"], "compliance_alerts"):
            continue
        try:
            result = asyncio.run(
                check_compliance_alerts(
                    company_id=company["id"],
                    db=db,
                )
            )
            # Failed or unconfirmed snapshot writes cannot trigger notifications.
            # An error after counting alerts must never be reported as a success.
            if result.get("error") or result.get("stored") is not True:
                summary["errors"] += 1
                log.warning(
                    "Compliance check incomplete for %s: %s",
                    company["id"],
                    result.get("error") or "snapshot persistence unconfirmed",
                )
                continue

            summary["processed"] += 1
            critical = result.get("critical", 0)
            warning = result.get("warning", 0)
            summary["total_critical"] += critical
            summary["total_warning"] += warning

            # Push notifications for companies with actionable alerts
            if critical > 0 or warning > 0:
                try:
                    asyncio.run(_notify_compliance(
                        db, company["id"], critical, warning,
                        language=company.get("preferred_language") or "English",
                    ))
                    summary["notified"] += 1
                except Exception as exc:
                    log.warning(
                        "Push notification failed for compliance alerts (company %s): %s",
                        company["id"],
                        type(exc).__name__,
                    )

        except Exception as exc:
            summary["errors"] += 1
            log.error("Compliance alert check failed for %s: %s", company["id"], type(exc).__name__)

    log.info(
        "Compliance alert check complete: %d companies, %d errors, "
        "%d critical / %d warning alerts, %d companies notified",
        summary["processed"],
        summary["errors"],
        summary["total_critical"],
        summary["total_warning"],
        summary["notified"],
    )
    return summary
