"""Provider adapters. Each send() returns a SendResult and never raises."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import httpx


@dataclass(frozen=True)
class SendResult:
    ok: bool
    retryable: bool = False
    provider_message_id: Optional[str] = None
    error_code: Optional[str] = None
    # The provider says this recipient opted out / blocked us: revoke consent.
    recipient_opted_out: bool = False


def http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10.0, transport=transport)


def classify_status(status_code: int) -> bool:
    """Is this HTTP status worth retrying?"""
    return status_code == 429 or status_code >= 500
