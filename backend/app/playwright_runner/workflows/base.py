import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Optional

from app.playwright_runner.submit_guard import SubmitApprovalRequired, SubmitGuard

log = logging.getLogger(__name__)


class BaseWorkflow(ABC):
    name: str = ""
    requires_auth: bool = False
    # Set by PlaywrightRunner before run(); a workflow without a guard may
    # still not submit (the network layer blocks it).
    submit_guard: Optional[SubmitGuard] = None

    @abstractmethod
    async def run(self, page, params: dict) -> dict:
        """Execute the workflow against an already-navigated Playwright page."""

    async def login(self, page, username: str, password: str) -> bool:
        """Sign in with stored credentials; the only time a form may be sent."""
        if not (username and password):
            return False
        if not await page.query_selector("form"):
            return False
        user_field = await page.query_selector(
            "input[type='text'], input[type='email'], input[name*='user'], input[name*='login']"
        )
        pass_field = await page.query_selector("input[type='password']")
        if not (user_field and pass_field):
            return False
        await user_field.fill(username)
        await pass_field.fill(password)
        guard = self.submit_guard or SubmitGuard()

        def left_login_page(frame) -> None:
            if frame == page.main_frame:
                guard.login_page_left()

        async with guard.login_phase():
            page.on("framenavigated", left_login_page)
            try:
                await page.keyboard.press("Enter")
                await self._wait_for_sign_in(page)
            finally:
                page.remove_listener("framenavigated", left_login_page)
        return True

    async def _wait_for_sign_in(self, page) -> None:
        """Keep the sign-in window open until the form has been sent and answered.

        The page is still "quiet" right after Enter, so waiting for quiet alone
        would close the window before the form leaves the browser. A refused
        password keeps the form on screen; stop waiting for that after a while.
        """
        for _ in range(20):
            await asyncio.sleep(0.5)
            try:
                if not await page.query_selector("input[type='password']:visible"):
                    break
            except Exception as exc:  # the page is changing; look again
                log.debug("Sign-in page is changing (%s)", type(exc).__name__)
        await self.settle(page)

    async def settle(self, page) -> None:
        """Wait for the page to go quiet; some portals never do, so stop after a while."""
        try:
            await page.wait_for_load_state("networkidle", timeout=15_000)
        except Exception as exc:
            if "TimeoutError" not in type(exc).__name__:
                raise

    def request_submit(self, description: str, details: Optional[dict] = None):
        """Stop before submitting a business form; a human must approve it."""
        raise SubmitApprovalRequired(self.name, description, details)
