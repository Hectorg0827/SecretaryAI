"""Is this host on the public internet? Used before contacting an address a user typed."""
from __future__ import annotations

import ipaddress
import socket


def is_public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.strip("[]"))
    except ValueError:
        return False
    return ip.is_global and not ip.is_multicast


def is_public_host(host: str) -> bool:
    """True only when every address the name resolves to is public."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return False
    return bool(infos) and all(is_public_address(str(info[4][0])) for info in infos)
