"""The browser's only way out: secure connections to public addresses.

The server sits next to private services. Checking an address before the
browser opens it is not enough, because a website can redirect, load parts from
elsewhere, or change what its name points to. So every connection the browser
makes goes through here, and is made to the exact address that was checked.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import socket

from app.utils.public_host import is_public_address

log = logging.getLogger(__name__)
_HEADER_SECONDS = 10


async def resolve_public(host: str) -> str:
    """One address for this name; refuses if any of its addresses is private."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [str(info[4][0]) for info in infos]
    if not addresses or not all(is_public_address(a) for a in addresses):
        raise PermissionError("not a public address")
    return addresses[0]


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass  # either side hung up
    finally:
        writer.close()


async def _serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _HEADER_SECONDS)
        method, target = head.split(b"\r\n", 1)[0].decode("ascii").split(" ")[:2]
        host, _, port = target.rpartition(":")
        if method != "CONNECT" or port != "443":
            raise PermissionError("only secure connections are allowed")
        address = await resolve_public(host.strip("[]"))
        far_reader, far_writer = await asyncio.wait_for(asyncio.open_connection(address, 443), _HEADER_SECONDS)
    except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError,
            asyncio.LimitOverrunError) as exc:
        log.warning("Browser connection refused (%s)", type(exc).__name__)
        with contextlib.suppress(OSError):
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
        writer.close()
        return
    writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    await asyncio.gather(_copy(reader, far_writer), _copy(far_reader, writer))


async def start_public_only_proxy() -> tuple[asyncio.AbstractServer, str]:
    """Start on this machine only, on a free port. The caller closes the server."""
    server = await asyncio.start_server(_serve, "127.0.0.1", 0)
    return server, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
