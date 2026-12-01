"""
Authenticator (TOTP) codes: limited guesses per account, and each code works once.

Ported from PR #108 (commit da63c75). The second sign-in step (pre-auth token
+ 6-digit code) was only limited per client IP, so guesses spread over many
addresses were unlimited for one account, and a code seen over someone's
shoulder or captured in transit could be used again inside its ~90-second
validity window.

Uses the local test Redis with a fresh random user per test, so no state is
shared between tests. No real database or provider is contacted.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyotp
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token, hash_password, password_session_version
from app.config import get_settings
from app.main import app
from app.utils.encryption import encrypt

COMPANY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PASSWORD = "CorrectHorse123"


@pytest.fixture
def account(monkeypatch):
    """A synthetic owner with 2FA on, served by a stand-in database."""
    user_id = str(uuid.uuid4())
    secret = pyotp.random_base32()
    hashed = hash_password(PASSWORD)
    row = {
        "id": user_id, "company_id": COMPANY, "role": "owner", "is_active": True,
        "hashed_password": hashed, "totp_enabled": True,
        "totp_secret": encrypt(secret, get_settings().secret_key),
    }
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[row])
    monkeypatch.setattr("supabase.create_client", lambda *_a, **_k: db)
    # Simulate guesses arriving from many different client addresses: the
    # per-IP sign-in limiter never trips, so only a per-account limit can help.
    from app.utils import rate_limiter
    monkeypatch.setattr(rate_limiter.login_limiter, "is_allowed", lambda _key: True)
    return SimpleNamespace(
        id=user_id, email=f"{user_id}@example.com", totp=pyotp.TOTP(secret),
        pre_auth=create_access_token(
            {"sub": user_id, "scope": "2fa_pending", "pwd": password_session_version(user_id, hashed)},
            expires_delta=timedelta(minutes=5),
        ),
    )


def _wrong_code(totp: pyotp.TOTP) -> str:
    """A well-formed code that is not valid right now (or one step either side)."""
    return next(c for c in (f"{n:06d}" for n in range(1000)) if not totp.verify(c, valid_window=1))


def test_second_step_guesses_are_limited_per_account(account):
    client = TestClient(app)
    wrong = _wrong_code(account.totp)
    for _ in range(5):
        response = client.post("/auth/login", json={"pre_auth_token": account.pre_auth, "totp_code": wrong})
        assert response.status_code == 401, response.text
    # Even the right code is refused once the account's guesses are used up.
    response = client.post("/auth/login", json={"pre_auth_token": account.pre_auth,
                                                "totp_code": account.totp.now()})
    assert response.status_code == 429, response.text


def test_second_step_code_cannot_be_used_twice(account):
    client = TestClient(app)
    code = account.totp.now()
    first = client.post("/auth/login", json={"pre_auth_token": account.pre_auth, "totp_code": code})
    assert first.status_code == 200, first.text
    replay = client.post("/auth/login", json={"pre_auth_token": account.pre_auth, "totp_code": code})
    assert replay.status_code == 401, replay.text


def test_one_step_web_sign_in_code_cannot_be_used_twice(account, monkeypatch):
    from app.utils import rate_limiter
    monkeypatch.setattr(rate_limiter.login_email_limiter, "is_allowed", lambda _key: True)
    client = TestClient(app)
    code = account.totp.now()
    body = {"email": account.email, "password": PASSWORD, "totp_code": code}
    first = client.post("/auth/login", json=body)
    assert first.status_code == 200, first.text
    replay = client.post("/auth/login", json=body)
    assert replay.status_code == 401, replay.text


def test_a_fresh_correct_code_still_signs_in(account):
    """Control: the ordinary two-step sign-in keeps working."""
    client = TestClient(app)
    response = client.post("/auth/login", json={"pre_auth_token": account.pre_auth,
                                                "totp_code": account.totp.now()})
    assert response.status_code == 200, response.text
    assert response.json()["access_token"]
