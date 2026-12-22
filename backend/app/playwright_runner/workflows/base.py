from abc import ABC, abstractmethod
from typing import Optional

from app.playwright_runner.submit_guard import SubmitApprovalRequired, SubmitGuard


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
        async with guard.login_phase():
            await page.keyboard.press("Enter")
            await page.wait_for_load_state("networkidle")
        return True

    def request_submit(self, description: str, details: Optional[dict] = None):
        """Stop before submitting a business form; a human must approve it."""
        raise SubmitApprovalRequired(self.name, description, details)
