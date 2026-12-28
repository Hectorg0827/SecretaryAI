from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from tasks import staging_lola_assignments as job
from tasks import staging_snapshot_job as pilot


def settings():
    return SimpleNamespace(
        secretaryai_deployment_env="staging", secretaryai_expected_supabase_project_ref=pilot.STAGING_SUPABASE_REF,
        supabase_url=f"https://{pilot.STAGING_SUPABASE_REF}.supabase.co", intuit_environment="sandbox",
        computer_use_enabled=False, secretaryai_push_delivery_enabled=False,
        secretaryai_email_delivery_mode="disabled", secretaryai_live_email_delivery_approved=False,
        secretaryai_staging_email_pilot_enabled=False, secretaryai_invite_delivery_enabled=False,
    )


ENV = dict(RAILWAY_PROJECT_ID=pilot.STAGING_PROJECT_ID, RAILWAY_ENVIRONMENT_ID=pilot.STAGING_ENVIRONMENT_ID,
           RAILWAY_ENVIRONMENT_NAME="staging", SECRETARYAI_READONLY_REFRESH_COMPANY_ID=pilot.STAGING_COMPANY_ID,
           LOLA_STAGING_ASSIGNMENTS="enabled")


@pytest.mark.parametrize("change", [
    {"supabase_url": "https://other.invalid"}, {"intuit_environment":"production"},
    {"secretaryai_email_delivery_mode":"live"}, {"secretaryai_deployment_env":"production"}])
def test_wrong_environment_never_starts(change):
    cfg = settings()
    vars(cfg).update(change)
    with patch.object(job, "task_lock") as lock, pytest.raises(RuntimeError):
        job.run_once(settings=cfg, environ=ENV)
    lock.assert_not_called()


def test_sandbox_sweep_uses_only_one_approved_company():
    db = Mock()
    row = dict(id=pilot.STAGING_COMPANY_ID, qb_type="online", google_access_token="unused")
    query = db.table.return_value.select.return_value
    query.eq.return_value = query
    query.limit.return_value.execute.return_value.data = [row]
    sweep = AsyncMock(return_value=3)
    with patch.object(job, "task_lock", return_value=nullcontext(True)), patch.object(job, "get_supabase", return_value=db), \
            patch.object(job, "companies_with_access", return_value=[row]), patch.object(job, "run_due", sweep):
        assert job.run_once(settings=settings(), environ=ENV) == "checked=3"
        sweep.assert_awaited_once_with(db, dict(id=row["id"], qb_type="online", _qbo_only=True), job.build_adapter)
        with pytest.raises(RuntimeError):
            job.run_once(settings=settings(), environ=dict(ENV, LOLA_STAGING_ASSIGNMENTS="off"))
