"""Shared delivery policy for identity emails (team invitations, password resets).

Two deployments are supported:

* ``staging`` keeps the original lock: the fixed staging web host and a single
  approved test mailbox (``SECRETARYAI_INVITE_EMAIL_RECIPIENT``).
* ``production`` sends to real customer addresses, but only when live email is
  explicitly approved and the frontend URL is a clean HTTPS origin.

Every other (including empty) deployment value keeps the routes hidden (404).
Identity emails contain only a single-use link; never ordinary business email.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi import HTTPException

STAGING = "staging"
PRODUCTION = "production"
SUPPORTED_ENVS = frozenset({STAGING, PRODUCTION})
STAGING_WEB_HOST = "secretaryai-web-staging.up.railway.app"


def deployment_env(settings) -> str:
    """Normalized deployment name. Settings without the field act as staging."""
    return str(getattr(settings, "secretaryai_deployment_env", STAGING) or "").strip().lower()


def is_production(settings) -> bool:
    return deployment_env(settings) == PRODUCTION


def require_supported_env(settings):
    """Hide identity routes on unconfigured or unknown deployments."""
    if deployment_env(settings) not in SUPPORTED_ENVS:
        raise HTTPException(status_code=404, detail="Not found")
    return settings


def production_delivery_enabled(settings) -> bool:
    """Production identity mail requires explicit live approval (or the invite switch)."""
    mode = str(getattr(settings, "secretaryai_email_delivery_mode", "") or "").strip().lower()
    approved = getattr(settings, "secretaryai_live_email_delivery_approved", False) is True
    return (mode == "live" and approved) or (
        getattr(settings, "secretaryai_invite_delivery_enabled", False) is True
    )


def delivery_enabled(settings) -> bool:
    if is_production(settings):
        return production_delivery_enabled(settings)
    return bool(getattr(settings, "secretaryai_invite_delivery_enabled", False))


def recipient_allowed(settings, email: str) -> bool:
    """Production: any address. Staging: exactly the approved test mailbox."""
    if is_production(settings):
        return bool(email)
    allowed = str(getattr(settings, "secretaryai_invite_email_recipient", "") or "").strip().lower()
    return bool(allowed) and email == allowed


def _is_public_hostname(host: str) -> bool:
    if not host or "." not in host or host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        ipaddress.ip_address(host)
        return False  # Customer links must use a real domain, not a raw IP.
    except ValueError:
        return True


def safe_link(settings, path: str, token: str, *, unsafe_detail: str) -> str:
    """Build ``https://<host>/<path>#token=...`` from a strictly validated FRONTEND_URL."""
    url = urlsplit(str(getattr(settings, "frontend_url", "") or ""))
    host = (url.hostname or "").lower()
    if is_production(settings):
        host_ok = (_is_public_hostname(host) and host != STAGING_WEB_HOST
                   and url.path in ("", "/"))
    else:
        host_ok = host == STAGING_WEB_HOST
    if (url.scheme != "https" or not host_ok or url.username or url.password
            or url.port is not None or url.query or url.fragment):
        raise HTTPException(status_code=503, detail=unsafe_detail)
    # The fragment stays in the browser; it is not sent to servers or referrers.
    return f"https://{host}/{path}#token={token}"


def brand_prefix(settings) -> str:
    """Email subject prefix: production copy never says "staging"."""
    return "Lion BI" if is_production(settings) else "Lion BI staging"
