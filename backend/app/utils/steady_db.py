"""
Database connections that survive a dropped line.

The Supabase library sends every request of a process over ONE shared HTTP/2
connection. If the other side drops that connection, every request using it
fails together, and the library does not notice the drop before reusing it. In
production that turned one dropped connection into nine failed requests at once
(2026-12-24 16:27 UTC).

steady() gives a client separate HTTP/1.1 connections instead. A dropped one is
noticed and replaced before use, and can hurt at most one request. If a read
still fails on the line, it is tried once more on a fresh connection.

Only reads are repeated. A failed write may already have been saved, so
repeating it could save it twice.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

log = logging.getLogger(__name__)

_READS = frozenset({"GET", "HEAD"})
# The connection broke. Timeouts are left out: a slow database should not be
# asked the same question twice.
_LINE_DROPPED = (httpx.ConnectError, httpx.WriteError, httpx.ReadError, httpx.CloseError, httpx.RemoteProtocolError)


class SteadyTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport | None = None):
        self._inner = inner or httpx.HTTPTransport(
            http1=True, http2=False,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30),
        )

    def _send(self, request: httpx.Request) -> httpx.Response:
        response = self._inner.handle_request(request)
        if request.method not in _READS:
            return response
        # Receive the whole answer here, so a line that drops halfway through
        # it counts as a failed try too.
        try:
            body = b"".join(response.stream)
        finally:
            response.close()
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(body),
                              extensions=response.extensions)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            return self._send(request)
        except _LINE_DROPPED as exc:
            # A connection that never opened sent nothing, so any request may
            # be repeated; otherwise only reads.
            if request.method not in _READS and not isinstance(exc, httpx.ConnectError):
                raise
            log.warning("Database connection dropped (%s); trying once more", type(exc).__name__)
            return self._send(request)

    def close(self) -> None:
        self._inner.close()


def steady(client: Any) -> Any:
    """Switch a Supabase client's table and function calls to steady connections."""
    postgrest = client.postgrest
    old = postgrest.session
    # Same class: postgrest closes its session through a method httpx lacks.
    postgrest.session = type(old)(
        base_url=old.base_url, headers=old.headers, timeout=old.timeout,
        follow_redirects=True, transport=SteadyTransport(),
    )
    old.close()
    return client
