"""Deny-by-default API boundary for department staff roles.

The warehouse, compliance and accounting roles were added after many legacy
routes were written. Some of those routes only authenticate a user and never
check a permission. Until every route is permission-scoped, a department
identity may reach only the exact endpoints listed here, even with a valid
session JWT. Each endpoint still runs its own RBAC and tenant checks.
"""
from __future__ import annotations

import re

from fastapi.security.utils import get_authorization_scheme_param
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.auth.jwt import decode_access_token
from app.config import get_settings
from app.middleware.report_only_boundary import verified_report_endpoint
from app.reporting.cutover import reporting_only

DEPARTMENT_ROLES = frozenset({"warehouse", "compliance", "accounting"})

# Every department role: own profile/session, the team workspace (tasks,
# knowledge base, onboarding, office helpers, role home and Lola team answers).
_COMMON: tuple[tuple[str, str], ...] = (
    ("GET", r"/auth/me"),
    ("POST", r"/auth/logout"),
    ("POST", r"/auth/change-password"),
    ("GET", r"/api/settings/modules"),  # which menus are switched on; no data
    ("GET", r"/api/settings/ai-meter"),  # share of the AI allowance used; no amounts
    ("GET", r"/api/billing/entitlements"),  # what the plan includes; no invoices
    ("GET", r"/api/workspace/.*"),
    ("POST", r"/api/workspace/.*"),
    ("PATCH", r"/api/workspace/.*"),
    ("GET", r"/api/team-link/.+"),
    ("POST", r"/api/team-link/.+"),
    ("PATCH", r"/api/team-link/.+"),
)

_BY_ROLE: dict[str, tuple[tuple[str, str], ...]] = {
    "warehouse": (
        ("GET", r"/api/inventory/?"),
        ("GET", r"/api/inventory/alerts"),
        ("GET", r"/api/inventory/[^/]+/forecast"),
        # Read-only warehouse previews, mounted under the logistics router.
        ("POST", r"/api/logistics/warehouse/(pick-plan|cycle-count|capacity|claim-preview)"),
    ),
    # Compliance staff keep the records. The module switch, plan and each
    # endpoint's permission are still checked behind this list.
    "compliance": (
        ("GET", r"/api/compliance/.+"),
        ("POST", r"/api/compliance/.+"),
        ("PUT", r"/api/compliance/.+"),
        ("GET", r"/api/(rate-changes|pricing-desk)(/.+)?"),
        ("POST", r"/api/(rate-changes|pricing-desk)(/.+)?"),
    ),
    "accounting": (
        ("GET", r"/api/finance/workspace"),
    ),
}

_COMPILED: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    role: tuple((method, re.compile(pattern)) for method, pattern in (*_COMMON, *extra))
    for role, extra in _BY_ROLE.items()
}


def department_endpoint_allowed(role: str, method: str, path: str) -> bool:
    """Exact (full-match) allowlist check. Unknown roles are never allowed."""
    rules = _COMPILED.get(role)
    if rules is None or ".." in path or "//" in path:
        return False
    return any(m == method and pattern.fullmatch(path) for m, pattern in rules)


class DepartmentRoleBoundaryMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        scheme, bearer = get_authorization_scheme_param(
            request.headers.get("authorization", "")
        )
        if scheme.lower() == "bearer" and bearer:
            payload = decode_access_token(bearer)
            # Only the isolated pilot may open Report Studio through these role
            # boundaries. Its own active-session, role, field and source grants
            # remain authoritative; this does not grant financial access.
            if (payload and payload.get('scope', 'access') == 'access'
                    and verified_report_endpoint(request.method, request.url.path)
                    and reporting_only(get_settings(), payload.get('company_id'))):
                return await call_next(request)
            role = payload.get("role") if payload else None
            if (payload and payload.get("scope", "access") == "access"
                    and role in DEPARTMENT_ROLES
                    and request.method != "OPTIONS"
                    and not department_endpoint_allowed(role, request.method, request.url.path)):
                return JSONResponse(
                    {"detail": "Department role cannot access this endpoint"},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )
        return await call_next(request)
