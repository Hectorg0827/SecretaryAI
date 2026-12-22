"""HTTP tests for /api/workspace: tenant isolation, role scopes and rules."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.auth.jwt import create_access_token

CO_A, CO_B = str(uuid.uuid4()), str(uuid.uuid4())
OWNER, MANAGER, REP, WH, COMP, ACCT, VIEWER = (str(uuid.uuid4()) for _ in range(7))
OTHER_OWNER = str(uuid.uuid4())
AR_SPEC = str(uuid.uuid4())


class FakeQuery:
    def __init__(self, db, table):
        self.db, self.table, self.filters = db, table, []
        self.op, self.payload, self._limit = "select", None, None

    def select(self, *_):
        return self

    def eq(self, key, value):
        self.filters.append(lambda r, k=key, v=value: r.get(k) == v)
        return self

    def in_(self, key, values):
        self.filters.append(lambda r, k=key, v=tuple(values): r.get(k) in v)
        return self

    def is_(self, key, value):
        assert value == "null"
        self.filters.append(lambda r, k=key: r.get(k) is None)
        return self

    def order(self, *_args, **_kw):
        return self

    def limit(self, n):
        self._limit = n
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, changes):
        self.op, self.payload = "update", changes
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            row = {"id": str(uuid.uuid4()), "created_at": datetime.now(timezone.utc).isoformat(),
                   "status": "open", "archived_at": None, "is_active": True,
                   "last_reminded_at": None, **self.payload}
            self.db.check_insert(self.table, row)
            rows.append(row)
            return SimpleNamespace(data=[dict(row)])
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in matched:
                r.update(self.payload)
            return SimpleNamespace(data=[dict(r) for r in matched])
        return SimpleNamespace(data=[dict(r) for r in matched[: self._limit or None]])


class FakeDB:
    def __init__(self):
        def user(uid, company, role):
            return {"id": uid, "company_id": company, "role": role, "is_active": True,
                    "full_name": role}
        self.tables = {"users": [
            user(OWNER, CO_A, "owner"), user(MANAGER, CO_A, "manager"),
            user(REP, CO_A, "sales_rep"), user(WH, CO_A, "warehouse"),
            user(COMP, CO_A, "compliance"), user(ACCT, CO_A, "accounting"),
            user(VIEWER, CO_A, "viewer"), user(OTHER_OWNER, CO_B, "owner"),
            user(AR_SPEC, CO_A, "ar_specialist"),
        ]}

    def check_insert(self, table, row):
        # Mirror the migration's same-company people trigger.
        for col in ("assigned_to", "created_by", "user_id", "completed_by", "actor_id"):
            if row.get(col) and not any(u["id"] == row[col] and u["company_id"] == row["company_id"]
                                        for u in self.tables["users"]):
                raise RuntimeError("Referenced person is not a member of this company")

    def table(self, name):
        return FakeQuery(self, name)


@pytest.fixture
def env():
    from app.main import app
    db = FakeDB()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    yield client, db
    app.dependency_overrides.pop(get_db, None)


def h(uid, company=CO_A, role=None):
    roles = {OWNER: "owner", MANAGER: "manager", REP: "sales_rep", WH: "warehouse",
             COMP: "compliance", ACCT: "accounting", VIEWER: "viewer", OTHER_OWNER: "owner"}
    token = create_access_token({"sub": uid, "company_id": company, "role": role or roles[uid]})
    return {"Authorization": f"Bearer {token}"}


def due(days=2):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


# ── tasks ────────────────────────────────────────────────────────────────
def test_manager_assigns_and_assignee_completes(env):
    client, db = env
    r = client.post("/api/workspace/tasks", headers=h(MANAGER),
                    json={"title": "Count bay 3", "assigned_to": WH, "due_at": due()})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["company_id"] == CO_A and task["remind_at"]  # default reminder set
    mine = client.get("/api/workspace/tasks", headers=h(WH)).json()
    assert [t["id"] for t in mine["tasks"]] == [task["id"]]
    assert client.patch(f"/api/workspace/tasks/{task['id']}", headers=h(WH),
                        json={"status": "done"}).json()["completed_at"]
    # Reopen is a manager decision.
    assert client.patch(f"/api/workspace/tasks/{task['id']}", headers=h(WH),
                        json={"status": "open"}).status_code == 403
    events = client.get(f"/api/workspace/tasks/{task['id']}/events", headers=h(MANAGER)).json()
    assert [e["event_type"] for e in events["events"]] == ["created", "status_changed"]


def test_staff_cannot_assign_others_or_see_others_tasks(env):
    client, db = env
    assert client.post("/api/workspace/tasks", headers=h(REP),
                       json={"title": "x", "assigned_to": WH}).status_code == 403
    own = client.post("/api/workspace/tasks", headers=h(REP), json={"title": "Call Bodega 9"})
    assert own.status_code == 201 and own.json()["assigned_to"] == REP
    assert client.get("/api/workspace/tasks", headers=h(WH)).json()["tasks"] == []
    assert client.get("/api/workspace/tasks?scope=team", headers=h(WH)).status_code == 403
    assert client.patch(f"/api/workspace/tasks/{own.json()['id']}", headers=h(WH),
                        json={"status": "done"}).status_code == 404
    team = client.get("/api/workspace/tasks?scope=team", headers=h(MANAGER)).json()
    assert len(team["tasks"]) == 1


def test_cross_tenant_isolation(env):
    client, db = env
    task = client.post("/api/workspace/tasks", headers=h(OWNER), json={"title": "A only"}).json()
    # Other company's owner cannot read, update or assign into company A.
    assert client.get("/api/workspace/tasks?scope=team", headers=h(OTHER_OWNER, CO_B)).json()["tasks"] == []
    assert client.patch(f"/api/workspace/tasks/{task['id']}", headers=h(OTHER_OWNER, CO_B),
                        json={"status": "done"}).status_code == 404
    assert client.post("/api/workspace/tasks", headers=h(OTHER_OWNER, CO_B),
                       json={"title": "x", "assigned_to": WH}).status_code == 404
    # A token claiming company A for a company-B user is refused by the DB re-check.
    assert client.get("/api/workspace/tasks", headers=h(OTHER_OWNER, CO_A)).status_code == 403


def test_stale_role_and_inactive_user_refused(env):
    client, db = env
    assert client.get("/api/workspace/tasks", headers=h(REP, role="manager")).status_code == 403
    db.tables["users"][2]["is_active"] = False
    assert client.get("/api/workspace/tasks", headers=h(REP)).status_code == 403


def test_viewer_and_finance_roles_have_no_workspace(env):
    client, _ = env
    assert client.get("/api/workspace/tasks", headers=h(VIEWER)).status_code == 403


def test_alert_task_is_idempotent_and_follow_up(env):
    client, db = env
    body = {"alert_ref": "inventory:SKU-7", "title": "Reorder SKU-7", "assigned_to": WH, "due_at": due(1)}
    first = client.post("/api/workspace/tasks/from-alert", headers=h(MANAGER), json=body).json()
    again = client.post("/api/workspace/tasks/from-alert", headers=h(MANAGER), json=body).json()
    assert first["already_exists"] is False and again["already_exists"] is True
    assert first["id"] == again["id"] and first["source"] == "lola_alert"
    assert client.post("/api/workspace/tasks/from-alert", headers=h(REP), json=body).status_code == 403
    follow = client.post("/api/workspace/tasks", headers=h(MANAGER),
                         json={"title": "Check delivery", "assigned_to": WH,
                               "follow_up_of": first["id"]})
    assert follow.status_code == 201 and follow.json()["follow_up_of"] == first["id"]


def test_schedule_suggestions(env):
    client, _ = env
    client.post("/api/workspace/tasks", headers=h(COMP), json={"title": "Renew NY licence", "due_at": due(3)})
    out = client.get("/api/workspace/schedule", headers=h(COMP)).json()
    assert out["suggestions"][0]["title"] == "Renew NY licence"
    assert "nothing was added" in out["note"]


# ── knowledge ────────────────────────────────────────────────────────────
def test_knowledge_visibility_and_cited_answers(env):
    client, db = env
    assert client.post("/api/workspace/knowledge", headers=h(REP),
                       json={"title": "x", "body": "y"}).status_code == 403
    doc = client.post("/api/workspace/knowledge", headers=h(OWNER), json={
        "title": "How do we do a state registration?",
        "body": "File the state registration with the ABC board, attach the COLA, pay the fee.",
        "visible_roles": ["compliance"]}).json()
    client.post("/api/workspace/knowledge", headers=h(OWNER), json={
        "title": "Holiday schedule", "body": "Office closed Dec 25.", "category": "company_rule"})
    ans = client.post("/api/workspace/lola/ask", headers=h(COMP),
                      json={"question": "how do we do a state registration"}).json()
    assert ans["grounded"] and ans["citations"][0]["doc_id"] == doc["id"]
    assert "compliance_calendar" in ans["scope"]
    hidden = client.post("/api/workspace/knowledge/ask", headers=h(WH),
                         json={"question": "state registration"}).json()
    assert hidden["grounded"] is False and hidden["citations"] == []
    titles = [d["title"] for d in client.get("/api/workspace/knowledge", headers=h(WH)).json()["documents"]]
    assert titles == ["Holiday schedule"]
    # Other tenant never sees company A docs.
    assert client.get("/api/workspace/knowledge", headers=h(OTHER_OWNER, CO_B)).json()["documents"] == []
    archived = client.patch(f"/api/workspace/knowledge/{doc['id']}", headers=h(MANAGER),
                            json={"archived": True})
    assert archived.status_code == 200
    assert client.post("/api/workspace/knowledge/ask", headers=h(COMP),
                       json={"question": "state registration"}).json()["grounded"] is False


# ── onboarding ───────────────────────────────────────────────────────────
def test_onboarding_template_assignment_and_progress(env):
    client, db = env
    defaults = client.get("/api/workspace/onboarding/defaults/warehouse", headers=h(MANAGER)).json()
    tpl = client.post("/api/workspace/onboarding/templates", headers=h(MANAGER), json={
        "role": "warehouse", "title": "Warehouse starter", "items": defaults["items"]})
    assert tpl.status_code == 201, tpl.text
    bad = client.post("/api/workspace/onboarding/templates", headers=h(MANAGER), json={
        "role": "warehouse", "title": "Bad", "items": [{"key": "Bad Key", "title": "x"}]})
    assert bad.status_code == 422
    assign = client.post("/api/workspace/onboarding/assignments", headers=h(MANAGER),
                         json={"user_id": WH, "start_date": datetime.now(timezone.utc).date().isoformat()})
    assert assign.status_code == 201, assign.text
    aid = assign.json()["id"]
    assert client.post("/api/workspace/onboarding/assignments", headers=h(WH),
                       json={"user_id": WH, "start_date": "2026-12-01"}).status_code == 403
    done = client.post(f"/api/workspace/onboarding/assignments/{aid}/items/read_company_rules/complete",
                       headers=h(WH))
    assert done.status_code == 201 and done.json()["completed"] == 1
    assert client.post(f"/api/workspace/onboarding/assignments/{aid}/items/nope/complete",
                       headers=h(WH)).status_code == 404
    assert client.post(f"/api/workspace/onboarding/assignments/{aid}/items/set_password/complete",
                       headers=h(REP)).status_code == 404  # not their checklist
    me = client.get("/api/workspace/onboarding/me", headers=h(WH)).json()
    assert me["checklists"][0]["total"] == len(defaults["items"])
    team = client.get("/api/workspace/onboarding/team", headers=h(OWNER)).json()
    assert team["checklists"][0]["user_id"] == WH


# ── office ───────────────────────────────────────────────────────────────
def test_office_templates_render_without_inventing(env):
    client, _ = env
    tpl = client.post("/api/workspace/office/templates", headers=h(OWNER), json={
        "name": "Delivery note", "body": "To {{customer}}: order {{order_no}} arrives {{date}}."}).json()
    out = client.post(f"/api/workspace/office/templates/{tpl['id']}/render", headers=h(REP),
                      json={"values": {"customer": "Bodega 9"}}).json()
    assert out == {"text": "To Bodega 9: order [[order_no]] arrives [[date]].",
                   "missing": ["order_no", "date"]}
    listed = client.get("/api/workspace/office/templates", headers=h(WH)).json()["templates"]
    assert listed[0]["placeholders"] == ["customer", "order_no", "date"]


# ── role homes ───────────────────────────────────────────────────────────
def test_role_homes_are_scoped(env):
    client, db = env
    db.tables["accounts"] = [
        {"id": "a1", "company_id": CO_A, "name": "Mine", "assigned_rep_id": REP, "current_balance": 999},
        {"id": "a2", "company_id": CO_A, "name": "Not mine", "assigned_rep_id": OWNER},
        {"id": "a3", "company_id": CO_B, "name": "Other tenant", "assigned_rep_id": REP},
    ]
    db.tables["purchasing_orders"] = [
        {"id": "p1", "company_id": CO_A, "po_number": "PO-1", "status": "approved"},
        {"id": "p2", "company_id": CO_A, "po_number": "PO-2", "status": "draft"},
        {"id": "p3", "company_id": CO_B, "po_number": "PO-9", "status": "approved"},
    ]
    db.tables["report_snapshots"] = [{
        "company_id": CO_A, "report_type": "compliance_alerts", "generated_at": "2026-12-21T08:15:00Z",
        "payload": {"alerts": [
            {"item_name": "NJ licence", "days_until": 40, "message": "ignored field"},
            {"item_name": "NY permit", "days_until": 10}]}}]
    rep = client.get("/api/workspace/home", headers=h(REP)).json()
    assert rep["config"]["data_scope"] == "assigned_accounts"
    assert [a["name"] for a in rep["data"]["my_accounts"]["accounts"]] == ["Mine"]
    wh = client.get("/api/workspace/home", headers=h(WH)).json()
    assert [o["po_number"] for o in wh["data"]["inbound"]["inbound_orders"]] == ["PO-1"]
    comp = client.get("/api/workspace/home", headers=h(COMP)).json()
    assert [i["item_name"] for i in comp["data"]["compliance_calendar"]["items"]] == ["NY permit", "NJ licence"]
    assert "message" not in comp["data"]["compliance_calendar"]["items"][0]
    acct = client.get("/api/workspace/home", headers=h(ACCT)).json()
    assert acct["config"]["data_scope"] == "ar_ap_counts"
    assert acct["data"]["ar_ap"]["status"] in {"not_assessed", "observed", "unavailable"}
    owner = client.get("/api/workspace/home", headers=h(OWNER)).json()
    assert "team_tasks" in owner["data"] and "my_accounts" not in owner["data"]


def test_department_roles_blocked_from_legacy_routes(env):
    client, _ = env
    assert client.get("/api/accounts", headers=h(WH)).status_code == 403
    assert client.get("/api/dashboard/summary", headers=h(ACCT)).status_code == 403
    assert client.post("/api/chat/message", headers=h(COMP), json={"message": "hi"}).status_code == 403


def test_people_list_is_manager_only_and_tenant_scoped(env):
    client, _ = env
    people = client.get("/api/workspace/people", headers=h(MANAGER)).json()["people"]
    ids = {p["id"] for p in people}
    assert WH in ids and OTHER_OWNER not in ids
    assert all(set(p) == {"id", "full_name", "role"} for p in people)  # no emails
    assert client.get("/api/workspace/people", headers=h(WH)).status_code == 403


def test_work_is_never_assigned_to_people_who_cannot_open_it(env):
    """Viewers and finance-only staff cannot use /api/workspace, so they are
    neither offered as assignees nor accepted by any assignment write."""
    client, db = env
    people = {p["id"] for p in client.get("/api/workspace/people", headers=h(MANAGER)).json()["people"]}
    assert VIEWER not in people and AR_SPEC not in people and WH in people
    for target in (VIEWER, AR_SPEC):
        assert client.post("/api/workspace/tasks", headers=h(MANAGER),
                           json={"title": "x", "assigned_to": target}).status_code == 422
        assert client.post("/api/workspace/tasks/from-alert", headers=h(MANAGER), json={
            "alert_ref": f"inv:{target[:8]}", "title": "x", "assigned_to": target}).status_code == 422
    task = client.post("/api/workspace/tasks", headers=h(MANAGER),
                       json={"title": "y", "assigned_to": WH}).json()
    assert client.patch(f"/api/workspace/tasks/{task['id']}", headers=h(MANAGER),
                        json={"assigned_to": VIEWER}).status_code == 422
    db.tables.setdefault("onboarding_templates", []).append({
        "id": "tpl-viewer", "company_id": CO_A, "role": "viewer", "is_active": True,
        "items": [{"key": "a", "title": "A", "kind": "onboarding", "due_offset_days": 1}]})
    assert client.post("/api/workspace/onboarding/assignments", headers=h(MANAGER),
                       json={"user_id": VIEWER, "start_date": "2026-12-01"}).status_code == 422
    assert all(t["assigned_to"] not in (VIEWER, AR_SPEC) for t in db.tables["team_tasks"])
