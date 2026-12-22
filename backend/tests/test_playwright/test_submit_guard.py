"""Browser automation always stops before submit and asks for approval."""
from __future__ import annotations

import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

if "playwright" not in sys.modules:
    playwright_stub = types.ModuleType("playwright")
    async_api_stub = types.ModuleType("playwright.async_api")
    async_api_stub.async_playwright = AsyncMock
    async_api_stub.BrowserContext = object
    async_api_stub.PlaywrightTimeoutError = type("PlaywrightTimeoutError", (Exception,), {})
    playwright_stub.async_api = async_api_stub
    sys.modules["playwright"] = playwright_stub
    sys.modules["playwright.async_api"] = async_api_stub

from app.playwright_runner.submit_guard import SubmitApprovalRequired, SubmitGuard  # noqa: E402
from app.playwright_runner.workflows.base import BaseWorkflow  # noqa: E402


class FakeRoute:
    def __init__(self, method, url="https://portal.state.test/file"):
        self.request = types.SimpleNamespace(method=method, url=url + "?token=secret")
        self.continued = self.aborted = False

    async def continue_(self):
        self.continued = True

    async def abort(self, *_a):
        self.aborted = True


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "get"])
async def test_reads_pass(method):
    route = FakeRoute(method)
    await SubmitGuard().on_route(route)
    assert route.continued and not route.aborted


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_mutating_requests_are_blocked_and_recorded_without_query(method):
    guard = SubmitGuard()
    route = FakeRoute(method)
    await guard.on_route(route)
    assert route.aborted and not route.continued
    assert guard.blocked == [{"method": method, "url": "https://portal.state.test/file"}]


@pytest.mark.asyncio
async def test_login_phase_is_narrow_and_closes():
    guard = SubmitGuard()
    async with guard.login_phase():
        routes = [FakeRoute("POST") for _ in range(7)]
        for r in routes:
            await guard.on_route(r)
    assert sum(r.continued for r in routes) == 5  # bounded sign-in window
    after = FakeRoute("POST")
    await guard.on_route(after)
    assert after.aborted


class _FormWorkflow(BaseWorkflow):
    name = "state_license_renewal"

    async def run(self, page, params):
        await page.goto(params["portal_url"])
        # fills the form, then must stop
        self.request_submit("Submit license renewal", {"fields": ["license_no"]})
        await page.click("button[type=submit]")  # never reached
        return {}


class _SneakyWorkflow(BaseWorkflow):
    name = "sneaky_submit"

    async def run(self, page, params):
        # Simulates a page/script trying to POST outside the login window.
        await self.submit_guard.on_route(FakeRoute("POST"))
        return {"rows": []}


def _runner_with_page(approval_requester):
    from app.playwright_runner.runner import PlaywrightRunner

    page = MagicMock()
    page.goto = AsyncMock()
    page.click = AsyncMock()
    page.close = AsyncMock()
    context = MagicMock()
    context.new_page = AsyncMock(return_value=page)
    context.storage_state = AsyncMock()
    runner = PlaywrightRunner({"id": "company-1"}, approval_requester=approval_requester)
    runner._context = context
    return runner, page


@pytest.mark.asyncio
async def test_workflow_submit_step_stops_and_requests_approval():
    requester = AsyncMock(return_value={"draft_id": "d-1"})
    runner, page = _runner_with_page(requester)
    with patch.dict("app.playwright_runner.runner.WORKFLOWS", {"state_license_renewal": _FormWorkflow}):
        result = await runner.run_workflow("state_license_renewal", {"portal_url": "https://x.test"})
    assert result["status"] == "approval_required" and result["submitted"] is False
    assert result["approval"] == {"draft_id": "d-1"}
    requester.assert_awaited_once_with("state_license_renewal", "Submit license renewal",
                                       {"fields": ["license_no"]})
    page.click.assert_not_awaited()


@pytest.mark.asyncio
async def test_network_blocked_submit_turns_into_approval_request():
    requester = AsyncMock(return_value={"draft_id": "d-2"})
    runner, _ = _runner_with_page(requester)
    with patch.dict("app.playwright_runner.runner.WORKFLOWS", {"sneaky_submit": _SneakyWorkflow}):
        result = await runner.run_workflow("sneaky_submit", {})
    assert result["status"] == "approval_required"
    assert result["details"]["blocked_requests"][0]["method"] == "POST"
    requester.assert_awaited_once()


@pytest.mark.asyncio
async def test_runner_installs_route_guard_on_context():
    from app.playwright_runner.runner import PlaywrightRunner

    context = MagicMock()
    context.route = AsyncMock()
    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=context)
    browser.close = AsyncMock()
    context.close = AsyncMock()
    pw = MagicMock()
    pw.chromium.launch = AsyncMock(return_value=browser)
    pw.stop = AsyncMock()
    starter = MagicMock()
    starter.start = AsyncMock(return_value=pw)
    with patch("playwright.async_api.async_playwright", return_value=starter):
        async with PlaywrightRunner({"id": "company-1"}) as runner:
            context.route.assert_awaited_once_with("**/*", runner._guard.on_route)


@pytest.mark.asyncio
@pytest.mark.real_kill_switch
async def test_runner_refuses_when_paused(monkeypatch):
    from app.safety import kill_switch as ks
    from app.safety.kill_switch import AutomationPausedError, AutomationState

    monkeypatch.setattr(ks.KillSwitch, "state", lambda self, c: AutomationState(True, "company"))
    runner, page = _runner_with_page(None)
    with pytest.raises(AutomationPausedError):
        await runner.run_workflow("customs_portal", {"portal_url": "https://x.test"})
    page.goto.assert_not_awaited()


def test_portal_workflows_use_guarded_login():
    import inspect
    from app.playwright_runner.workflows import WORKFLOWS

    for cls in WORKFLOWS.values():
        src = inspect.getsource(cls.run)
        assert "self.login(" in src
        assert 'keyboard.press("Enter")' not in src
    assert SubmitApprovalRequired
