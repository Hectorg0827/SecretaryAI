import hashlib
import logging
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app.playwright_runner.submit_guard import SubmitApprovalRequired, SubmitGuard
from app.playwright_runner.public_only_proxy import start_public_only_proxy
from app.playwright_runner.workflows import WORKFLOWS

log = logging.getLogger(__name__)

STATE_DIR = Path(".playwright_state")


def _state_file(company_id: str) -> Path:
    # A digest is always a plain file name, whatever the ID contains.
    return STATE_DIR / f"{hashlib.sha256(company_id.encode()).hexdigest()}.json"


def forget_sign_in(company_id: str) -> None:
    """Drop the saved portal session on this server."""
    _state_file(str(company_id)).unlink(missing_ok=True)


class PlaywrightWorkflowError(Exception):
    def __init__(self, workflow_name: str, reason: str):
        self.workflow_name = workflow_name
        self.reason = reason
        super().__init__(f"Workflow '{workflow_name}' failed: {reason}")


class PlaywrightRunner:
    """Headless browser automation that always stops before a submit.

    Every request passes the SubmitGuard (only GET/HEAD/OPTIONS, plus a short
    sign-in window). When a workflow reaches a submit step, or the browser
    tries to send anything, the runner returns ``approval_required`` and asks
    ``approval_requester`` to queue a human approval. It never retries the
    submit itself.
    """

    def __init__(
        self,
        company_config: dict,
        approval_requester: Optional[Callable[[str, str, dict], Awaitable[Any]]] = None,
    ):
        self._config = company_config
        self._approval_requester = approval_requester
        self._guard = SubmitGuard()
        company_id = company_config.get("id", "default")
        STATE_DIR.mkdir(exist_ok=True)
        self._state_path = str(_state_file(str(company_id)))
        self._playwright = None
        self._proxy = None
        self._browser = None
        self._context: Optional[BrowserContext] = None

    async def __aenter__(self) -> "PlaywrightRunner":
        try:
            await self._start()
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def _start(self) -> None:
        from playwright.async_api import async_playwright

        self._proxy, proxy_url = await start_public_only_proxy()
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=True,
            proxy={"server": proxy_url},
            # Video-call traffic is the one kind that would go around the proxy.
            args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"],
        )

        storage_state = self._state_path if os.path.exists(self._state_path) else None
        self._context = await self._browser.new_context(
            storage_state=storage_state,
            viewport={"width": 1280, "height": 800},
        )
        # Network-level stop-before-submit, for every page in this context.
        await self._context.route("**/*", self._guard.on_route)

    async def __aexit__(self, *_):
        try:
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
            if self._playwright:
                await self._playwright.stop()
        finally:
            if self._proxy:
                self._proxy.close()

    async def run_workflow(self, workflow_name: str, params: dict) -> dict:
        workflow_cls = WORKFLOWS.get(workflow_name)
        if workflow_cls is None:
            raise PlaywrightWorkflowError(workflow_name, f"Unknown workflow '{workflow_name}'")

        from app.safety.kill_switch import ensure_automation_allowed
        ensure_automation_allowed(self._config.get("id"), f"browser:{workflow_name}")

        page = await self._context.new_page()
        page.set_default_timeout(30_000)
        try:
            workflow = workflow_cls()
            workflow.submit_guard = self._guard
            blocked_before = len(self._guard.blocked)
            try:
                result = await workflow.run(page, params)
            except SubmitApprovalRequired as stop:
                return await self._approval_required(workflow_name, stop.description, stop.details)
            await self.save_auth_state()
            blocked = self._guard.blocked[blocked_before:]
            if blocked:
                return await self._approval_required(
                    workflow_name, "The page tried to send a form", {"blocked_requests": blocked},
                    partial_result=result,
                )
            return result
        except Exception as exc:
            # Matched by name to avoid importing playwright at module level.
            if "TimeoutError" in type(exc).__name__:
                raise PlaywrightWorkflowError(workflow_name, f"Timeout: {exc}") from exc
            raise PlaywrightWorkflowError(workflow_name, str(exc)) from exc
        finally:
            await page.close()

    async def _approval_required(
        self, workflow_name: str, description: str, details: dict,
        partial_result: Optional[dict] = None,
    ) -> dict:
        approval = None
        if self._approval_requester is not None:
            approval = await self._approval_requester(workflow_name, description, details)
        out = {
            "status": "approval_required",
            "workflow": workflow_name,
            "description": description,
            "details": details,
            "approval": approval,
            "submitted": False,
        }
        if partial_result is not None:
            out["partial_result"] = partial_result
        return out

    async def capture_page(self, url: str, selector: str = None) -> str:
        page = await self._context.new_page()
        page.set_default_timeout(30_000)
        try:
            await page.goto(url, wait_until="networkidle")
            if selector:
                el = await page.query_selector(selector)
                return await el.inner_html() if el else ""
            return await page.content()
        finally:
            await page.close()

    async def extract_table(self, url: str, table_selector: str) -> list[dict]:
        page = await self._context.new_page()
        page.set_default_timeout(30_000)
        try:
            await page.goto(url, wait_until="networkidle")
            rows = await page.query_selector_all(f"{table_selector} tr")
            headers: list[str] = []
            result: list[dict] = []
            for i, row in enumerate(rows):
                cells = await row.query_selector_all("th, td")
                texts = [await c.inner_text() for c in cells]
                if i == 0:
                    headers = [t.strip() for t in texts]
                elif texts:
                    result.append(dict(zip(headers, [t.strip() for t in texts])))
            return result
        finally:
            await page.close()

    async def download_file(self, url: str, dest_path: str) -> str:
        page = await self._context.new_page()
        page.set_default_timeout(30_000)
        try:
            async with page.expect_download() as download_info:
                await page.goto(url)
            download = await download_info.value
            await download.save_as(dest_path)
            return dest_path
        finally:
            await page.close()

    async def save_auth_state(self) -> None:
        if self._context:
            await self._context.storage_state(path=self._state_path)


def approval_queue_requester(db, company_id: str):
    """Approval requester that queues a 'cu_submit_form' draft for a human."""
    async def _request(workflow_name: str, description: str, details: dict):
        from app.actions.approval_queue import ApprovalQueue

        draft_id = await ApprovalQueue(db).enqueue(
            company_id=company_id,
            action_type="cu_submit_form",
            content={"workflow": workflow_name, "description": description, "details": details},
            created_by="ai",
        )
        return {"draft_id": draft_id}
    return _request
