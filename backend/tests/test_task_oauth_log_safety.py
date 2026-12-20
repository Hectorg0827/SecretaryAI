"""Background token-refresh failures must never write provider messages to logs.

Provider (Intuit / Google) exception text can contain tokens and
credential-bearing URLs. Adapted from the security fix in #121
(fix/pass5-staging-snapshot-diagnostics-20261112), which was left out of the
consolidation merge (#235).
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from tasks.base import _refresh_qbo_if_needed, build_adapter

PROVIDER_CANARY = "https://oauth.example/token?refresh_token=SECRET_PROVIDER_CANARY"


def test_failed_google_refresh_never_logs_provider_exception(caplog):
    company = {
        "id": "company-1",
        "google_access_token": "FAKE_ACCESS_CIPHERTEXT",
        "google_refresh_token": "FAKE_REFRESH_CIPHERTEXT",
    }
    with patch("app.utils.encryption.decrypt", side_effect=lambda value, key: value), \
         patch("app.auth.oauth.refresh_google_token_if_needed",
               side_effect=RuntimeError(PROVIDER_CANARY)), \
         patch("tasks.base.UnifiedDataAdapter", side_effect=lambda config: config):
        adapter_config = build_adapter(company)
    # The task keeps the existing credentials and carries on.
    assert adapter_config["gmail_credentials"]["refresh_token"] == "FAKE_REFRESH_CIPHERTEXT"
    assert "Google token refresh failed in task (RuntimeError)" in caplog.text
    assert "SECRET_PROVIDER_CANARY" not in caplog.text
    assert "oauth.example" not in caplog.text


def test_failed_qbo_refresh_never_logs_provider_exception(caplog):
    company = {
        "id": "company-1",
        "qbo_token_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
    }
    cfg = {"qbo_refresh_token": "SECRET_REFRESH_CANARY"}
    with patch("app.utils.qbo_refresh_coordination.refresh_qbo_task", side_effect=RuntimeError(PROVIDER_CANARY)):
        with pytest.raises(RuntimeError, match="QBO proactive token refresh failed"):
            _refresh_qbo_if_needed(company, cfg, object())
    assert "QBO token refresh failed" in caplog.text
    for secret in ("SECRET_PROVIDER_CANARY", "oauth.example", "SECRET_REFRESH_CANARY"):
        assert secret not in caplog.text
