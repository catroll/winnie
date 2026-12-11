"""The caller's address and device string, as recorded on a session.

The address is read from ``request.client``, which the trusted-proxy middleware
rewrites to the left-most untrusted hop of ``X-Forwarded-For``. Behind Caddy
that is the browser; a direct loopback call keeps the loopback peer. Nothing
here is authorization evidence — the session token is — so a forged header can
only change which bucket the caller is counted in, not who they are.
"""

from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass

from fastapi import Request

UNKNOWN_ADDRESS = "unknown"
MAX_USER_AGENT = 512


@dataclass(frozen=True)
class ClientContext:
    """What an authentication request tells us about the device making it."""

    ip: str
    user_agent: str | None = None


def normalize_address(raw: str | None) -> str:
    """A stable bucket key for an address, never an empty string.

    IPv4-mapped IPv6 becomes plain IPv4 so the same client does not get two
    budgets. A value that is not an address is hashed instead of dropped: every
    unparseable value sharing one bucket would let a sender exhaust it for
    everyone, and keeping the raw string would let a long header grow the row.
    """
    value = (raw or "").strip()
    if not value:
        return UNKNOWN_ADDRESS
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        digest = hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()
        return f"opaque:{digest[:32]}"
    if parsed.version == 6 and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return str(parsed)


def normalize_user_agent(raw: str | None) -> str | None:
    value = (raw or "").strip()
    if not value:
        return None
    return value[:MAX_USER_AGENT]


def client_context(request: Request) -> ClientContext:
    peer = request.client
    return ClientContext(
        ip=normalize_address(peer.host if peer else None),
        user_agent=normalize_user_agent(request.headers.get("user-agent")),
    )
