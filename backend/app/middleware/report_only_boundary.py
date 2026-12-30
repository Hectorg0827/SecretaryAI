"""Verified report routing and strict report-only sandbox acceptance.

This is NOT a production role system. In an isolated opt-in sandbox, every
unmigrated API is refused, including legacy insight, finance, cached summary
and Lola routes. New Report Studio routes still enforce live session and
provider grants. Never deploy this mode to the customer application.
"""
from __future__ import annotations

import re

from fastapi.security.utils import get_authorization_scheme_param
from app.auth.jwt import decode_access_token
from app.reporting.cutover import parse_company_ids
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

_EXACT = frozenset({
    ("GET", "/api/report-studio/catalog"),
    ("GET", "/api/report-studio/overview"),
    ("POST", "/api/report-studio/access-status"),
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


def verified_report_endpoint(method: str, path: str) -> bool:
    return ((method, path) in _EXACT and path.startswith("/api/report-studio/")) or (
        method in ("PUT", "DELETE") and _SAVED.fullmatch(path) is not None)


# Signed report-pilot user sessions can reach only explicitly reviewed profile,
# account security, scoped reports and the independent automation stop action.
_PILOT_AUTH = frozenset({("GET", "/auth/me"), ("POST", "/auth/logout"),
                        ("POST", "/auth/change-password"), ("POST", "/auth/login"),
                        ("POST", "/auth/refresh"), ("POST", "/auth/forgot-password"),
                        ("POST", "/auth/reset-password"), ("POST", "/auth/verify-email")})


def tenant_report_allowed(method: str, path: str) -> bool:
    return method == "OPTIONS" or verified_report_endpoint(method, path) or (
        (method, path) in _PILOT_AUTH or (method, path) == ("POST", "/api/safety/automation/pause"))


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
    def __init__(self, app, enabled: bool = False, company_ids: str = "", verified_reports: bool = False):
        super().__init__(app)
        self.enabled = enabled
        self.verified_reports = verified_reports
        self.company_ids = parse_company_ids(company_ids)

    async def dispatch(self, request: Request, call_next):
        # Retire the old company-wide sales fact and AR reads in production.
        # Do not intercept unrelated pricing, setup or account security routes.
        if self.verified_reports and request.method != "OPTIONS":
            path = request.scope["path"].rstrip("/")
            if path in {"/api/insights/sales-report", "/api/insights/receivables"}:
                return JSONResponse({"detail": "Use verified Report Studio for this report."},
                                    status_code=403, headers={"Cache-Control": "no-store"})
        if self.company_ids and request.method != "OPTIONS":
            scheme, token = get_authorization_scheme_param(request.headers.get("authorization", ""))
            if scheme.lower() == "bearer" and token:
                payload = decode_access_token(token)
                if payload and payload.get("scope", "access") == "access" and isinstance(payload.get("company_id"), str) and payload.get("company_id") in self.company_ids:
                    if not tenant_report_allowed(request.method, request.url.path):
                        return JSONResponse({"detail": "This endpoint has not been migrated to verified reporting."},
                                            status_code=403, headers={"Cache-Control": "no-store"})
        if self.enabled and not report_only_allowed(request.method, request.url.path):
            return JSONResponse({"detail": "This API is unavailable in isolated Report Studio acceptance mode."},
                                status_code=403, headers={"Cache-Control": "no-store"})
        return await call_next(request)
