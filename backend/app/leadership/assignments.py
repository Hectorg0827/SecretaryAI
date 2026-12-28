"""Read-only monitors. Persist each observation and schedule in a single conditional write."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TABLE = "lola_assignments"
Kind = Literal["goal", "invoice", "claim"]


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    source_id: str = Field(min_length=1, max_length=200)
    due_on: date | None = None
    mode: Literal["observe", "recommend", "draft"] = "recommend"
    note: str = Field(default="", max_length=400)
    cadence_hours: Literal[6, 24, 168] = 24


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm", "pause", "resume", "close", "check"]
    revision: int = Field(ge=0)


def now():
    return datetime.now(timezone.utc)


def rows(db, company, *, due=None):
    query = db.table(TABLE).select("*").eq("company_id", company)
    if due:
        query = query.eq("state", "active").lte("next_check", due.isoformat()).order("next_check").limit(50)
        return query.execute().data or []

    # Archive volume must never hide a monitor that is still running.
    current = []
    while True:
        page = (db.table(TABLE).select("*").eq("company_id", company)
                .in_("state", ["proposed", "active", "paused"])
                .order("created_at", desc=True).order("id")
                .range(len(current), len(current) + 199).execute().data or [])
        if not page:
            break
        current.extend(page)
        if len(page) < 200:
            break
    archive = (query.in_("state", ["verified", "closed"]).order("created_at", desc=True)
               .order("id").limit(500).execute().data or [])
    return current + archive


def update(db, company, row, changes, event, at):
    history = [dict(at=at.isoformat(), **event), *row["history"]][:30]
    # A concurrent pause or a retry of the same check invalidates this write.
    return (db.table(TABLE).update(dict(changes, history=history, revision=row["revision"] + 1))
            .eq("company_id", company).eq("id", row["id"]).eq("revision", row["revision"]).execute().data)


def control(db, company, actor, key, body):
    result = db.table(TABLE).select("*").eq("company_id", company).eq("id", key).limit(1).execute().data
    if not result:
        raise LookupError
    row = result[0]
    allowed = {"proposed": {"confirm", "close"}, "active": {"pause", "check", "close"}, "paused": {"resume", "close"}}
    if body.revision != row["revision"] or body.action not in allowed.get(row["state"], set()):
        return False
    at = now()
    state = {"pause": "paused", "close": "closed"}.get(body.action, "active")
    changes = dict(state=state, next_check=at.isoformat() if state == "active" else None)
    return bool(update(db, company, row, changes, dict(action=body.action, actor=actor), at))


async def choices(db, company, adapter, kind):
    from app.leadership import goals
    from app.bill_backs import service, core

    if kind == "goal":
        return [dict(source_id=str(g["id"]), title=g["title"], due_on=g.get("deadline"))
                for g in goals.list_goals(db, company)
                if g["status"] == "active" and g.get("target_value") and g.get("metric")]
    if kind == "claim":
        return [dict(source_id=str(c["id"]), title=f'{c["claim_number"]} · {c["title"]}'[:300],
                     due_on=c.get("expected_by")) for c in service.claims(db, company) if c["status"] in core.OPEN]
    return [dict(source_id=str(i.qb_id), title=f'{i.customer_name} · QB {i.qb_id} · {i.date}'[:300],
                 due_on=str(i.due_date) if i.due_date else None,
                 source_context=dict(day=str(i.date), customer=str(i.customer_id)))
            for i in await adapter.get_open_invoice_summaries()
            if i.qb_id and i.customer_id and i.balance > 0]


async def create(db, company, actor, adapter, body):
    options = await choices(db, company, adapter, body.kind)
    matches = [o for o in options if o["source_id"] == body.source_id]
    if len(matches) != 1:
        raise LookupError
    return save_assignment(db, company, actor, body, matches[0])


def save_assignment(db, company, actor, body, entry, *, proposed=False):
    entry = entry.copy()
    if proposed:
        entry.update(state="proposed", next_check=None)
    if body.kind == "invoice" and body.due_on:
        entry["due_on"] = body.due_on.isoformat()
        entry["source_context"] = dict(entry["source_context"], promised_on=entry["due_on"])
    entry.update(mode=body.mode, note=body.note.strip(), company_id=company, created_by=actor, kind=body.kind, cadence_hours=body.cadence_hours,
                 history=[dict(action="proposed" if proposed else "created", actor=actor, at=now().isoformat())])
    return db.table(TABLE).insert(entry).execute().data[0]


def money(value):
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError
    return number


def evaluate(row, record, today):
    """A missing invoice or an ambiguous source is never proof of settlement."""
    if not record:
        return dict(code="review", attention=True)
    kind = row["kind"]
    if kind == "goal":
        p = record
        if p.get("state") == "scheduled":
            return dict(code="scheduled", attention=False, starts=p["window"]["start"])
        if p.get("state") == "unavailable":
            return dict(code="unavailable", attention=True)
        quality = p.get("quality") or {}
        if (p.get("state") not in {"achieved", "missed", "on_track", "behind", "in_progress"}
                or not quality or any(quality.get(k) for k in ("lines_skipped", "lines_without_brand", "customers_without_state"))):
            return dict(code="review", attention=True)
        if p["state"] == "achieved" and money(p["actual"]) < money(p["target"]):
            return dict(code="review", attention=True)
        return dict(code=p["state"], attention=p["state"] in ("behind", "missed") or bool(p.get("open_blockers")),
                    actual=p["actual"], target=p["target"], unit="cases" if p["metric"] == "cases" else p["currency"],
                    deadline=p.get("deadline"), blockers=p.get("open_blockers", 0))
    if kind == "claim":
        total, received = money(record["claimed_amount"]), money(record["received_amount"])
        if total <= 0:
            raise ValueError
        evidence = dict(actual=str(received), target=str(total), deadline=record.get("expected_by"))
        if record["status"] == "paid" and received >= total:
            return dict(code="reimbursed", attention=False, **evidence)
        if record["status"] not in ("sent", "approved", "part_paid") or received >= total:
            return dict(code="review", attention=True, **evidence)
    else:
        if (str(record.qb_id) != row["source_id"] or str(record.customer_id) != row["source_context"]["customer"]
                or str(record.date) != row["source_context"]["day"]
                or str(record.status).lower() in ("void", "voided", "deleted", "cancelled", "canceled")
                or money(record.total) <= 0):
            return dict(code="review", attention=True)
        balance = money(record.balance)
        promised = row["source_context"].get("promised_on")
        terms = getattr(record, "due_date", None)
        evidence = dict(actual=str(balance), unit=getattr(record, "currency", None),
                        deadline=promised or (terms.isoformat() if terms else None),
                        promised_on=promised)
        if balance == 0:
            return dict(code="zero_balance", attention=False, **evidence)
        if not evidence["deadline"]:
            return dict(code="review", attention=True, **evidence)
    late = bool(evidence["deadline"] and date.fromisoformat(evidence["deadline"]) < today)
    return dict(code="overdue" if late else "waiting", attention=late, **evidence)


def checkpoint(row, finding, at):
    verified = finding["code"] in ("achieved", "reimbursed", "zero_balance")
    hours = row["cadence_hours"]
    if finding["attention"]:
        hours = min(hours, 24)
    if finding["code"] == "unavailable":
        hours = 6
    next_at = at + timedelta(hours=hours)
    if finding.get("starts"):
        next_at = datetime.fromisoformat(finding["starts"]).replace(tzinfo=timezone.utc)
    if finding.get("deadline"):
        boundary = datetime.fromisoformat(finding["deadline"]).replace(tzinfo=timezone.utc) + timedelta(days=1)
        if at < boundary < next_at:
            next_at = boundary
    return dict(finding=finding, checked_at=at.isoformat(), state="verified" if verified else "active",
                next_check=None if verified else next_at.isoformat())


async def run_due(db, company, adapter_factory):
    from app.leadership import goals
    from app.bill_backs import service
    from tasks.base import automation_paused_for

    cid, at = company["id"], now()
    pending = rows(db, cid, due=at)
    if not pending or automation_paused_for(db, cid, "lola_assignments"):
        return 0
    import asyncio
    from app.leadership import agent
    adapter = None
    try:
        adapter = await asyncio.to_thread(adapter_factory, company)
        adapter.set_db(db)
    except Exception:
        adapter = None
    cache = {}

    async def source(row):
        kind, key = row["kind"], row["source_id"]
        if kind == "claim":
            return service.claim(db, cid, key)
        if kind == "goal":
            if "goals" not in cache:
                current = [g for g in goals.list_goals(db, cid) if g["status"] == "active"
                           and any(r["kind"] == "goal" and r["source_id"] == str(g["id"]) for r in pending)]
                progress = await goals.progress_for_goals(current, adapter=adapter, db=db, company_id=cid, today=at.date())
                cache["goals"] = {str(p["goal_id"]): p for p in progress}
            return cache["goals"].get(key)
        day = date.fromisoformat(row["source_context"]["day"])
        if day not in cache:
            cache[day] = await adapter.get_invoice_summaries_between(day, day)
        matches = [inv for inv in cache[day] if str(inv.qb_id) == key]
        return matches[0] if len(matches) == 1 else None

    saved = 0
    for row in pending:
        try:
            if row["kind"] == "investigation":
                saved += await agent.investigate(db, cid, row, adapter, at,
                                                 lambda: automation_paused_for(db, cid, "lola_assignments"))
                continue
            record = await source(row)
            finding = evaluate(row, record, at.date())
            if row["kind"] == "claim" and row["mode"] == "draft" and finding["code"] in ("overdue", "waiting"):
                match = await agent.settlement_match(db, cid, adapter, record, at.date())
                if match:
                    finding.update(code="approval", attention=True, match=match)
        except Exception:
            finding = dict(code="unavailable", attention=True)
        if row["mode"] != "observe":
            finding["step"] = plan(row, finding)
        if update(db, cid, row, checkpoint(row, finding, at), dict(action="checked", **finding), at):
            saved += 1
    return saved


def wake(db, company, kind, source_id):
    """Best effort after a committed source change. Scheduled checks cover missed events."""
    import logging
    try:
        query = (db.table(TABLE).select("*").eq("company_id", company).eq("kind", kind)
                 .eq("source_id", str(source_id)).eq("state", "active"))
        for row in query.limit(1).execute().data or []:
            at = now()
            update(db, company, row, dict(next_check=at.isoformat()), dict(action="changed"), at)
    except Exception:
        logging.getLogger(__name__).warning("Could not expedite assignment check")


def plan(row, finding):
    """Bounded playbooks. Suggestions have no write authority."""
    code = finding["code"]
    if code == "approval":
        return "verify_match"
    if code == "unavailable":
        return "retry"
    if code == "review":
        return "inspect"
    if code in ("zero_balance", "reimbursed", "achieved"):
        return "done"
    if row["kind"] == "goal":
        if finding.get("blockers"):
            return "blockers"
        if finding["attention"]:
            return "recover"
    if code == "overdue":
        return "collect" if row["kind"] == "invoice" else "supplier"
    return "monitor"
