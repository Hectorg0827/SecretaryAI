"""Regression tests for company briefing settings validation and v1 deferred-table guards."""
import os
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException, UploadFile

os.environ.setdefault("SECRET_KEY", "test-secret-key-32-chars-long!!x")
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
os.environ.setdefault("SUPABASE_ANON_KEY", "test-anon-key")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-anthropic-key")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")


class TestBriefingSettingsValidation:
    def test_accepts_valid_and_empty_alert_email(self):
        from app.api.settings import CompanySettings

        s1 = CompanySettings(alert_email="  owner@lionbi.app  ", morning_briefing_enabled=True)
        assert s1.alert_email == "owner@lionbi.app"
        assert s1.morning_briefing_enabled is True

        s2 = CompanySettings(alert_email="   ")
        assert s2.alert_email == ""

    def test_rejects_malformed_alert_email(self):
        from pydantic import ValidationError
        from app.api.settings import CompanySettings

        with pytest.raises(ValidationError):
            CompanySettings(alert_email="not-an-email")

    @pytest.mark.asyncio
    async def test_update_settings_persists_briefing_fields(self):
        from app.api.settings import CompanySettings, update_settings

        db = MagicMock()
        body = CompanySettings(
            alert_email="owner@lionbi.app",
            morning_briefing_enabled=True,
            preferred_language="English",
        )
        res = await update_settings(body=body, user={"company_id": "co-1", "role": "owner"}, db=db)
        assert res["status"] == "updated"
        assert res["settings"]["alert_email"] == "owner@lionbi.app"
        db.table.assert_called_with("companies")


class TestV1DeferredTableGuards:
    @pytest.mark.asyncio
    async def test_inbox_mark_health_read_does_not_query_missing_accounts_column(self):
        from app.api.inbox import mark_inbox_item_read

        mock_db = MagicMock()
        with patch("supabase.create_client", return_value=mock_db):
            res = await mark_inbox_item_read("health:acc-1", user={"company_id": "co-1", "role": "owner"})
        assert res == {"ok": True}
        mock_db.table.assert_not_called()

    @pytest.mark.asyncio
    async def test_upload_report_returns_503_when_uploaded_reports_table_missing(self):
        from app.api.agent import upload_report

        db = MagicMock()
        db.table.return_value.insert.return_value.execute.side_effect = RuntimeError("PGRST205: table not found")
        upload = UploadFile(filename="sales.csv", file=BytesIO(b"sku,qty\nA,1\n"), headers={"content-type": "text/csv"})

        with pytest.raises(HTTPException) as exc_info:
            await upload_report(file=upload, user={"company_id": "co-1", "role": "owner"}, db=db)
        assert exc_info.value.status_code == 503
