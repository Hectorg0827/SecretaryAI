"""Where this server runs, and which web addresses and mailboxes it may use.

Staging stays locked to its own hosts and one approved test mailbox.
Production uses the operator-configured FRONTEND_URL and may email real people
only after SECRETARYAI_INVITE_DELIVERY_ENABLED is switched on. Any other or
unset environment gets none of these features.
"""
from __future__ import annotations

from urllib.parse import urlsplit

STAGING_WEB_HOST = "secretaryai-web-staging.up.railway.app"
STAGING_API_HOST = "secretaryai-backend-staging.up.railway.app"


def deployed_environment(settings) -> str:
    """Return "staging", "production", or "" for anything else."""
    value = str(getattr(settings, "secretaryai_deployment_env", "") or "").strip().lower()
    return value if value in ("staging", "production") else ""


def _plain_https_host(url: str) -> tuple[str, str] | None:
    """(host, path) of a simple https address, or None if anything is unusual."""
    try:
        parts = urlsplit(url or "")
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if (parts.scheme != "https" or port is not None or parts.username or parts.password
            or parts.query or parts.fragment or "." not in host):
        return None
    return host, parts.path


def _host_allowed(settings, host: str, staging_host: str) -> bool:
    environment = deployed_environment(settings)
    if environment == "staging":
        return host == staging_host
    # A production server must never send people to the staging site.
    return environment == "production" and host not in (STAGING_WEB_HOST, STAGING_API_HOST)


def trusted_web_origin(settings) -> str | None:
    """The https origin for links we email or redirect to; None if unsafe."""
    parsed = _plain_https_host(settings.frontend_url)
    if parsed is None or parsed[1] not in ("", "/"):
        return None
    if not _host_allowed(settings, parsed[0], STAGING_WEB_HOST):
        return None
    return f"https://{parsed[0]}"


def trusted_api_callback(settings, url: str, path: str) -> bool:
    """True if ``url`` is exactly this environment's https callback at ``path``."""
    parsed = _plain_https_host(url)
    return (parsed is not None and parsed[1] == path
            and _host_allowed(settings, parsed[0], STAGING_API_HOST))


def identity_email_allowed(settings, email: str) -> bool:
    """May we send an account email (invitation, password reset) to this address?"""
    environment = deployed_environment(settings)
    if not environment or not settings.secretaryai_invite_delivery_enabled:
        return False
    if environment == "production":
        return True
    allowed = settings.secretaryai_invite_email_recipient.strip().lower()
    return bool(allowed) and email == allowed


def product_name(settings) -> str:
    return "Lion BI" if deployed_environment(settings) == "production" else "Lion BI staging"


def quickbooks_label(settings) -> str:
    """Never call test books real, or real books a sandbox."""
    return "QuickBooks" if settings.intuit_environment == "production" else "QuickBooks sandbox"


def quickbooks_document_counts_allowed(settings) -> bool:
    """Read-only invoice/bill counts: the sandbox, or live books in production."""
    if settings.intuit_environment == "sandbox":
        return True
    return (settings.intuit_environment == "production"
            and deployed_environment(settings) == "production")


def collects_live_document_counts(settings, company: dict) -> bool:
    """Should production's own refreshes gather those counts for this company?

    QuickBooks Desktop has no such source, so asking would only record a
    misleading "unavailable" every day.
    """
    return (deployed_environment(settings) == "production"
            and settings.intuit_environment == "production"
            and company.get("qb_type") == "online")
