"""Owner-enabled scans. The broker gets only a company id, never email or credentials."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses

from app.communications.mail_scan import read_window
from celery_app import app
from tasks.base import automation_paused_for, build_adapter, get_supabase, locked_task

log = logging.getLogger(__name__)


@app.task(name="tasks.mail_monitor.dispatch")
def dispatch():
    db = get_supabase()
    offset = 0
    while True:
        rows = (db.table("mail_monitor_settings").select("company_id").eq("monitoring", True)
                .order("company_id").range(offset, offset + 199).execute().data or [])
        for row in rows:
            scan.apply_async(args=[row["company_id"]], expires=540)
        if len(rows) < 200:
            return offset + len(rows)
        offset += len(rows)


def _enabled(db, cid):
    rows = (db.table("mail_monitor_settings").select("*").eq("company_id", cid)
            .eq("monitoring", True).execute().data or [])
    if len(rows) != 1 or automation_paused_for(db, cid, "mail_monitor"):
        return None
    owners = (db.table("users").select("id").eq("company_id", cid).eq("id", rows[0]["user_id"])
              .eq("role", "owner").eq("is_active", True).execute().data or [])
    return rows[0] if len(owners) == 1 else None


def _record(db, settings, **values):
    (db.table("mail_monitor_settings").update(values).eq("company_id", settings["company_id"])
     .eq("user_id", settings["user_id"]).eq("monitoring", True).execute())


async def _sync(db, settings, adapter):
    from app.api.communications import _sender_rules, _triage_row
    from app.communications import center, triage

    cid = settings["company_id"]
    start = datetime.now(timezone.utc)
    last = settings.get("last_sync")
    since = datetime.fromisoformat(last.replace("Z", "+00:00")) - timedelta(minutes=2) if last else None
    raw = await read_window(adapter, since)
    if _enabled(db, cid) != settings:
        return "paused"
    provider = adapter.email_provider()
    rules = _sender_rules(db, cid)
    rows = {}
    for message in raw:
        email = triage.normalize_provider_message(provider, message)
        key = email.provider_message_id
        if key in rows:
            continue
        row = _triage_row(cid, email, await triage.triage_email(email, rules))
        recipients = getaddresses([message.get("to") or ""])
        row.update(direction=message["direction"],
                   recipient_email=recipients[0][1][:320] if len(recipients) == 1 else "",
                   extracted_text=message["extracted_text"] or "")
        rows[key] = row
    # The provider unique constraint also covers concurrent interactive sync.
    # Never overwrite a person's review, category correction, or approval.
    batch = list(rows.values())
    for offset in range(0, len(batch), 50):
        (db.table("email_triage").upsert(batch[offset:offset+50],
                                         on_conflict="company_id,provider,provider_message_id",
                                         ignore_duplicates=True).execute())
    # The usual recent window also catches manual syncs and existing promises.
    # Resolve any overflow by provider id, including replay after partial failure.
    saved = list(db.table("email_triage").select("*").eq("company_id", cid)
                 .order("created_at", desc=True).limit(500).execute().data or [])
    missing = list(rows.keys() - {r["provider_message_id"] for r in saved if r["provider"] == provider})
    for offset in range(0, len(missing), 15):
        saved.extend(db.table("email_triage").select("*").eq("company_id", cid)
                     .eq("provider", provider).in_("provider_message_id", missing[offset:offset + 15])
                     .execute().data or [])
    # A prior manual scan may lack direction and attachment metadata. Update
    # just those provider facts, leaving review and workflow state intact.
    for old in saved:
        if old["provider"] != provider:
            continue
        new = rows.pop(old["provider_message_id"], None)
        if new and (new["direction"] == "sent" or new["attachment_names"]):
            fields = ("direction", "recipient_email", "attachment_names", "extracted_text")
            changes = {k: new[k] for k in fields if old.get(k) != new[k]}
            if changes:
                (db.table("email_triage").update(changes)
                 .eq("company_id", cid).eq("id", old["id"]).execute())
                old.update(changes)
    if rows:
        raise RuntimeError("Could not verify triage writes")
    await center.refresh(db, cid, settings["user_id"], settings["level"], adapter=adapter, rows=saved)
    _record(db, settings, last_sync=start.isoformat(), last_error=None)
    return "synced"


@app.task(name="tasks.mail_monitor.scan", soft_time_limit=420, time_limit=480)
@locked_task(lambda company_id: f"mail_monitor:{company_id}", ttl_seconds=540)
def scan(company_id):
    from app.middleware.subscription_guard import companies_with_access

    db = get_supabase()
    settings = _enabled(db, company_id)
    if not settings:
        return "paused"
    try:
        companies = db.table("companies").select("*").eq("id", company_id).execute().data or []
        if len(companies) != 1 or not companies_with_access(db, companies):
            return "inactive"
        return asyncio.run(_sync(db, settings, build_adapter(companies[0])))
    except Exception:
        log.warning("Mailbox scan incomplete; keeping the last successful watermark")
        _record(db, settings, last_error="Mailbox scan incomplete. Check the connection and retry.")
        return "incomplete"
