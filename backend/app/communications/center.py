"""One company-scoped action ledger for sync, inbox, Lola and home."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from app.communications.events import analyze
from app.communications.mail_context import enrich, invoice_context

EAST = ZoneInfo("America/New_York")
log = logging.getLogger(__name__)


def today():
    return datetime.now(EAST).date()


def scoped(db, table, company, fields="*"):
    return db.table(table).select(fields).eq("company_id", company)


def settings(db, company):
    rows = scoped(db, "mail_monitor_settings", company).limit(1).execute().data
    return rows[0] if rows else {"monitoring": False, "level": 1}


def members(db, company):
    rows = scoped(db, "users", company, "id,full_name,role").eq(
        "is_active", True).in_("role", ["owner", "manager"]).execute().data
    return [{"id": r["id"], "name": r.get("full_name") or r["role"]} for r in rows]


def _stamp(row):
    value = row.get("received_at") or ""
    for parse in (datetime.fromisoformat, parsedate_to_datetime):
        try:
            dt = parse(value)
            if dt.tzinfo:
                return dt.timestamp()
        except (TypeError, ValueError, OverflowError, IndexError):
            continue
    return None


def _reply_key(row):
    sent = row.get("direction") == "sent"
    address = row.get("recipient_email" if sent else "from_email")
    if address and row.get("thread_id"):
        return row["provider"], row["thread_id"], address.strip().casefold()


def derive(rows, day, invoices):
    replies = {}
    for row in rows:
        key, stamp = _reply_key(row), _stamp(row)
        if key and stamp and row.get("direction") != "sent":
            replies[key] = max(stamp, replies.get(key, 0))
    for row in rows:
        for event in analyze(row, day, invoices):
            if event["kind"] == "waiting":
                stamp = _stamp(row)
                if stamp and replies.get(_reply_key(row), 0) > stamp:
                    # A reply warrants review. It does not prove fulfillment.
                    event.update(title="Review reply", due_date=None, priority="normal",
                                 next_action="Check whether the response resolves the request.",
                                 evidence="A later message from the recipient is in this thread.")
            yield {"company_id": row["company_id"], "triage_id": row["id"],
                   "kind": event["kind"], "details": event}


async def refresh(db, company_id, user_id, level, *, adapter=None, rows=None):
    if rows is None:
        rows = scoped(db, "email_triage", company_id).order(
            "created_at", desc=True).limit(500).execute().data
    rows = [r for r in rows if r["company_id"] == company_id]
    day = today()
    actions = list(derive(rows, day, None))
    if adapter is not None and any(a["kind"] == "payment" for a in actions):
        try:
            from app.connectors.unified_adapter import read_invoice_summaries
            invoices = await read_invoice_summaries(adapter, 90)
            invoices = await invoice_context(adapter, invoices)
            actions = list(derive(rows, day, invoices))
            checked = datetime.now(timezone.utc).isoformat(timespec="minutes")
            for action in actions:
                if action["kind"] == "payment":
                    action["details"]["evidence"] += f" Snapshot checked {checked}."
        except Exception:
            log.warning("Mail center: invoice comparison unavailable")
    await enrich(db, company_id, actions, rows, adapter, day)
    # Only derived columns are in the conflict update. Never overwrite a
    # human assignment, decision, snooze, id or creation timestamp on replay.
    for index in range(0, len(actions), 50):
        db.table("mail_actions").upsert(actions[index:index + 50],
            on_conflict="company_id,triage_id,kind").execute()
    return len(actions)


_TEMPLATES = {
    "payment": ("Could you confirm the payment date and the invoices covered?",
                "¿Podría confirmar la fecha del pago y las facturas incluidas?"),
    "pricing": ("Please confirm the effective date and which open orders are affected.",
                "Por favor confirme la fecha de vigencia y los pedidos pendientes afectados."),
    "order": ("Please confirm the requested delivery window and receiving location.",
              "Por favor confirme el horario de entrega y el lugar de recepción."),
    "opportunity": ("Which quantities and delivery location should we use for the quote?",
                    "¿Qué cantidades y dirección de entrega debemos usar para la cotización?"),
    "logistics": ("Could you confirm the latest ETA and any outstanding documents?",
                  "¿Podría confirmar la llegada estimada y los documentos pendientes?"),
    "billback": ("Please confirm the promotion dates, hours and samples used.",
                 "Por favor confirme las fechas, horas y muestras de la promoción."),
    "service": ("Could you share the delivery reference and affected quantities?",
                "¿Podría compartir la referencia de entrega y las cantidades afectadas?"),
    "waiting": ("Could you send an update on my earlier request?",
                "¿Podría darme una actualización sobre mi solicitud anterior?"),
}


def visible(db, company, level=1, *, include_closed=False):
    day = today().isoformat()
    items = []
    fields = ("*,source:email_triage!inner("
                   "id,company_id,provider,from_name,from_email,subject,snippet,received_at,"
                   "language,category,confidence,method,signals,priority,matters,suggested_action,"
                   "status,attachment_names,created_at,direction,recipient_email)")
    rows = scoped(db, "mail_actions", company, fields).eq("status", "open").eq("source.status", "open").order(
        "created_at", desc=True).limit(500).execute().data
    if include_closed:
        rows += scoped(db, "mail_actions", company, fields).in_("status", ["done", "dismissed"]).eq(
            "source.status", "open").order("changed_at", desc=True).limit(100).execute().data
    for row in rows:
        source = row["source"]
        if source["company_id"] != company:
            continue
        item = {**row["details"], **{k: v for k, v in row.items() if k != "details"}}
        if item.get("due_date") and item["due_date"] <= day:
            item["priority"] = "high"
        if level >= 2 and item["kind"] in _TEMPLATES and item["title"] != "Review reply":
            es = source.get("language") == "es"
            item["preview"] = ("Hola,\n\n" if es else "Hello,\n\n") + _TEMPLATES[item["kind"]][int(es)]
        items.append(item)
    return sorted(items, key=lambda x: ((x.get("snooze_until") or "") > day,
                   x["priority"] != "high", x.get("due_date") or "9999"))


def summary(db, company):
    day = today().isoformat()
    items = [r for r in visible(db, company) if (r.get("snooze_until") or "") <= day]
    return {"open": len(items), "urgent": sum(i["priority"] == "high" for i in items),
            "overdue": sum((i.get("due_date") or "9999") < day for i in items),
            "top": items[0]["title"] if items else None}


def impact(db, company, items):
    start = datetime.now(EAST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = start.astimezone(timezone.utc).isoformat()
    counts = {}
    for key, state in (("detected", None), ("completed", "done"), ("dismissed", "dismissed")):
        query = db.table("mail_actions").select("id", count="exact").eq("company_id", company)
        if state:
            query = query.eq("status", state).gte("changed_at", month)
        else:
            query = query.gte("created_at", month)
        counts[key] = query.limit(1).execute().count
    day = today().isoformat()
    counts.update(overdue=sum((i.get("due_date") or "9999") < day for i in items),
                  waiting=sum(i["kind"] == "waiting" and i["title"] != "Review reply" for i in items),
                  assigned=sum(bool(i.get("assigned_to")) for i in items))
    return counts
