"""Issue #54 proof: a Redis crash or restart never revives a logged-out session.

Uses a real throwaway ``redis-server`` on a free port, without persistence, so
a killed server comes back having forgotten every logout. Skipped (reported as
such) when ``redis-server`` is not installed.
"""
from __future__ import annotations

import shutil
import socket
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.auth import jwt as token_lib
from app.auth.rbac import get_current_user

pytestmark = pytest.mark.skipif(shutil.which("redis-server") is None,
                                reason="redis-server binary not installed")

USER = "54545454-0000-4000-8000-000000000001"
COMPANY = "54545454-0000-4000-8000-000000000002"


class Server:
    def __init__(self, directory):
        self.directory = directory
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"redis://127.0.0.1:{self.port}/0"
        self.process = None

    def start(self):
        import redis
        self.process = subprocess.Popen(
            ["redis-server", "--port", str(self.port), "--bind", "127.0.0.1",
             "--save", "", "--appendonly", "no", "--dir", str(self.directory)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with redis.Redis.from_url(self.url) as client:
                    client.ping()
                return
            except redis.exceptions.ConnectionError:
                time.sleep(0.1)
        raise AssertionError("throwaway redis did not start")

    def kill(self):
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)


@pytest.fixture
def server(tmp_path, monkeypatch):
    instance = Server(tmp_path)
    monkeypatch.setattr(token_lib.settings, "redis_url", instance.url)
    try:
        instance.start()
        yield instance
    finally:
        instance.kill()


def _session() -> str:
    return token_lib.create_access_token({
        "sub": USER, "company_id": COMPANY, "role": "owner",
        "pwd": token_lib.password_session_version(USER, "stored-hash"),
    })


def _status(token: str) -> int:
    try:
        get_current_user(token=token)
        return 200
    except HTTPException as exc:
        return exc.status_code


def _past_start_margin():
    time.sleep(token_lib._STORE_START_MARGIN_SECONDS + 1.5)


@pytest.mark.asyncio
async def test_logged_out_session_stays_dead_through_crash_and_restart(server, monkeypatch):
    from app.api.auth import RefreshRequest, refresh_token
    row = {"is_active": True, "role": "owner", "company_id": COMPANY,
           "hashed_password": "stored-hash"}
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.execute.return_value = \
        SimpleNamespace(data=[row])
    monkeypatch.setattr("supabase.create_client", lambda *_a, **_k: db)

    async def refresh(token):
        try:
            await refresh_token(RefreshRequest(access_token=token))
            return 200
        except HTTPException as exc:
            return exc.status_code

    _past_start_margin()
    logged_out, still_open = _session(), _session()
    assert _status(logged_out) == _status(still_open) == 200
    token_lib.revoke_token(logged_out)
    assert _status(logged_out) == 401
    assert _status(still_open) == 200

    # Redis is down: nobody is let in, and logout is not falsely confirmed.
    server.kill()
    assert _status(logged_out) == _status(still_open) == 503
    assert await refresh(logged_out) == 503
    with pytest.raises(token_lib.RevocationStoreUnavailable):
        token_lib.revoke_token(still_open)

    # Redis is back but empty: the logout record is really gone...
    server.start()
    import redis
    with redis.Redis.from_url(server.url) as client:
        assert client.dbsize() == 0
    # ...and neither the session nor its refresh works.
    assert _status(logged_out) == 401
    assert await refresh(logged_out) == 401

    # Signing in again works, including one normal refresh.
    _past_start_margin()
    fresh = _session()
    assert _status(fresh) == 200
    assert await refresh(fresh) == 200
    assert await refresh(fresh) == 401
