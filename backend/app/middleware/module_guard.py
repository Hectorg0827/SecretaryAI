"""Runtime feature switches for modules excluded from the v1 launch scope.

Routers stay mounted so OpenAPI, RBAC, and subscription-paywall structural
audits continue inspecting every endpoint, while runtime requests fail closed
with HTTP 403 unless the operator explicitly enables the module.
"""
from __future__ import annotations

from fastapi import HTTPException

from app.config import get_settings


def require_module_enabled(setting_attr: str, module_label: str):
    """Return a FastAPI dependency that refuses requests when a module is off."""
    def _guard() -> None:
        if not bool(getattr(get_settings(), setting_attr, False)):
            raise HTTPException(
                status_code=403,
                detail=f"{module_label} is disabled on this server",
            )

    return _guard
