"""
Logging out must end a session for good, not just until the token expires.

Ported from PR #108 (commit da63c75). /auth/refresh accepts a token that
expired up to REFRESH_TOKEN_EXPIRE_DAYS ago. Logout used to blacklist the
token's JTI only until the token's own expiry, so once that blacklist entry
lapsed, a logged-out (for example stolen) token could be exchanged for a
brand-new session for up to a week.

The Redis stand-in below has its own clock, so the test can move time forward
without sleeping. No real database or provider is contacted.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token, hash_password, password_session_version
from app.config import get_settings
from app.main import app

USER = "11111111-1111-4111-8111-111111111111"
COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


class ClockRedis:
    """Just enough of redis-py for token revocation, with a movable clock."""

    def __init__(self):
        self.now = 0.0
        self.values: dict[str, tuple[str, float | None]] = {}

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def _live(self, key):
        item = self.values.get(key)
        if item is None:
            return None
        value, expires_at = item
        if expires_at is not None and self.now >= expires_at:
            del self.values[key]
            return None
        return value

    def setex(self, key, ttl, value):
        self.values[key] = (str(value), self.now + int(ttl))
        return True

    def set(self, key, value, nx=False, ex=None, **_):
        if nx and self._live(key) is not None:
            return None
        self.values[key] = (str(value), None if ex is None else self.now + int(ex))
        return True

    def exists(self, key):
        return int(self._live(key) is not None)

    def info(self, _section):
        return {"uptime_in_seconds": 30 * 86400}

    def get(self, key):
        return self._live(key)

    def ttl(self, key):
        if self._live(key) is None:
            return -2
        _, expires_at = self.values[key]
        return -1 if expires_at is None else int(expires_at - self.now)


@pytest.fixture
def clock_redis(monkeypatch):
    import redis as redis_lib
    fake = ClockRedis()
    monkeypatch.setattr(redis_lib, "from_url", lambda *_a, **_k: fake)
    return fake


@pytest.fixture
def user_row(monkeypatch):
    """The refresh endpoint re-reads the user; serve an active owner."""
    hashed = hash_password("CorrectHorse123")
    row = {"is_active": True, "role": "owner", "company_id": COMPANY, "hashed_password": hashed}
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[row])
    monkeypatch.setattr("supabase.create_client", lambda *_a, **_k: db)
    return row


def _session_token(row) -> str:
    return create_access_token({
        "sub": USER, "company_id": COMPANY, "role": "owner",
        "pwd": password_session_version(USER, row["hashed_password"]),
    })


def test_logout_blacklists_the_token_for_the_whole_refresh_window(clock_redis, user_row):
    client = TestClient(app)
    token = _session_token(user_row)
    assert client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    from app.auth.jwt import decode_access_token
    jti = decode_access_token(token)["jti"]
    refresh_window = get_settings().refresh_token_expire_days * 86400
    assert clock_redis.ttl(f"jwt_revoked:{jti}") >= refresh_window


def test_logged_out_token_cannot_be_refreshed_after_it_expires(clock_redis, user_row):
    client = TestClient(app)
    token = _session_token(user_row)
    assert client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    # Move the Redis clock past the token's own lifetime (60 minutes by
    # default) but well inside the 7-day refresh window.
    clock_redis.advance(get_settings().access_token_expire_minutes * 60 + 120)

    response = client.post("/auth/refresh", json={"access_token": token})
    assert response.status_code == 401, response.text


def test_an_already_rotated_token_cannot_be_replayed_at_the_end_of_the_window(clock_redis, user_row):
    """
    A refreshed (rotated) token stays refreshable until 7 days after its OWN
    expiry, so its single-use mark must last that long too — not 7 days from
    the moment it was rotated, which is up to one token lifetime shorter.
    """
    client = TestClient(app)
    token = _session_token(user_row)
    assert client.post("/auth/refresh", json={"access_token": token}).status_code == 200

    # Just past 7 days after the rotation, still before 7 days after expiry.
    clock_redis.advance(get_settings().refresh_token_expire_days * 86400 + 60)

    replay = client.post("/auth/refresh", json={"access_token": token})
    assert replay.status_code == 401, replay.text


def test_a_session_that_was_not_logged_out_still_refreshes(clock_redis, user_row):
    """Control: the fix must not break ordinary refresh."""
    client = TestClient(app)
    response = client.post("/auth/refresh", json={"access_token": _session_token(user_row)})
    assert response.status_code == 200, response.text
    assert response.json()["access_token"]
