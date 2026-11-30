"""Regression tests for v1 off-by-default module switches (Action Plan Step 1.6).

Verifies that Logistics, Compliance, and Computer-Use are ALL disabled by
default in Settings when environment overrides are absent, and that both HTTP
router guards and Lola chat context helpers fail closed (403) when disabled.
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.config import Settings
from app.middleware.module_guard import require_module_enabled

REQUIRED_ENV = {
    "SECRET_KEY": "x" * 64,
    "SUPABASE_URL": "https://x.supabase.co",
    "SUPABASE_ANON_KEY": "anon",
    "SUPABASE_SERVICE_ROLE_KEY": "service",
    "DATABASE_URL": "postgresql://u:p@h:5432/d",
    "ANTHROPIC_API_KEY": "sk-ant-test",
    "BILLING_ENABLED": "false",
}


def test_v1_non_launch_modules_default_to_off():
    with patch.dict(os.environ, REQUIRED_ENV, clear=True):
        cfg = Settings(_env_file=None)
    assert cfg.logistics_enabled is False
    assert cfg.compliance_enabled is False
    assert cfg.computer_use_enabled is False


@pytest.mark.parametrize(
    "attr,label",
    [
        ("logistics_enabled", "Logistics"),
        ("compliance_enabled", "Compliance"),
        ("computer_use_enabled", "Computer Use"),
    ],
)
def test_require_module_enabled_blocks_when_false_and_allows_when_true(attr: str, label: str):
    probe_app = FastAPI()

    @probe_app.get(
        "/probe",
        dependencies=[Depends(require_module_enabled(attr, label))],
    )
    def _probe():
        return {"ok": True}

    client = TestClient(probe_app)

    disabled_cfg = SimpleNamespace(**{attr: False})
    with patch("app.middleware.module_guard.get_settings", return_value=disabled_cfg):
        denied = client.get("/probe")
    assert denied.status_code == 403
    assert f"{label} is disabled on this server" in denied.json()["detail"]

    enabled_cfg = SimpleNamespace(**{attr: True})
    with patch("app.middleware.module_guard.get_settings", return_value=enabled_cfg):
        allowed = client.get("/probe")
    assert allowed.status_code == 200
    assert allowed.json() == {"ok": True}


@pytest.mark.asyncio
async def test_lola_chat_compliance_and_logistics_helpers_respect_module_switches():
    from app.api.chat import _verified_compliance_context, _verified_logistics_chat_context

    disabled = SimpleNamespace(compliance_enabled=False, logistics_enabled=False)
    owner = {"sub": "u-1", "company_id": "co-1", "role": "owner"}

    with patch("app.config.get_settings", return_value=disabled):
        with pytest.raises(HTTPException) as comp_err:
            await _verified_compliance_context(owner, object())
        assert comp_err.value.status_code == 403
        assert "Compliance is disabled" in comp_err.value.detail

        with pytest.raises(HTTPException) as log_err:
            _verified_logistics_chat_context(owner, object(), "Where is SHP-1?")
        assert log_err.value.status_code == 403
        assert "Logistics is disabled" in log_err.value.detail
