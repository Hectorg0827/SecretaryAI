"""Reminder job and Lola chat knowledge grounding."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.api import chat
from app.scheduler.team_task_reminders import send_due_reminders

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)


class Q:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.op, self.payload = db, name, [], "select", None

    def select(self, *_): return self
    def eq(self, k, v): self.filters.append(lambda r: r.get(k) == v); return self
    def in_(self, k, vs): self.filters.append(lambda r: r.get(k) in vs); return self
    def is_(self, k, _v): self.filters.append(lambda r: r.get(k) is None); return self
    def lte(self, k, v): self.filters.append(lambda r: r.get(k) is not None and r[k] <= v); return self
    def limit(self, *_): return self
    def update(self, p): self.op, self.payload = "update", p; return self
    def insert(self, p): self.op, self.payload = "insert", p; return self

    def execute(self):
        rows = self.db.tables.setdefault(self.name, [])
        if self.db.fail:
            raise RuntimeError("db down")
        if self.op == "insert":
            rows.append(self.payload)
            return SimpleNamespace(data=[self.payload])
        hit = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in hit:
                r.update(self.payload)
        return SimpleNamespace(data=hit)


class DB:
    def __init__(self, tables):
        self.tables, self.fail = tables, False

    def table(self, name):
        return Q(self, name)


def _task(i, company, **kw):
    return {"id": i, "company_id": company, "assigned_to": "u", "title": f"Task {i}",
            "status": "open", "due_at": (NOW + timedelta(hours=10)).isoformat(),
            "remind_at": (NOW - timedelta(hours=1)).isoformat(), "last_reminded_at": None, **kw}


def test_reminders_write_events_once_per_window_per_tenant():
    db = DB({"team_tasks": [
        _task("t1", "A"), _task("t2", "B"), _task("t3", "A", status="done"),
        _task("t4", "A", remind_at=(NOW + timedelta(hours=2)).isoformat()),
    ]})
    assert send_due_reminders(db, now=NOW) == {"checked": 2, "reminded": 2, "errors": 0}
    events = db.tables["team_task_events"]
    assert {(e["task_id"], e["company_id"]) for e in events} == {("t1", "A"), ("t2", "B")}
    assert all(e["event_type"] == "reminder" and e["actor_id"] is None for e in events)
    # Second run within 24 hours sends nothing new.
    assert send_due_reminders(db, now=NOW + timedelta(hours=1))["reminded"] == 0


def test_reminder_scan_outage_is_reported_not_raised():
    db = DB({})
    db.fail = True
    assert send_due_reminders(db, now=NOW) == {"checked": 0, "reminded": 0, "errors": 1}


def test_beat_schedule_registers_hourly_reminders():
    from celery_app import app
    entry = app.conf.beat_schedule["team-task-reminders"]
    assert entry["task"] == "tasks.team_task_reminders.send_all"
    assert "tasks.team_task_reminders" in app.conf.include


DOCS = [
    {"id": "d1", "company_id": "A", "title": "State registration how-to",
     "body": "File the state registration with the ABC board.", "visible_roles": [], "archived_at": None},
    {"id": "d2", "company_id": "A", "title": "Payroll registration",
     "body": "Payroll registration steps.", "visible_roles": ["accounting"], "archived_at": None},
    {"id": "d3", "company_id": "B", "title": "Other tenant registration",
     "body": "registration registration", "visible_roles": [], "archived_at": None},
]


def test_chat_knowledge_context_is_role_and_tenant_scoped():
    db = DB({"knowledge_docs": [dict(d) for d in DOCS]})
    block = chat._company_knowledge_context(db, "A", "sales_rep", "how do we do a state registration?")
    assert "[doc:d1]" in block and "d2" not in block and "d3" not in block
    assert "<<<COMPANY_DOCUMENT_DATA>>>" in block and "assigned_accounts" in block
    # Roles without the team workspace (finance-only, viewer) get nothing.
    assert chat._company_knowledge_context(db, "A", "viewer", "registration") == ""
    assert chat._company_knowledge_context(db, "A", "ar_specialist", "registration") == ""


def test_chat_knowledge_context_fails_quietly():
    db = DB({})
    db.fail = True
    assert chat._company_knowledge_context(db, "A", "owner", "registration") == ""
