"""A company's saved customs-broker portal: address, user name and password.

The user name and password are stored encrypted in existing ``companies``
columns and are never returned by an endpoint.
"""
from __future__ import annotations

import ipaddress
from typing import Mapping
from urllib.parse import urlsplit

from app.utils.encryption import decrypt, encrypt

COLUMNS = ("customs_portal_url", "customs_portal_name",
           "customs_portal_username", "customs_portal_password")


def clean_portal_url(raw: str) -> str:
    """HTTPS, a real public host name, and no sign-in details inside the address."""
    url = (raw or "").strip()
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        raise ValueError("Enter the portal's full web address") from None
    if parts.scheme != "https" or "." not in host or parts.username or parts.password:
        raise ValueError("The portal address must start with https://")
    if port not in (None, 443) or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("The portal must be a public website")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return url
    raise ValueError("Enter the portal's name, not a number address")


def sealed(url: str, name: str, username: str, password: str, secret_key: str) -> dict:
    return {"customs_portal_url": url, "customs_portal_name": name,
            "customs_portal_username": encrypt(username, secret_key),
            "customs_portal_password": encrypt(password, secret_key)}


def opened(company: Mapping, secret_key: str) -> dict:
    """Parameters for the browser workflow. Raises ValueError if it is not set up or unreadable."""
    if not company.get("customs_portal_url") or not company.get("customs_portal_password"):
        raise ValueError("The customs portal is not connected")
    return {"portal_url": clean_portal_url(company["customs_portal_url"]),
            "username": decrypt(company.get("customs_portal_username") or "", secret_key),
            "password": decrypt(company["customs_portal_password"], secret_key)}
