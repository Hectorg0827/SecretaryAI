"""Stop-before-submit guard for browser automation (state portals, broker and
supplier forms).

Two independent layers:

1. Network layer: every request from the automated browser goes through
   ``SubmitGuard.on_route``. Only GET/HEAD/OPTIONS pass. Any request that
   could submit or change something (POST/PUT/PATCH/DELETE…) is aborted and
   recorded — except inside an explicit ``login_phase()``, which workflows
   use only to sign in with stored credentials.
2. Workflow layer: a workflow that has filled a business form calls
   ``request_submit(...)``, which raises ``SubmitApprovalRequired``. It never
   clicks the submit button itself.

Either way the runner stops and asks a human for approval. Lola never
submits a portal form on her own.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_LOGIN_MAX_REQUESTS = 5


class SubmitApprovalRequired(Exception):
    """The workflow reached a submit step; a human must approve it."""

    def __init__(self, workflow: str, description: str, details: dict | None = None):
        self.workflow = workflow
        self.description = description
        self.details = details or {}
        super().__init__(f"Workflow '{workflow}' needs approval before submitting: {description}")


@dataclass
class SubmitGuard:
    blocked: list[dict] = field(default_factory=list)
    # Answers "may the browser contact this host?". None allows every host.
    host_allowed: Optional[Callable[[str], bool]] = None
    _hosts: dict[str, bool] = field(default_factory=dict)
    _login_depth: int = 0
    _login_requests: int = 0

    @contextlib.asynccontextmanager
    async def login_phase(self):
        """Allow the few mutating requests a sign-in form needs, then close again."""
        self._login_depth += 1
        self._login_requests = 0
        try:
            yield
        finally:
            self._login_depth -= 1

    def login_page_left(self) -> None:
        """The sign-in form was answered: nothing more may be sent in this window."""
        self._login_requests = _LOGIN_MAX_REQUESTS

    def allows(self, method: str) -> bool:
        if method.upper() in SAFE_METHODS:
            return True
        if self._login_depth > 0 and self._login_requests < _LOGIN_MAX_REQUESTS:
            self._login_requests += 1
            return True
        return False

    async def may_contact(self, url: str) -> bool:
        if self.host_allowed is None:
            return True
        parts = urlsplit(url)
        if parts.scheme in ("data", "blob"):
            return True
        host = parts.hostname or ""
        if host not in self._hosts:
            self._hosts[host] = await asyncio.to_thread(self.host_allowed, host)
        return self._hosts[host]

    async def on_route(self, route: Any, request: Any = None) -> None:
        request = request or route.request
        method = str(getattr(request, "method", "")).upper()
        if self.allows(method):
            if not await self.may_contact(str(getattr(request, "url", ""))):
                log.warning("Browser request to a non-public host blocked")
                await route.abort("addressunreachable")
                return
            await route.continue_()
            return
        url = str(getattr(request, "url", ""))
        self.blocked.append({"method": method, "url": url.split("?", 1)[0]})
        log.warning("Browser submit blocked pending approval: %s", method)
        await route.abort("blockedbyclient")
