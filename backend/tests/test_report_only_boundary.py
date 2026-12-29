from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.middleware.report_only_boundary import ReportOnlyBoundaryMiddleware, report_only_allowed


@pytest.mark.parametrize("method,path", [
    ("GET","/api/insights/sales-report"), ("GET","/api/dashboard/summary"),
    ("GET","/api/leadership/goals"), ("GET","/api/finance/workspace"),
    ("POST","/api/chat/message"), ("GET","/api/chat/history/test"),
    ("GET","/api/inventory"), ("GET","/api/accounts"), ("GET","/api/feed"),
    ("GET","/api/report-studio/unknown"), ("POST","/api/report-studio/grants"),
    ("GET","/api/report-studio//overview"), ("POST","/api/safety/automation/resume"),
    ("GET","/api/report-studio/saved/abc"),
])
def test_report_only_mode_denies_unmigrated_and_unknown_api(method,path):
    assert not report_only_allowed(method,path)


def test_report_only_mode_exact_routes_and_pause():
    assert report_only_allowed("GET","/api/report-studio/overview")
    assert report_only_allowed("POST","/api/report-studio/export")
    assert report_only_allowed("PUT","/api/report-studio/saved/12345678-1234-1234-1234-123456789abc")
    assert report_only_allowed("POST","/api/safety/automation/pause")
    assert report_only_allowed("POST","/auth/login")
    assert not report_only_allowed("DELETE","/api/report-studio/overview")


def test_middleware_denial_does_not_run_legacy_handler():
    app = FastAPI()
    app.add_middleware(ReportOnlyBoundaryMiddleware,enabled=True)
    calls = []
    @app.get("/api/insights/raw")
    def unscoped():
        calls.append(1)
        return {"raw":"restricted"}
    @app.get("/api/report-studio/overview")
    def scoped():
        return {"ok":True}
    with TestClient(app) as client:
        result=client.get("/api/insights/raw")
        assert result.status_code==403 and result.headers["cache-control"]=="no-store"
        assert not calls
        assert client.get("/api/report-studio/overview").status_code==200


PILOT = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


def test_cutover_company_configuration_is_exact_and_fail_closed():
    from types import SimpleNamespace
    from app.reporting.cutover import parse_company_ids, reporting_only
    assert parse_company_ids(f"{PILOT}, {OTHER}") == {PILOT,OTHER}
    for invalid in ("*",PILOT+","+PILOT,PILOT+",",PILOT.upper().replace("1","A")):
        with pytest.raises(ValueError):
            parse_company_ids(invalid)
    settings=SimpleNamespace(secretaryai_report_only_acceptance_enabled=False,secretaryai_report_cutover_company_ids=PILOT)
    assert reporting_only(settings,PILOT)
    assert not reporting_only(settings,OTHER)
    assert not reporting_only(settings,None)


@pytest.mark.parametrize("method,path", [
    ("GET","/api/dashboard"),("GET","/api/insights/sales-report"),("GET","/api/finance/workspace"),
    ("GET","/api/inventory"),("GET","/api/accounts"),("GET","/api/workspace/knowledge"),
    ("POST","/api/chat/message"),("GET","/api/chat/history/test"),("POST","/api/agent/execute"),
    ("GET","/api/briefing"),("GET","/api/actions"),("GET","/api/feed"),("POST","/api/workflows/run"),
    ("GET","/api/report-studio/grants"),("POST","/api/report-studio/grants"),
    ("GET","/api/report-studio//overview"),("POST","/api/safety/automation/resume"),
    ("POST","/auth/invite"),("GET","/webhooks/unknown"),("GET","/api/admin"),
])
def test_pilot_denies_all_unmigrated_paths(method,path):
    from app.middleware.report_only_boundary import tenant_report_allowed
    assert not tenant_report_allowed(method,path)


def test_pilot_allows_only_reviewed_scoped_reports_and_profile():
    from app.middleware.report_only_boundary import tenant_report_allowed
    for method,path in [("GET","/api/report-studio/catalog"),("GET","/api/report-studio/overview"),
                        ("POST","/api/report-studio/export"),("POST","/api/report-studio/preview"),
                        ("GET","/api/report-studio/saved"),("POST","/api/report-studio/saved"),
                        ("PUT","/api/report-studio/saved/12345678-1234-1234-1234-123456789abc"),
                        ("GET","/auth/me"),("POST","/auth/logout"),
                        ("POST","/api/safety/automation/pause")]:
        assert tenant_report_allowed(method,path)
    assert not tenant_report_allowed("GET","/api/report-studio/export")
    assert not tenant_report_allowed("GET","/api/report-studio/saved/abc")


def test_normal_app_tenant_cutover_prevents_handler_for_pilot_only(monkeypatch):
    from app.middleware import report_only_boundary as boundary
    def decode(token):
        return {"company_id":PILOT if token=="pilot" else OTHER,"sub":"user","role":"owner","scope":"access"}
    monkeypatch.setattr(boundary,"decode_access_token",decode)
    app=FastAPI()
    app.add_middleware(boundary.ReportOnlyBoundaryMiddleware,company_ids=PILOT)
    calls=[]
    @app.get("/api/insights/raw")
    def legacy():
        calls.append("legacy")
        return {"raw":"data"}
    @app.post("/api/chat/message")
    def chat():
        calls.append("chat")
        return {"raw":"data"}
    @app.get("/api/report-studio/overview")
    def scoped():
        calls.append("scoped")
        return {"ok":True}
    with TestClient(app) as client:
        headers={"Authorization":"Bearer pilot"}
        assert client.get("/api/insights/raw",headers=headers).status_code==403
        assert client.post("/api/chat/message",headers=headers).status_code==403
        assert not calls
        assert client.get("/api/report-studio/overview",headers=headers).status_code==200
        assert client.get("/api/insights/raw",headers={"Authorization":"Bearer other"}).status_code==200
        assert calls==["scoped","legacy"]


def test_cutover_settings_refuse_production_shared_and_delivery():
    from app.config import Settings
    from pydantic import ValidationError
    base = dict(secret_key="s"*48,supabase_url="https://aaaaaaaaaaaaaaaaaaaa.supabase.co",
        supabase_anon_key="test",supabase_service_role_key="test",
        database_url="postgresql://test@db.aaaaaaaaaaaaaaaaaaaa.supabase.co:5432/postgres",
        anthropic_api_key="test",intuit_environment="sandbox",secretaryai_deployment_env="staging",
        secretaryai_expected_supabase_project_ref="aaaaaaaaaaaaaaaaaaaa",
        secretaryai_report_cutover_company_ids=PILOT,billing_enabled=False,
        secretaryai_report_only_acceptance_enabled=False,secretaryai_push_delivery_enabled=False,
        secretaryai_invite_delivery_enabled=False,secretaryai_email_delivery_mode="disabled",
        secretaryai_live_email_delivery_approved=False,secretaryai_staging_email_pilot_enabled=False,
        secretaryai_restricted_registrar_enabled=False,secretaryai_ar_payment_preview_enabled=False,
        secretaryai_enforce_runtime_db_role_audit=False)
    assert Settings(**base).secretaryai_report_cutover_company_ids == PILOT
    for patch in (
        {"secretaryai_deployment_env":"production"},
        {"secretaryai_report_cutover_company_ids":"*"},
        {"secretaryai_expected_supabase_project_ref":"xerktvdgjvjozvckjyfp",
         "supabase_url":"https://xerktvdgjvjozvckjyfp.supabase.co",
         "database_url":"postgresql://test@db.xerktvdgjvjozvckjyfp.supabase.co:5432/postgres"},
        {"secretaryai_push_delivery_enabled":True},
        {"secretaryai_email_delivery_mode":"live"},
    ):
        with pytest.raises(ValidationError,match="Report-only acceptance|Report tenant cutover|REPORT_CUTOVER_COMPANY_IDS"):
            Settings(**{**base,**patch})


def test_department_boundaries_only_open_verified_reports_for_pilot(monkeypatch):
    from types import SimpleNamespace
    from app.middleware import department_role_boundary as dept, finance_role_boundary as finance
    from app.middleware import report_only_boundary as report
    settings=SimpleNamespace(secretaryai_report_cutover_company_ids=PILOT,secretaryai_report_only_acceptance_enabled=False)
    def decode(token):
        pilot,role = token.split(":")
        return {"company_id":PILOT if pilot=="pilot" else OTHER,"role":role,"scope":"access","sub":"u"}
    for mod in (dept,finance,report):
        monkeypatch.setattr(mod,"decode_access_token",decode)
    for mod in (dept,finance):
        monkeypatch.setattr(mod,"get_settings",lambda:settings)
    app=FastAPI()
    app.add_middleware(report.ReportOnlyBoundaryMiddleware,company_ids=PILOT)
    app.add_middleware(dept.DepartmentRoleBoundaryMiddleware)
    app.add_middleware(finance.FinanceRoleBoundaryMiddleware)
    @app.get("/api/report-studio/catalog")
    def catalog():
        return {"ok":True}  # Real route still verifies actual dataset grants.
    @app.get("/api/finance/workspace")
    def legacy():
        return {"legacy":True}
    with TestClient(app) as client:
        for role in ("warehouse","ar_specialist"):
            assert client.get("/api/report-studio/catalog",headers={"Authorization":f"Bearer pilot:{role}"}).status_code==200
            assert client.get("/api/report-studio/catalog",headers={"Authorization":f"Bearer other:{role}"}).status_code==403
            assert client.get("/api/finance/workspace",headers={"Authorization":f"Bearer pilot:{role}"}).status_code==403
