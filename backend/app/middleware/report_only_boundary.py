"""Strict report-only sandbox acceptance boundary.

This is NOT a production role system. In an isolated opt-in sandbox, every
unmigrated API is refused, including legacy insight, finance, cached summary
and Lola routes. New Report Studio routes still enforce live session and
provider grants. Never deploy this mode to the customer application.
"""
from __future__ import annotations

import re

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

_EXACT = frozenset({
    ("GET", "/api/report-studio/catalog"),
    ("GET", "/api/report-studio/overview"),
    ("POST", "/api/report-studio/preview"),
    ("POST", "/api/report-studio/export"),
    ("GET", "/api/report-studio/saved"),
    ("POST", "/api/report-studio/saved"),
    ("GET", "/api/settings/modules"),
    ("GET", "/api/settings/ai-meter"),
    ("GET", "/api/billing/entitlements"),
    # Always preserve the ability to stop automation, not resume it.
    ("POST", "/api/safety/automation/pause"),
})
_SAVED = re.compile(r"/api/report-studio/saved/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def report_only_allowed(method: str, path: str) -> bool:
    if method == "OPTIONS":
        return True
    if not path.startswith("/api/") and path != "/api":
        # No modification to existing auth, health, webhook or frontend paths.
        return True
    if (method, path) in _EXACT:
        return True
    return method in ("PUT", "DELETE") and _SAVED.fullmatch(path) is not None


class ReportOnlyBoundaryMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, enabled: bool = False):
        super().__init__(app)
        self.enabled = enabled

    async def dispatch(self, request: Request, call_next):
        if self.enabled and not report_only_allowed(request.method, request.url.path):
            return JSONResponse({"detail": "This API is unavailable in isolated Report Studio acceptance mode."},
                                status_code=403, headers={"Cache-Control": "no-store"})
        return await call_next(request)
