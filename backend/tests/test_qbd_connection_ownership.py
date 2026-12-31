"""
A company must never be able to attach another company's QuickBooks Desktop.

Every tenant's QuickBooks Desktop is reached with ONE operator-level Conductor
API key plus that tenant's Conductor end-user ID, so the end-user ID is
effectively the key to a company's books. These tests pin the rule ported from
PR #108: an ID is accepted only when Conductor confirms it was created for the
calling company (sourceId == company_id) and no other company already uses it.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.auth.jwt import create_access_token
from app.main import app

COMPANY_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
COMPANY_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _headers(role: str = "owner", company_id: str = COMPANY_A) -> dict:
    token = create_access_token({"sub": "user-1", "company_id": company_id, "role": role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def db():
    mock = MagicMock()
    app.dependency_overrides[get_db] = lambda: mock
    yield mock
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def client():
    return TestClient(app)


def _no_clash(db):
    db.table.return_value.select.return_value.eq.return_value.neq.return_value.execute.return_value.data = []


class TestManualAttachRequiresOwnership:
    def _post(self, client, end_user_id="end_usr_victim", role="owner"):
        return client.post(
            "/api/settings/integrations/qbd",
            json={"end_user_id": end_user_id},
            headers=_headers(role=role),
        )

    def test_id_created_for_another_company_is_rejected(self, client, db):
        _no_clash(db)
        with patch("app.api.setup.settings") as st, patch(
            "app.api.setup._conductor_get",
            new=AsyncMock(return_value={"id": "end_usr_victim", "sourceId": COMPANY_B}),
        ):
            st.conductor_api_key = "ck_test"
            response = self._post(client)
        assert response.status_code == 403
        db.table.return_value.update.assert_not_called()

    def test_unverifiable_id_is_rejected(self, client, db):
        """Conductor unreachable or ID unknown: fail closed, never save."""
        _no_clash(db)
        with patch("app.api.setup.settings") as st, patch(
            "app.api.setup._conductor_get", new=AsyncMock(side_effect=RuntimeError("down")),
        ):
            st.conductor_api_key = "ck_test"
            response = self._post(client)
        assert response.status_code == 403
        db.table.return_value.update.assert_not_called()

    def test_no_operator_key_means_nothing_can_be_verified_or_saved(self, client, db):
        _no_clash(db)
        with patch("app.api.setup.settings") as st:
            st.conductor_api_key = ""
            response = self._post(client)
        assert response.status_code == 403
        db.table.return_value.update.assert_not_called()

    def test_id_that_could_change_the_request_path_is_refused_without_a_call(self, client, db):
        _no_clash(db)
        getter = AsyncMock(return_value={"sourceId": COMPANY_A})
        with patch("app.api.setup.settings") as st, patch("app.api.setup._conductor_get", new=getter):
            st.conductor_api_key = "ck_test"
            response = self._post(client, end_user_id="x/../end-users/other")
        assert response.status_code == 403
        getter.assert_not_called()
        db.table.return_value.update.assert_not_called()

    def test_id_already_used_by_another_company_is_rejected(self, client, db):
        db.table.return_value.select.return_value.eq.return_value.neq.return_value.execute.return_value.data = [
            {"id": COMPANY_B}
        ]
        with patch("app.api.setup.settings") as st, patch(
            "app.api.setup._conductor_get", new=AsyncMock(return_value={"sourceId": COMPANY_A}),
        ):
            st.conductor_api_key = "ck_test"
            response = self._post(client, end_user_id="end_usr_mine")
        assert response.status_code == 403
        db.table.return_value.update.assert_not_called()

    def test_own_id_is_accepted(self, client, db):
        _no_clash(db)
        with patch("app.api.setup.settings") as st, patch(
            "app.api.setup._conductor_get",
            new=AsyncMock(return_value={"id": "end_usr_mine", "sourceId": COMPANY_A, "status": "ok"}),
        ):
            st.conductor_api_key = "ck_test"
            response = self._post(client, end_user_id="end_usr_mine")
        assert response.status_code == 200, response.text
        saved = db.table.return_value.update.call_args[0][0]
        assert saved["conductor_end_user_id"] == "end_usr_mine"
        assert saved["qb_type"] == "desktop"

    @pytest.mark.parametrize("role", ["manager", "back_office", "sales_rep", "viewer"])
    def test_only_the_owner_can_attach(self, client, db, role):
        assert self._post(client, role=role).status_code == 403
        db.table.return_value.update.assert_not_called()


class TestConnectionIdIsOwnerOnlyInformation:
    @pytest.mark.parametrize("role,visible", [
        ("owner", True), ("manager", False), ("back_office", False),
        ("sales_rep", False), ("viewer", False),
    ])
    def test_end_user_id_only_shown_to_the_owner(self, client, db, role, visible):
        db.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [{
            "qb_type": "desktop", "qb_connection_status": "connected",
            "conductor_end_user_id": "end_usr_mine",
        }]
        response = client.get("/api/settings/integrations", headers=_headers(role=role))
        assert response.status_code == 200, response.text
        qbd = response.json()["quickbooks_desktop"]
        assert qbd["connected"] is True
        assert (qbd["end_user_id"] == "end_usr_mine") is visible


class TestSetupWizardDoesNotReuseAForeignId:
    def test_stored_id_that_is_not_ours_is_replaced_with_a_new_one(self, client, db):
        db.table.return_value.select.return_value.eq.return_value.single.return_value.execute.return_value.data = {
            "conductor_end_user_id": "end_usr_foreign"
        }
        posts: list[tuple[str, dict]] = []

        async def fake_post(path, body):
            posts.append((path, body))
            if path == "/end-users":
                return {"id": "end_usr_new"}
            return {"authFlowUrl": "https://conductor.example/auth", "connectionId": "conn_1"}

        with patch("app.api.setup.settings") as st, patch(
            "app.api.setup._conductor_get",
            new=AsyncMock(return_value={"id": "end_usr_foreign", "sourceId": COMPANY_B}),
        ), patch("app.api.setup._conductor_post", new=fake_post):
            st.conductor_api_key, st.conductor_publishable_key = "ck_test", "pk_test"
            response = client.post("/api/setup/qb-desktop/start", headers=_headers())
        assert response.status_code == 200, response.text
        assert response.json()["end_user_id"] == "end_usr_new"
        assert posts[0] == ("/end-users", posts[0][1]) and posts[0][1]["sourceId"] == COMPANY_A
        assert all("end_usr_foreign" not in path for path, _ in posts)

    def test_stored_id_that_is_ours_is_reused(self, client, db):
        db.table.return_value.select.return_value.eq.return_value.single.return_value.execute.return_value.data = {
            "conductor_end_user_id": "end_usr_mine"
        }
        posts: list[tuple[str, dict]] = []

        async def fake_post(path, body):
            posts.append((path, body))
            return {"authFlowUrl": "https://conductor.example/auth", "connectionId": "conn_1"}

        with patch("app.api.setup.settings") as st, patch(
            "app.api.setup._conductor_get",
            new=AsyncMock(return_value={"id": "end_usr_mine", "sourceId": COMPANY_A}),
        ), patch("app.api.setup._conductor_post", new=fake_post):
            st.conductor_api_key, st.conductor_publishable_key = "ck_test", "pk_test"
            response = client.post("/api/setup/qb-desktop/start", headers=_headers())
        assert response.status_code == 200, response.text
        assert response.json()["end_user_id"] == "end_usr_mine"
        assert posts == [("/auth-sessions", {"publishableKey": "pk_test", "endUserId": "end_usr_mine"})]


def _company(db, **row):
    base = {"qb_type": None, "qb_connection_status": "disconnected", "conductor_end_user_id": "end_usr_mine"}
    db.table.return_value.select.return_value.eq.return_value.single.return_value.execute.return_value.data = {**base, **row}


class TestConnectedMeansQuickBooksAnswered:
    def _status(self, client, *, answers):
        with patch("app.api.setup.settings") as st, patch(
            "app.api.setup.quickbooks_desktop_answers", new=AsyncMock(return_value=answers),
        ) as check:
            st.conductor_api_key = "ck_test"
            response = client.get("/api/setup/qb-desktop/status", headers=_headers())
        assert response.status_code == 200, response.text
        return response.json(), check

    def test_starting_setup_is_not_being_connected(self, client, db):
        _company(db)
        body, _ = self._status(client, answers=False)
        assert (body["connected"], body["status"], body["has_books"]) == (False, "pending", False)
        db.table.return_value.update.assert_not_called()
        db.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
            {"qb_type": None, "conductor_end_user_id": "end_usr_mine"}]
        shown = client.get("/api/settings/integrations", headers=_headers()).json()
        assert shown["quickbooks_desktop"]["connected"] is False

    def test_first_answer_switches_the_company_to_desktop(self, client, db):
        _company(db)
        body, _ = self._status(client, answers=True)
        assert body["connected"] is True
        db.table.return_value.update.assert_called_once_with({"qb_type": "desktop", "qb_connection_status": "connected"})

    def test_an_online_company_is_never_switched_or_trapped_in_setup(self, client, db):
        _company(db, qb_type="online", qb_connection_status="connected", qbo_realm_id="r")
        body, check = self._status(client, answers=True)
        assert (body["connected"], body["has_books"]) == (False, True)
        check.assert_not_awaited()
        db.table.return_value.update.assert_not_called()

    def test_quickbooks_being_closed_does_not_send_a_desktop_company_back_to_setup(self, client, db):
        _company(db, qb_type="desktop", qb_connection_status="connected")
        body, _ = self._status(client, answers=False)
        assert (body["connected"], body["has_books"]) == (False, True)

    def test_disconnecting_desktop_only_touches_desktop_companies(self, client, db):
        assert client.delete("/api/settings/integrations/qbd", headers=_headers()).status_code == 200
        update = db.table.return_value.update
        assert [c.args[0] for c in update.call_args_list] == [
            {"qb_type": None, "qb_connection_status": "disconnected"}, {"conductor_end_user_id": None}]
        update.return_value.eq.return_value.eq.assert_called_once_with("qb_type", "desktop")


def test_a_plain_worker_reads_the_refresh_queue():
    from celery_app import app as worker
    assert {q.name for q in worker.amqp.queues.values()} >= {"celery", "dashboard_refresh"}
