"""Background jobs must never write provider exception text to logs.

Provider adapters (QuickBooks Online, Google, Microsoft Graph, Supabase) can
raise exceptions whose message holds a credential-bearing URL, a token, a
response body or customer data. Each test makes a job fail with a canary token
URL and checks two things: the failure is still logged with the company id and
the exception's class name, and the canary never reaches the logs.

Same pattern as tests/test_task_oauth_log_safety.py (PR #236). The source scan
in tests/test_task_log_safety_guard.py stops the pattern from coming back.
"""
import importlib
import logging
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

PROVIDER_CANARY = "https://oauth.example/token?refresh_token=SECRET_PROVIDER_CANARY"
COMPANY = {"id": "company-1", "name": "Synthetic Co"}


def assert_canary_absent(text: str) -> None:
    assert "SECRET_PROVIDER_CANARY" not in text
    assert "oauth.example" not in text


@contextmanager
def no_lock(*_args, **_kwargs):
    yield True


class FailingAdapter:
    """Every provider read raises an exception that carries the canary."""

    def set_db(self, db):
        self.db = db

    def __getattr__(self, name):
        if name.startswith("get_"):
            return AsyncMock(side_effect=RuntimeError(PROVIDER_CANARY))
        raise AttributeError(name)


@contextmanager
def offline_task(module, *, company=None, **replacements):
    """Run a task module with no Redis lock, no Supabase and one company."""
    with ExitStack() as stack:
        if hasattr(module, "task_lock"):
            stack.enter_context(patch.object(module, "task_lock", no_lock))
        stack.enter_context(patch.object(module, "get_supabase", return_value=MagicMock()))
        stack.enter_context(patch.object(
            module, "get_active_companies", return_value=[{**COMPANY, **(company or {})}]))
        for name, value in replacements.items():
            stack.enter_context(patch.object(module, name, value))
        # Some tasks import store_snapshot inside the task body.
        stack.enter_context(patch("app.scheduler.dashboard_snapshot.store_snapshot"))
        yield


# ── Provider-facing tasks ─────────────────────────────────────────────────────

# Building the adapter decrypts tokens and can refresh OAuth grants.
ADAPTER_SETUP_FAILURES = [
    ("tasks.overnight", "run_overnight_scan_all_companies",
     "Overnight scan failed for company-1: RuntimeError"),
    ("tasks.morning_briefing", "send_morning_briefing_all",
     "Morning briefing failed for company-1: RuntimeError"),
    ("tasks.sync_check", "run_sync_check_all",
     "Sync check failed for company-1: RuntimeError"),
    ("tasks.inventory_alerts", "check_all",
     "Inventory alert check failed for company-1: RuntimeError"),
    ("tasks.account_health", "refresh_all",
     "Account health refresh failed for company-1: RuntimeError"),
    ("tasks.proactive_insights", "generate_all",
     "Proactive insights failed for company-1: RuntimeError"),
]

ADAPTER_READ_FAILURES = [
    ("tasks.overnight", "run_overnight_scan_all_companies",
     "Overnight scan failed for company-1: RuntimeError"),
    # The dashboard snapshot wraps a failed read in its own exception.
    ("tasks.morning_briefing", "send_morning_briefing_all",
     "Morning briefing failed for company-1: SnapshotSourceUnavailable"),
    # These two schedulers catch the failed read themselves.
    ("tasks.sync_check", "run_sync_check_all",
     "Sync check: QB inventory fetch failed"),
    ("tasks.inventory_alerts", "check_all",
     "Inventory alert check: fetch failed: RuntimeError"),
    ("tasks.account_health", "refresh_all",
     "Account health refresh failed for company-1: RuntimeError"),
    ("tasks.proactive_insights", "generate_all",
     "Proactive insights failed for company-1: RuntimeError"),
]


@pytest.mark.parametrize(("module_name", "task_name", "failure_line"), ADAPTER_SETUP_FAILURES)
def test_adapter_setup_failure_logs_class_name_only(caplog, module_name, task_name, failure_line):
    module = importlib.import_module(module_name)
    caplog.set_level(logging.DEBUG)
    with offline_task(module, build_adapter=MagicMock(side_effect=RuntimeError(PROVIDER_CANARY))):
        result = getattr(module, task_name).run()
    assert failure_line in caplog.text
    assert_canary_absent(caplog.text)
    assert_canary_absent(repr(result))  # Celery logs a task's return value


@pytest.mark.parametrize(("module_name", "task_name", "failure_line"), ADAPTER_READ_FAILURES)
def test_adapter_read_failure_logs_class_name_only(caplog, module_name, task_name, failure_line):
    module = importlib.import_module(module_name)
    caplog.set_level(logging.DEBUG)
    with offline_task(module, build_adapter=MagicMock(return_value=FailingAdapter())):
        result = getattr(module, task_name).run()
    assert failure_line in caplog.text
    assert_canary_absent(caplog.text)
    assert_canary_absent(repr(result))


def test_worker_success_log_shows_class_name_not_provider_text(caplog):
    """The worker runs with --loglevel=info, and Celery logs every task's
    return value: "Task ... succeeded in ...: <result>"."""
    import tasks.overnight as module

    caplog.set_level(logging.DEBUG)
    with offline_task(module, build_adapter=MagicMock(side_effect=RuntimeError(PROVIDER_CANARY))):
        outcome = module.run_overnight_scan_all_companies.apply()
    assert outcome.get() == [{"company_id": "company-1", "ok": False, "error": "RuntimeError"}]
    assert "succeeded in" in caplog.text
    assert_canary_absent(caplog.text)


# ── Tasks whose results report a per-company failure ──────────────────────────

RESULT_FAILURES = [
    ("tasks.cu_worker", "process_pending_jobs",
     "tasks.cu_worker._process_one_job", AsyncMock,
     {"features": {"computer_use_enabled": True}},
     "CU worker: company company-1 failed: RuntimeError"),
    ("tasks.ingestion_scheduler", "run",
     "tasks.ingestion_scheduler._process_company", AsyncMock,
     {"watched_folders": ["/synthetic/folder"]},
     "Ingestion scheduler: company company-1 failed: RuntimeError"),
    ("tasks.file_ingestion", "ingest_watched_files_all",
     "app.file_ingestion.watcher.FileWatcher", MagicMock,
     {"watched_folders": ["/synthetic/folder"]},
     "File ingestion failed for company-1: RuntimeError"),
]


@pytest.mark.parametrize(
    ("module_name", "task_name", "failing_step", "mock_type", "company", "failure_line"),
    RESULT_FAILURES,
)
def test_task_result_names_the_exception_class(
    caplog, module_name, task_name, failing_step, mock_type, company, failure_line,
):
    module = importlib.import_module(module_name)
    caplog.set_level(logging.DEBUG)
    with offline_task(module, company=company), \
         patch(failing_step, mock_type(side_effect=RuntimeError(PROVIDER_CANARY))):
        result = getattr(module, task_name).run()
    assert result == [{"company_id": "company-1", "ok": False, "error": "RuntimeError"}]
    assert failure_line in caplog.text
    assert_canary_absent(caplog.text)


# ── Morning briefing delivery and storage ─────────────────────────────────────

def fake_ai(text="Synthetic briefing"):
    response = MagicMock()
    response.content = [MagicMock(text=text)]
    ai = AsyncMock()
    ai.messages.create.return_value = response
    return ai


@pytest.mark.asyncio
async def test_briefing_email_failure_logs_class_name_without_traceback(monkeypatch, caplog):
    import app.scheduler.morning_briefing as module

    monkeypatch.setenv("SECRETARYAI_DEPLOYMENT_ENV", "production")
    monkeypatch.setenv("SECRETARYAI_EMAIL_DELIVERY_MODE", "live")
    monkeypatch.setenv("SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED", "1")
    monkeypatch.setattr(module.settings, "sendgrid_api_key", "fake-test-key")
    sender = MagicMock()
    sender.send.side_effect = RuntimeError(PROVIDER_CANARY)
    caplog.set_level(logging.DEBUG)
    with patch.object(module.anthropic, "AsyncAnthropic", return_value=fake_ai()), \
         patch.object(module, "SendGridAPIClient", return_value=sender), \
         patch("app.api.deps.get_db", return_value=MagicMock()):
        await module.generate_morning_briefing(
            company_id="company-1", company_name="Synthetic Co",
            preferred_language="English", data_summary="synthetic",
            recipient_email="owner@example.test",
        )
    sender.send.assert_called_once()
    assert "Morning briefing provider call failed for company company-1: RuntimeError" in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    assert_canary_absent(caplog.text)


@pytest.mark.asyncio
async def test_briefing_storage_failure_logs_class_name_only(monkeypatch, caplog):
    import app.scheduler.morning_briefing as module

    monkeypatch.setenv("SECRETARYAI_DEPLOYMENT_ENV", "staging")  # no email attempt
    db = MagicMock()
    db.table.return_value.insert.return_value.execute.side_effect = RuntimeError(PROVIDER_CANARY)
    caplog.set_level(logging.DEBUG)
    with patch.object(module.anthropic, "AsyncAnthropic", return_value=fake_ai()), \
         patch("app.api.deps.get_db", return_value=db):
        text = await module.generate_morning_briefing(
            company_id="company-1", company_name="Synthetic Co",
            preferred_language="English", data_summary="synthetic",
            recipient_email="owner@example.test",
        )
    assert text == "Synthetic briefing"
    assert "Could not store morning briefing for company-1: RuntimeError" in caplog.text
    assert_canary_absent(caplog.text)


# ── Compliance alerts ─────────────────────────────────────────────────────────

def companies_db(*companies):
    db = MagicMock()
    db.table.return_value.select.return_value.execute.return_value = SimpleNamespace(data=list(companies))
    return db


def test_compliance_scan_failure_logs_class_name_only(caplog):
    from app.api import compliance as compliance_api
    import tasks.compliance_alerts as module

    caplog.set_level(logging.DEBUG)
    with patch.object(module, "task_lock", no_lock), \
         patch.object(module, "get_supabase", return_value=companies_db(COMPANY)), \
         patch.object(compliance_api, "_get_compliance_module",
                      side_effect=RuntimeError(PROVIDER_CANARY)):
        summary = module.check_all.run()
    assert summary["errors"] == 1
    assert "Compliance alert check failed for company-1: RuntimeError" in caplog.text
    assert "Compliance check incomplete for company-1: RuntimeError" in caplog.text
    assert_canary_absent(caplog.text)


def test_compliance_push_failure_logs_class_name_only(caplog):
    import app.scheduler.compliance_alert_check as scheduler
    import tasks.compliance_alerts as module

    scan = AsyncMock(return_value={"critical": 1, "warning": 0, "stored": True, "error": None})
    caplog.set_level(logging.DEBUG)
    with patch.object(module, "task_lock", no_lock), \
         patch.object(module, "get_supabase", return_value=companies_db(COMPANY)), \
         patch.object(scheduler, "check_compliance_alerts", scan), \
         patch.object(module, "_notify_compliance", AsyncMock(side_effect=RuntimeError(PROVIDER_CANARY))):
        summary = module.check_all.run()
    assert summary["processed"] == 1
    assert summary["notified"] == 0
    assert ("Push notification failed for compliance alerts (company company-1): RuntimeError"
            in caplog.text)
    assert_canary_absent(caplog.text)
