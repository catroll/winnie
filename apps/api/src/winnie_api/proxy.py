"""Keep the transport peer visible while trusting proxy headers.

The API binds loopback and only Caddy reaches it, so ``X-Forwarded-For`` from
that peer is the real client address: it belongs in logs and audit records.
uvicorn's own proxy-header middleware rewrites ``request.client`` to that
value, which is right for logs but hides the fact that the request arrived
over loopback, and ``auth.trust_proxy`` uses exactly that fact to decide
whether ``Remote-User`` is trustworthy.

``scripts/serve-api.py`` therefore runs uvicorn with ``proxy_headers=False``
and installs this middleware instead: it records the pre-rewrite peer in
``scope[TRANSPORT_CLIENT_KEY]`` and then applies the same rewrite. A request
that reaches a wildcard-bound API directly from the network keeps its real
peer and is rejected by the trust check.
"""

from __future__ import annotations

import os

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from winnie_core.auth.dependencies import TRANSPORT_CLIENT_KEY


def _default_trusted_hosts() -> str:
    # Same knob uvicorn reads, so an operator who tuned it does not have to
    # discover a second one. Caddy connects over 127.0.0.1 in the deployed shape.
    return os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")


class TransportAwareProxyHeaders:
    """Record the peer, then apply uvicorn's trusted-proxy header rewrite."""

    def __init__(
        self,
        app,
        trusted_hosts: str | list[str] | None = None,
    ) -> None:
        self.app = ProxyHeadersMiddleware(
            app, trusted_hosts=trusted_hosts or _default_trusted_hosts()
        )

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket"):
            scope.setdefault(TRANSPORT_CLIENT_KEY, scope.get("client"))
        await self.app(scope, receive, send)
