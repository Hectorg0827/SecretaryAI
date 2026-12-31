"""Tests for GET /api/settings/onboarding guided setup readiness & desktop links."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.api.settings import DESKTOP_RELEASE_DOWNLOADS, get_onboarding_status


def _mock_db(*, company_row: dict, users_rows: list[dict], compliance_counts: dict[str, int]):
    db = MagicMock()

    def table_router(name: str):
        tbl = MagicMock()
        if name == "companies":
            tbl.select.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(
                data=[company_row]
            )
        elif name == "users":
            tbl.select.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(
                data=users_rows
            )
        elif name in compliance_counts:
            cnt = compliance_counts[name]
            tbl.select.return_value.eq.return_value.limit.return_value.execute.return_value = SimpleNamespace(
                data=[{"id": "1"}] if cnt > 0 else [],
                count=cnt,
            )
        return tbl

    db.table.side_effect = table_router
    return db


@pytest.mark.asyncio
async def test_fresh_company_onboarding_returns_plain_english_steps_and_downloads():
    db = _mock_db(
        company_row={
            "qb_type": None,
            "qb_connection_status": "disconnected",
            "qbo_realm_id": None,
            "conductor_end_user_id": None,
            "alert_email": None,
            "morning_briefing_enabled": True,
            "preferred_language": "English",
        },
        users_rows=[{"id": "u-owner", "email": "owner@distributor.com", "is_active": True}],
        compliance_counts={
            "compliance_federal_permits": 0,
            "compliance_licenses": 0,
            "compliance_products": 0,
        },
    )
    cfg = SimpleNamespace(compliance_enabled=True)
    with patch("app.api.settings.get_settings", return_value=cfg):
        res = await get_onboarding_status(
            user={"sub": "u-owner", "company_id": "co-1", "role": "owner"},
            db=db,
        )

    assert res["completed_steps"] == 0
    assert res["total_steps"] == 4
    assert res["is_complete"] is False
    assert res["owner_email"] == "owner@distributor.com"
    assert [s["id"] for s in res["steps"]] == ["accounting", "briefing", "compliance", "team"]
    assert res["desktop_downloads"] == DESKTOP_RELEASE_DOWNLOADS
    assert res["desktop_downloads"]["windows_exe"].endswith("SecretaryAI_1.0.6_x64-setup.exe")
    assert res["desktop_downloads"]["mac_apple_silicon_dmg"].endswith("SecretaryAI_1.0.6_aarch64.dmg")


@pytest.mark.asyncio
async def test_fully_configured_company_reports_complete_and_omits_compliance_when_disabled():
    db = _mock_db(
        company_row={
            "qb_type": "online",
            "qb_connection_status": "connected",
            "qbo_realm_id": "realm-123",
            "conductor_end_user_id": None,
            "alert_email": "alerts@distributor.com",
            "morning_briefing_enabled": True,
            "preferred_language": "Spanish",
            "google_access_token": "enc-tok",
        },
        users_rows=[
            {"id": "u-owner", "email": "owner@distributor.com", "is_active": True},
            {"id": "u-mgr", "email": "mgr@distributor.com", "is_active": True},
        ],
        compliance_counts={},
    )
    cfg = SimpleNamespace(compliance_enabled=False)
    with patch("app.api.settings.get_settings", return_value=cfg):
        res = await get_onboarding_status(
            user={"sub": "u-owner", "company_id": "co-1", "role": "owner"},
            db=db,
        )

    assert res["total_steps"] == 3
    assert res["completed_steps"] == 3
    assert res["is_complete"] is True
    assert res["preferred_language"] == "Spanish"
    assert all(s["completed"] is True for s in res["steps"])
