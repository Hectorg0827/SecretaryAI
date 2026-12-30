"""Deny-by-default API boundary for narrowly scoped finance employee sessions.

Older routes may authenticate a user without checking a department permission.
Until every endpoint is permission-scoped, a finance-only identity must not be
able to reach those routes even with a perfectly valid session JWT.
"""
import re

from fastapi.security.utils import get_authorization_scheme_param
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.auth.jwt import decode_access_token
from app.config import get_settings
from app.middleware.report_only_boundary import verified_report_endpoint
from app.reporting.cutover import reporting_only


FINANCE_EMPLOYEE_ROLES = frozenset({
    "finance_controller", "ar_specialist", "ap_specialist", "pricing_billbacks",
})

# Method and path must match exactly. Finance users can read their scoped
# workspace and profile, revoke their session, and change their own password.
# Public login and refresh work without an Authorization header.
FINANCE_ALLOWED_ENDPOINTS = frozenset({
    ("GET", "/api/finance/workspace"),
    # Finance planning views; each endpoint re-checks the live role and scope.
    ("GET", "/api/finance/planning/settings"),
    ("GET", "/api/finance/planning/ap"),
    ("GET", "/api/finance/planning/cash-forecast"),
    ("GET", "/api/finance/planning/margins"),
    ("GET", "/api/finance/planning/brand-pnl"),
    ("GET", "/api/finance/planning/ar/collections"),
    ("POST", "/api/finance/planning/ar/reminder-drafts"),
    ("GET", "/auth/me"),
    ("POST", "/auth/logout"),
    ("POST", "/auth/change-password"),
})

# Pages these roles have in their menu. Patterns must match the whole path.
# Every endpoint still re-checks the live role, permission and company.
_TEAM_PATTERNS: tuple[tuple[str, str], ...] = (
    ("GET", r"/api/settings/modules"),  # which menus are switched on; no data
    ("GET", r"/api/settings/ai-meter"),  # share of the AI allowance used; no amounts
    ("GET", r"/api/billing/entitlements"),  # what the plan includes; no invoices
    ("GET|POST|PATCH", r"/api/workspace/[A-Za-z0-9_/\-]+"),
    ("GET|POST|PATCH", r"/api/team-link/[A-Za-z0-9_/\-]+"),
)
_PRICING_PATTERNS: tuple[tuple[str, str], ...] = (
    ("GET|POST|PUT", r"/api/insights/(price-book|price-waterfall|pricing-health|pricing-integrity"
                     r"|pricing-suggestions|cost-creep|landed-price-builder|shipment-pricing"
                     r")(/[A-Za-z0-9_.%/\-]+)?"),
    ("GET|POST|PUT", r"/api/(pricing-desk|rate-changes|bill-backs)(/[A-Za-z0-9_.%/\-]+)?"),
)
_CONTROLLER_PATTERNS: tuple[tuple[str, str], ...] = (
    ("GET", r"/api/pricing-desk/[A-Za-z0-9_.%/\-]+"),
    ("GET|POST", r"/api/rate-changes(/[A-Za-z0-9_.%/\-]+)?"),
)
_BILL_BACK_PATTERNS: tuple[tuple[str, str], ...] = (
    ("GET|POST|PUT", r"/api/bill-backs(/[A-Za-z0-9_.%/\-]+)?"),
)
_PATTERNS_BY_ROLE = {
    role: tuple(
        (frozenset(methods.split("|")), re.compile(pattern))
        for methods, pattern in (
            *_TEAM_PATTERNS,
            *(_PRICING_PATTERNS if role == "pricing_billbacks" else ()),
            # Finance reads the effect of a tax or tariff change and signs off its own step.
            *(_CONTROLLER_PATTERNS if role == "finance_controller" else ()),
            *(_BILL_BACK_PATTERNS if role in ("finance_controller", "ap_specialist") else ()),
        )
    )
    for role in FINANCE_EMPLOYEE_ROLES
}


def finance_endpoint_allowed(role: str, method: str, path: str) -> bool:
    if (method, path) in FINANCE_ALLOWED_ENDPOINTS:
        return True
    if ".." in path or "//" in path:
        return False
    return any(method in methods and pattern.fullmatch(path)
               for methods, pattern in _PATTERNS_BY_ROLE.get(role, ()))


class FinanceRoleBoundaryMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        scheme, bearer = get_authorization_scheme_param(
            request.headers.get("authorization", "")
        )
        if scheme.lower() == "bearer" and bearer:
            # Verify signature and expiry using the same decoder as RBAC. A
            # self-authored role claim must never activate this rule.
            payload = decode_access_token(bearer)
            # Only the isolated pilot may open Report Studio through these role
            # boundaries. Its own active-session, role, field and source grants
            # remain authoritative; this does not grant financial access.
            if (payload and payload.get('scope', 'access') == 'access'
                    and verified_report_endpoint(request.method, request.url.path)
                    and reporting_only(get_settings(), payload.get('company_id'))):
                return await call_next(request)
            if (payload and payload.get("scope", "access") == "access"
                    and payload.get("role") in FINANCE_EMPLOYEE_ROLES
                    and request.method != "OPTIONS"
                    and not finance_endpoint_allowed(
                        payload["role"], request.method, request.url.path)):
                return JSONResponse(
                    {"detail": "Finance employee role cannot access this endpoint"},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )
        return await call_next(request)
