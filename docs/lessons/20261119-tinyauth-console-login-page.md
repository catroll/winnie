# 20261119-tinyauth-console-login-page.md

Signal: after `tinyauth` login, `https://eqr.hosts.d3v.cn/` still showed Winnie's
own username/password page, which answers 403 because `auth.local_login: false`.

Root cause (2026-11-19), two layers:

1. `deploy/caddy/winnie-console.caddy` gated only the console document
   (`handle {}`); `/api` and `/api/*` proxied straight to `127.0.0.1:8000`.
   The console's token-less probe `GET /api/v1/auth/me` (`api.meAnonymous()` in
   `apps/admin/src/auth/AuthContext.tsx`) therefore arrived without
   `Remote-User`, the API answered 401, and `AuthContext` rendered `/login`.
2. The same ungated path accepted a forged header: the API trusts
   `Remote-User` from a loopback peer (`TRUSTED_PROXY_HOSTS` in
   `packages/winnie-core/src/winnie_core/auth/dependencies.py`) and Caddy
   connects from loopback. Verified:
   `curl -H 'Remote-User: admin' https://eqr.hosts.d3v.cn/api/v1/auth/me`
   returned 200 with the admin account.

Fix, in this checkout:

- `deploy/caddy/winnie-console.caddy`: `@winnie_api path /api /api/*` gated by
  `forward_auth` with `copy_headers Remote-User ...`; requests carrying
  `Authorization`, `x-api-key` or `x-winnie-key` skip the gate (phone app and
  gateway keys). The `(winnie_edge_identity)` snippet deletes client
  `Remote-*` on every upstream route. Each handle body is wrapped in `route {}`
  so the strip runs before `forward_auth` (Caddy's directive order otherwise
  puts `request_header` after it and deletes the copied header).
- `apps/api/config.local.yaml`: `auth.proxy_user_map: {catroll: admin}` — the
  tinyauth session is `catroll`, the only Winnie account is `admin` (renamed by
  `scripts/rename-user.py`, commit `1dcd430`). Field added in
  `winnie_core/config.py`, applied in `proxy_username()`.
- `AuthContext.tsx` probes `meAnonymous()` first and falls back to a stored
  token; an expired/revoked token no longer hides a working edge login.

Evidence: `apps/api/tests/test_auth_proxy.py` 5 passed,
`apps/api/tests/test_auth.py` 11 passed, `make admin-build` ok. A local Caddy
(8443, `tls internal`, real dist, stub auth returning `Remote-User: admin`) was
driven by headless Firefox: title `Dashboard · Winnie Admin`, no
`input[name=username]`; a forged header without a session got 401, and a forged
header plus a bogus bearer got the API's 401 (strip proven). Artifacts in
`/tmp/wtest/`.

Remaining: `sudo scripts/install-caddy-winnie.sh` to write `/etc/caddy/Caddyfile`
and reload (root; Caddyfile is `root:root 644`).

Global lesson: `~/.agents/lessons/20261119-gate-page-not-api.md`.

## Second layer (same day): uvicorn hid the loopback peer

After the gate was correct, the API still answered 401 while Caddy's debug log
showed `Remote-User: catroll` on the upstream roundtrip. uvicorn's default
proxy-header middleware had replaced `request.client` with the browser's
`X-Forwarded-For` address, so `TRUSTED_PROXY_HOSTS` (packages/winnie-core/src/
winnie_core/auth/dependencies.py) compared the public IPv6 against loopback.

Fix in this checkout: `scripts/serve-api.py` runs uvicorn with
`proxy_headers=False`; `apps/api/src/winnie_api/proxy.py`
(`TransportAwareProxyHeaders`, installed in `create_app`) records the peer in
`scope["winnie.transport_client"]` before applying the rewrite;
`proxy_username()` reads that key. `make api` adds `--no-proxy-headers`.

The first headless-browser run "passed" because browser and Caddy were both on
127.0.0.1, so `X-Forwarded-For` was `127.0.0.1` and the loopback check was
satisfied. Re-running with the test Caddy sending
`header_up X-Forwarded-For 2409:8a4d:...` reproduced the live 401; after the
fix the same run loads `Dashboard · Winnie Admin` and the dashboard's
`/api/v1/meetings` call returns 200.

Global lesson: `~/.agents/lessons/20261119-uvicorn-proxy-headers-hide-peer.md`.
