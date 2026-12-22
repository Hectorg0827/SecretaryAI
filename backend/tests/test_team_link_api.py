"""Team Link HTTP contract: auth, tenant isolation, golden rule, owner-only routes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.auth.rbac import get_current_user
from app.main import app
from team_link_fakes import COMPANY_B, LOGISTICS, MANAGER, OTHER_CO_OWNER, OWNER, REP, REP2, jwt_user, seeded_db


@pytest.fixture
def env(monkeypatch):
    db = seeded_db()
    state = {"user": None}
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: state["user"]
    # No QuickBooks in tests: preparation runs without connectors.
    monkeypatch.setattr("app.api.team_link._optional_adapter", lambda user, db: None)
    client = TestClient(app)

    def as_user(user_id, **override):
        state["user"] = jwt_user(db, user_id, **override)
        return client

    yield db, as_user
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_user, None)


def test_routes_require_authentication():
    client = TestClient(app)
    assert client.get("/api/team-link/requests/incoming").status_code == 401


def test_full_ask_edit_deliver_cycle(env):
    db, as_user = env
    sug = as_user(REP).post("/api/team-link/suggest", json={"question": "When does the Rioja container arrive?"})
    assert sug.status_code == 200
    target = sug.json()["candidates"][0]
    assert target["prompt"] == "Ask Maria Lopez (logistics)?"

    created = as_user(REP).post("/api/team-link/requests", json={
        "responder_id": target["user_id"], "question": "When does the Rioja container arrive?"})
    assert created.status_code == 201, created.text
    rid = created.json()["id"]
    assert created.json()["answer"] is None and created.json()["status"] == "pending"

    inbox = as_user(LOGISTICS).get("/api/team-link/requests/incoming").json()
    assert inbox["pending"][0]["question"] == "When does the Rioja container arrive?"
    # Bystander teammates never see it.
    assert as_user(REP2).get("/api/team-link/requests/incoming").json()["pending"] == []

    # No connector: nothing to accept, Maria edits instead.
    prep = as_user(LOGISTICS).post(f"/api/team-link/requests/{rid}/prepare")
    assert prep.status_code == 200 and prep.json()["draft_answer"] is None
    assert as_user(LOGISTICS).post(f"/api/team-link/requests/{rid}/decision",
                                   json={"action": "accept"}).status_code == 409
    ok = as_user(LOGISTICS).post(f"/api/team-link/requests/{rid}/decision",
                                 json={"action": "edit", "answer": "Thursday at Port Newark."})
    assert ok.status_code == 200 and ok.json()["status"] == "delivered"

    feed = as_user(REP).get("/api/team-link/feed").json()["items"]
    assert feed[0]["answer"] == "Thursday at Port Newark."
    as_user(REP).post(f"/api/team-link/requests/{rid}/seen")
    assert as_user(REP).get("/api/team-link/feed").json()["items"] == []


def test_requester_cannot_approve_own_request(env):
    db, as_user = env
    rid = as_user(REP).post("/api/team-link/requests", json={
        "responder_id": LOGISTICS, "question": "ETA?"}).json()["id"]
    r = as_user(REP).post(f"/api/team-link/requests/{rid}/decision", json={"action": "edit", "answer": "now"})
    assert r.status_code == 404


def test_other_tenant_cannot_touch_request(env):
    db, as_user = env
    rid = as_user(REP).post("/api/team-link/requests", json={
        "responder_id": LOGISTICS, "question": "ETA?"}).json()["id"]
    # Even with a forged company claim, the DB identity check refuses.
    forged = as_user(OTHER_CO_OWNER).post(f"/api/team-link/requests/{rid}/decision", json={"action": "decline"})
    assert forged.status_code == 404
    spoof = as_user(LOGISTICS, company_id=COMPANY_B).get("/api/team-link/requests/incoming")
    assert spoof.status_code == 403


def test_stale_jwt_role_is_not_trusted(env):
    db, as_user = env
    r = as_user(MANAGER, role="owner").get("/api/team-link/owner/shared")
    assert r.status_code == 403
    assert as_user(OWNER).get("/api/team-link/owner/shared").status_code == 200


def test_inactive_user_is_refused(env):
    db, as_user = env
    next(u for u in db.tables["users"] if u["id"] == REP)["is_active"] = False
    assert as_user(REP).get("/api/team-link/requests/outgoing").status_code == 403


def test_validation_rejects_unknown_topic_and_extra_fields(env):
    db, as_user = env
    assert as_user(REP).post("/api/team-link/requests", json={
        "responder_id": LOGISTICS, "question": "x", "topic": "everything"}).status_code == 422
    assert as_user(REP).post("/api/team-link/requests", json={
        "responder_id": LOGISTICS, "question": "x", "company_id": COMPANY_B}).status_code == 422
    assert as_user(REP).post("/api/team-link/requests", json={
        "responder_id": LOGISTICS, "question": "x", "audience": "partner"}).status_code == 422


def test_settings_rules_and_one_tap_off(env):
    db, as_user = env
    c = as_user(LOGISTICS)
    view = c.post("/api/team-link/settings/rules", json={"requester_id": REP, "topic": "logistics"}).json()
    assert view["rules"][0]["enabled"] is True and view["rules"][0]["requester"] == "Carlos Rep"
    assert c.post("/api/team-link/settings/rules", json={"topic": "margins"}).status_code == 403
    view = c.post("/api/team-link/settings/auto-off", json={"scope": "all"}).json()
    assert view["auto_answer_enabled"] is False and view["rules"][0]["enabled"] is False
    view = c.patch("/api/team-link/settings", json={"busy_mode": True, "private_topics": ["landed_cost"]}).json()
    assert view["busy_mode"] is True and view["private_topics"] == ["landed_cost"]


def test_company_policy_is_owner_only(env):
    db, as_user = env
    assert as_user(MANAGER).patch("/api/team-link/company-policy", json={"expiry_hours": 12}).status_code == 403
    view = as_user(OWNER).patch("/api/team-link/company-policy", json={"expiry_hours": 12}).json()
    assert view["company"]["expiry_hours"] == 12


def test_share_and_suggestion_routes(env):
    db, as_user = env
    r = as_user(LOGISTICS).post("/api/team-link/shares", json={
        "recipient_id": REP, "topic": "landed_cost", "answer": "Landed cost is $41.20/case."})
    assert r.status_code == 201
    assert as_user(REP).get("/api/team-link/requests/outgoing").json()["requests"][0]["answer"] == \
        "Landed cost is $41.20/case."
    assert as_user(REP).post("/api/team-link/shares", json={
        "recipient_id": REP2, "topic": "landed_cost", "answer": "x"}).status_code == 403
    assert as_user(LOGISTICS).get("/api/team-link/suggestions").json() == {"suggestions": []}


def test_sweep_task_is_scheduled():
    from celery_app import app as celery
    import tasks.team_link_sweep  # noqa: F401

    assert celery.conf.beat_schedule["team-link-sweep"]["task"] == "tasks.team_link_sweep.run"
    assert "tasks.team_link_sweep.run" in celery.tasks
