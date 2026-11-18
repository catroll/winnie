#!/usr/bin/env python3
"""Serve the Winnie API on one dual-stack socket (IPv4 and IPv6).

uvicorn takes a single host: ``0.0.0.0`` answers IPv4 only, and its
``--host ::`` path leaves asyncio's ``IPV6_V6ONLY`` set, so IPv4 clients get
``ECONNREFUSED``. The deployment wants both families on port 8000 — the IPv6
public URL and a LAN IPv4 client at the same time — so this wrapper creates one
``[::]`` socket with ``IPV6_V6ONLY=0`` (IPv4 arrives as a mapped address) and
hands it to uvicorn. One process, one catalog, one gateway route table.

    python scripts/serve-api.py --port 8000 --app winnie_api.main:app

The unit runs it with the API's own venv and ``WorkingDirectory=apps/api``, so
the app import string resolves from the checkout.
"""

from __future__ import annotations

import argparse
import os
import socket
import sys

import uvicorn


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="winnie_api.main:app")
    parser.add_argument("--host", default="127.0.0.1",
                        help="bind address; 0.0.0.0/:: means one dual-stack wildcard socket")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--backlog", type=int, default=2048)
    parser.add_argument("--log-level", default="info")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    # uvicorn's CLI adds the working directory to sys.path; the programmatic
    # Config path does not, and the unit relies on WorkingDirectory=apps/api.
    sys.path.insert(0, os.getcwd())

    wildcard = args.host in ("0.0.0.0", "::", "")
    if wildcard:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError as exc:  # a kernel without the option: fall back to IPv6 only
            print(f"warning: cannot clear IPV6_V6ONLY: {exc}", file=sys.stderr)
        sock.bind(("::", args.port))
    else:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((args.host, args.port))
    sock.listen(args.backlog)

    config = uvicorn.Config(
        args.app,
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        lifespan="on",
        # The app's own TransportAwareProxyHeaders does the rewrite, so the
        # loopback peer stays available to auth.trust_proxy. uvicorn's
        # middleware would replace scope["client"] with X-Forwarded-For and
        # hide that the request came from Caddy.
        proxy_headers=False,
    )
    uvicorn.Server(config).run(sockets=[sock])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())