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
