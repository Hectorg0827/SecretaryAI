"""HTTP tests for /api/communications with an in-memory, tenant-aware fake DB.

No real Gmail, Outlook, Anthropic or Supabase call happens: the adapter is a
stub, AI is switched off (or replaced) and the DB is a dict of lists.
"""
from __future__ import annotations

import copy
import io
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api import communications as comms
from app.api.deps import get_adapter, get_db
from app.auth.jwt import create_access_token
from app.main import app

CO_A = "11111111-1111-1111-1111-111111111111"
CO_B = "22222222-2222-2222-2222-222222222222"
OWNER_A = "aaaaaaaa-0000-0000-0000-000000000001"


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.op, self.payload = db, table, [], "select", None
        self._limit = None

    def select(self, *_a, **_k):
        self.op = "select"
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, values):
        self.op, self.payload = "update", values
        return self

    def delete(self):
        self.op = "delete"
        return self

    def upsert(self, row, **_k):
        self.op, self.payload = "insert", row
        return self

    def eq(self, k, v):
        self.filters.append(lambda r, k=k, v=v: r.get(k) == v)
        return self

    def in_(self, k, vs):
        self.filters.append(lambda r, k=k, vs=tuple(vs): r.get(k) in vs)
        return self

    def lt(self, k, v):
        self.filters.append(lambda r, k=k, v=v: r.get(k) is not None and r.get(k) < v)
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, n):
        self._limit = n
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            items = self.payload if isinstance(self.payload, list) else [self.payload]
            for item in items:
                rows.append(copy.deepcopy(item))
            return SimpleNamespace(data=copy.deepcopy(items))
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in matched:
                r.update(copy.deepcopy(self.payload))
            return SimpleNamespace(data=copy.deepcopy(matched))
        if self.op == "delete":
            self.db.tables[self.table] = [r for r in rows if r not in matched]
            return SimpleNamespace(data=copy.deepcopy(matched))
        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=copy.deepcopy(matched))


class FakeDB:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {}

    def table(self, name):
        return _Query(self, name)


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    adapter = MagicMock()
    adapter.email_provider = MagicMock(return_value="outlook")
    adapter.get_emails = AsyncMock(return_value=[])
    adapter.send_email_reply = AsyncMock()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_adapter] = lambda: adapter
    monkeypatch.setattr(comms, "get_ai_call", lambda task, *_: None)
    yield SimpleNamespace(db=db, adapter=adapter, client=TestClient(app))
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_adapter, None)


def hdr(role="owner", company=CO_A, sub=OWNER_A):
    token = create_access_token({"sub": sub, "company_id": company, "role": role})
    return {"Authorization": f"Bearer {token}"}


OUTLOOK_MESSAGES = [
    {"id": "o-1", "from": "Ana", "from_email": "ana@cliente.example", "subject": "Queja: cajas dañadas",
     "snippet": "Llegaron 3 cajas rotas, necesitamos nota de crédito.", "labels": ["UNREAD"]},
    {"id": "o-2", "from": "Maersk", "from_email": "noreply@maersk.com", "subject": "Arrival notice",
     "snippet": "Container MSKU1234565 arrived.", "labels": ["UNREAD"]},
    {"id": "o-3", "from": "Bob", "from_email": "bob@friend.example", "subject": "Lunch?", "snippet": "Tacos?"},
]


def test_sync_triages_outlook_and_hides_what_does_not_matter(env):
    env.adapter.get_emails.return_value = OUTLOOK_MESSAGES
    r = env.client.post("/api/communications/triage/sync", json={"max_results": 10}, headers=hdr())
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 3 and r.json()["provider"] == "outlook"
    env.adapter.send_email_reply.assert_not_called()

    listed = env.client.get("/api/communications/triage", headers=hdr()).json()
    cats = [i["category"] for i in listed["items"]]
    assert cats == ["customer_problem", "shipping_broker"]          # "other" hidden, high priority first
    assert all(i["company_id"] == CO_A for i in listed["items"])
    assert listed["items"][0]["suggested_action"]["kind"] == "draft_reply"
    assert listed["items"][0]["language"] == "es"
    all_items = env.client.get("/api/communications/triage?include_all=true", headers=hdr()).json()
    assert all_items["total"] == 3


def test_gmail_sync_uses_same_rules(env):
    env.adapter.email_provider.return_value = "gmail"
    env.adapter.get_emails.return_value = [{
        "id": "g-1", "from": "Ana <ana@cliente.example>", "subject": "Queja: cajas dañadas",
        "body_preview": "Llegaron 3 cajas rotas, necesitamos nota de crédito.", "labels": ["UNREAD"]}]
    env.client.post("/api/communications/triage/sync", json={}, headers=hdr())
    row = env.db.tables["email_triage"][0]
    assert (row["provider"], row["category"]) == ("gmail", "customer_problem")


def test_resync_never_overwrites_user_corrections(env):
    env.adapter.get_emails.return_value = OUTLOOK_MESSAGES[:1]
    env.client.post("/api/communications/triage/sync", json={}, headers=hdr())
    tid = env.db.tables["email_triage"][0]["id"]
    env.client.patch(f"/api/communications/triage/{tid}", json={"category": "order"}, headers=hdr())
    r = env.client.post("/api/communications/triage/sync", json={}, headers=hdr()).json()
    assert r["created"] == 0 and r["skipped_existing"] == 1
    assert env.db.tables["email_triage"][0]["category"] == "order"
    assert env.db.tables["email_triage"][0]["method"] == "user"


def test_sync_without_mailbox_is_refused(env):
    env.adapter.email_provider.return_value = None
    r = env.client.post("/api/communications/triage/sync", json={}, headers=hdr())
    assert r.status_code == 409


def test_mailbox_failure_is_reported_not_hidden(env):
    env.adapter.get_emails.side_effect = RuntimeError("graph down")
    r = env.client.post("/api/communications/triage/sync", json={}, headers=hdr())
    assert r.status_code == 503
    assert env.db.tables.get("email_triage", []) == []


@pytest.mark.parametrize("role", ["sales_rep", "back_office", "viewer", "finance_controller"])
def test_email_content_is_owner_manager_only(env, role):
    assert env.client.get("/api/communications/triage", headers=hdr(role)).status_code == 403
    assert env.client.post("/api/communications/triage/sync", json={}, headers=hdr(role)).status_code == 403


def test_tenant_isolation_on_read_and_update(env):
    env.adapter.get_emails.return_value = OUTLOOK_MESSAGES[:1]
    env.client.post("/api/communications/triage/sync", json={}, headers=hdr())
    tid = env.db.tables["email_triage"][0]["id"]
    other = hdr(company=CO_B, sub="bbbbbbbb-0000-0000-0000-000000000001")
    assert env.client.get("/api/communications/triage", headers=other).json()["total"] == 0
    assert env.client.patch(f"/api/communications/triage/{tid}", json={"status": "done"},
                            headers=other).status_code == 404
    assert env.client.post("/api/communications/drafts", json={"triage_id": tid},
                           headers=other).status_code == 404
    assert env.db.tables["email_triage"][0]["status"] == "open"


def test_sender_rule_and_remember_sender(env):
    r = env.client.post("/api/communications/sender-rules",
                        json={"match_type": "domain", "match_value": "@Bodega.Example", "category": "supplier_update"},
                        headers=hdr())
    assert r.status_code == 200 and r.json()["match_value"] == "bodega.example"
    r = env.client.post("/api/communications/triage/manual",
                        json={"from_email": "ventas@bodega.example", "subject": "Hello", "body": "hi"},
                        headers=hdr())
    assert r.json()["category"] == "supplier_update" and r.json()["method"] == "sender_rule"
    bad = env.client.post("/api/communications/sender-rules",
                          json={"match_type": "address", "match_value": "nope", "category": "order"}, headers=hdr())
    assert bad.status_code == 422
    rule_id = env.db.tables["email_sender_rules"][0]["id"]
    assert env.client.delete(f"/api/communications/sender-rules/{rule_id}",
                             headers=hdr(company=CO_B)).status_code == 404
    assert env.client.delete(f"/api/communications/sender-rules/{rule_id}", headers=hdr()).status_code == 200


def test_attachment_extract_creates_review_draft(env):
    files = {"file": ("invoice.txt", io.BytesIO(b"COMMERCIAL INVOICE\nInvoice No: INV-9\nTotal Due: $1,000.05\n"),
                      "text/plain")}
    r = env.client.post("/api/communications/attachments/extract", files=files, headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["doc_kind"] == "invoice" and body["route_module"] == "cost_check"
    assert body["fields"]["total_amount"] == "1000.05" and body["status"] == "pending_review"
    listed = env.client.get("/api/communications/attachments?route_module=cost_check", headers=hdr()).json()
    assert len(listed["items"]) == 1
    eid = body["id"]
    assert env.client.post(f"/api/communications/attachments/{eid}/review", json={"decision": "accepted"},
                           headers=hdr(company=CO_B)).status_code == 404
    ok = env.client.post(f"/api/communications/attachments/{eid}/review", json={"decision": "accepted"},
                         headers=hdr()).json()
    assert ok["status"] == "accepted"
    again = env.client.post(f"/api/communications/attachments/{eid}/review", json={"decision": "rejected"},
                            headers=hdr()).json()
    assert again["already_processed"] is True


def test_attachment_rejects_bad_file_and_foreign_triage(env):
    r = env.client.post("/api/communications/attachments/extract",
                        files={"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")}, headers=hdr())
    assert r.status_code == 422
    r = env.client.post("/api/communications/attachments/extract",
                        files={"file": ("x.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
                        data={"triage_id": str(uuid.uuid4())}, headers=hdr())
    assert r.status_code == 404


def test_reply_draft_goes_to_approval_queue_not_sent(env):
    env.adapter.get_emails.return_value = OUTLOOK_MESSAGES[:1]
    env.client.post("/api/communications/triage/sync", json={}, headers=hdr())
    tid = env.db.tables["email_triage"][0]["id"]
    r = env.client.post("/api/communications/drafts", json={"triage_id": tid}, headers=hdr())
    assert r.status_code == 200, r.text
    draft = env.db.tables["drafts"][0]
    assert draft["company_id"] == CO_A and draft["status"] == "pending"
    assert draft["action_type"] == "email_reply"
    c = draft["content"]
    assert c["to"] == "ana@cliente.example" and c["language"] == "es"
    assert c["subject"].startswith("RE: ") and c["generated_by"] == "template"
    assert c["body"].startswith("Hola Ana:")
    env.adapter.send_email_reply.assert_not_called()


def test_new_email_in_english_with_ai(env, monkeypatch):
    seen = {}

    def factory(task, *_):
        async def call(prompt):
            seen["prompt"] = prompt
            return "Hello Tom,\nWe will confirm the delivery date.\nBest regards"
        return call
    monkeypatch.setattr(comms, "get_ai_call", factory)
    r = env.client.post("/api/communications/drafts",
                        json={"to": "tom@shop.example", "subject": "Delivery", "language": "en",
                              "purpose": "Tell Tom we will confirm the delivery date"}, headers=hdr())
    assert r.status_code == 200, r.text
    assert r.json()["content"]["generated_by"] == "ai"
    assert "English" in seen["prompt"]


def test_draft_validation_and_permissions(env):
    assert env.client.post("/api/communications/drafts", json={"to": "bad", "purpose": "x"},
                           headers=hdr()).status_code == 422
    assert env.client.post("/api/communications/drafts", json={"to": "a@b.example"},
                           headers=hdr()).status_code == 422
    assert env.client.post("/api/communications/drafts", json={"to": "a@b.example", "purpose": "x"},
                           headers=hdr("sales_rep")).status_code == 403


def test_policy_deny_blocks_draft(env):
    env.db.tables["policy_rules"] = [{"id": "r1", "company_id": CO_A, "is_active": True, "priority": 1,
                                      "action_class": "draft", "effect": "deny", "rule_name": "no drafts"}]
    r = env.client.post("/api/communications/drafts", json={"to": "a@b.example", "purpose": "hello"},
                        headers=hdr())
    assert r.status_code == 403
    assert env.db.tables.get("drafts", []) == []


def test_meeting_notes_to_followups(env):
    notes = "Action: Maria to send the price list by Friday\nTODO: call broker 2026-12-30\nRandom line"
    r = env.client.post("/api/communications/meeting-notes",
                        json={"notes": notes, "title": "Sales sync", "meeting_date": "2026-12-22"}, headers=hdr())
    assert r.status_code == 200 and r.json()["created"] == 2
    items = env.client.get("/api/communications/followups", headers=hdr()).json()["items"]
    assert {i["owner_name"] for i in items} == {"Maria", None}
    assert all(i["company_id"] == CO_A and i["provenance"]["line"] for i in items)
    fid = items[0]["id"]
    assert env.client.patch(f"/api/communications/followups/{fid}", json={"status": "done"},
                            headers=hdr(company=CO_B)).status_code == 404
    done = env.client.patch(f"/api/communications/followups/{fid}", json={"status": "done"}, headers=hdr())
    assert done.json()["status"] == "done"


def test_meeting_notes_upload_txt(env):
    r = env.client.post("/api/communications/meeting-notes/upload",
                        files={"file": ("notes.txt", io.BytesIO(b"Pendiente: revisar factura @Ana"), "text/plain")},
                        headers=hdr())
    assert r.status_code == 200 and r.json()["items"][0]["owner_name"] == "Ana"
    bad = env.client.post("/api/communications/meeting-notes/upload",
                          files={"file": ("n.docx", io.BytesIO(b"x"), "application/octet-stream")}, headers=hdr())
    assert bad.status_code == 422


def test_unified_adapter_reports_mail_provider():
    from app.connectors.unified_adapter import UnifiedDataAdapter
    adapter = UnifiedDataAdapter.__new__(UnifiedDataAdapter)
    adapter._gmail, adapter._outlook = None, None
    assert adapter.email_provider() is None
    adapter._outlook = object()
    assert adapter.email_provider() == "outlook"
    adapter._gmail = object()
    assert adapter.email_provider() == "gmail"


def test_repeated_sync_advances_past_already_triaged_messages(env):
    """Syncing never marks mail read, so a second sync must reach older messages."""
    mailbox = [{"id": f"o-{n}", "from": "Ana", "from_email": "ana@cliente.example",
                "subject": f"New purchase order {n}", "snippet": "PO number", "labels": ["UNREAD"]}
               for n in range(60)]

    async def get_emails(query="", max_results=20, known_ids=()):
        return mailbox[:max_results]
    env.adapter.get_emails.side_effect = get_emails

    first = env.client.post("/api/communications/triage/sync", json={"max_results": 25}, headers=hdr()).json()
    second = env.client.post("/api/communications/triage/sync", json={"max_results": 25}, headers=hdr()).json()
    third = env.client.post("/api/communications/triage/sync", json={"max_results": 25}, headers=hdr()).json()
    fourth = env.client.post("/api/communications/triage/sync", json={"max_results": 25}, headers=hdr()).json()
    assert (first["created"], second["created"], third["created"], fourth["created"]) == (25, 25, 10, 0)
    ids = sorted(int(r["provider_message_id"].split("-")[1]) for r in env.db.tables["email_triage"])
    assert ids == list(range(60))
    assert fourth["more_may_remain"] is False
    for call in env.adapter.get_emails.call_args_list:
        assert call.kwargs["max_results"] <= comms.SYNC_WINDOW_CAP
    env.adapter.send_email_reply.assert_not_called()


def test_sync_window_is_capped(env, monkeypatch):
    monkeypatch.setattr(comms, "SYNC_WINDOW_CAP", 10)
    mailbox = [{"id": f"o-{n}", "from_email": "a@b.example", "subject": "x"} for n in range(40)]

    async def get_emails(query="", max_results=20, known_ids=()):
        return mailbox[:max_results]
    env.adapter.get_emails.side_effect = get_emails
    env.client.post("/api/communications/triage/sync", json={"max_results": 5}, headers=hdr())
    env.client.post("/api/communications/triage/sync", json={"max_results": 5}, headers=hdr())
    r = env.client.post("/api/communications/triage/sync", json={"max_results": 5}, headers=hdr()).json()
    assert r["created"] == 0 and r["more_may_remain"] is True
    assert max(c.kwargs["max_results"] for c in env.adapter.get_emails.call_args_list) == 10
