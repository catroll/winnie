# Reaching the Winnie API from IPv4-only networks

Status: proposal, owner decision pending. Written 2026-12-12.

## 1. Problem

The API and console are served by Caddy on this host, but the host has no
public IPv4 address. Public reachability exists only over IPv6, and the DNS
record for IPv4 points at the LAN address:

| Name | A | AAAA |
|---|---|---|
| `eqr.hosts.d3v.cn` | `192.168.1.59` (LAN, unusable outside) | `2409:8a4d:c31:8710:...` (public, dynamic) |

Consequences:

- A phone, browser or gateway on an IPv4-only network cannot reach the API at
  all. Chinese mobile carriers usually hand out IPv6, but many office Wi-Fi
  networks, VPNs and older CPEs do not.
- The IPv6 prefix is delegated and can change on reconnect; until ddns-go
  republishes the AAAA record, the name points at an unreachable address.
- The Android app already speaks HTTPS to `eqr.hosts.d3v.cn` and the console is
  served from the same origin, so this is not a TLS problem.

The gap is a public IPv4 endpoint, not a protocol.

### 1.1 Direct cause found (2026-12-12)

The IPv6 half of that gap is a firewall rule, not the network. `ufw status
verbose` shows the default incoming policy is deny and the only 443 rule is
`443/tcp ALLOW IN 192.168.0.0/16` — IPv4 LAN only, with no IPv6 counterpart.
The kernel log has 74 `[UFW BLOCK] ... DPT=443` lines in seven days, all from
the home /64: LAN devices (the phone on Wi-Fi among them) resolve the public
AAAA, are dropped, and then fall back to the LAN `A` record.

No external client has reached Caddy in that window. The address plumbing is
fine — IPv6 egress works and the AAAA currently matches the interface — but the
public path is blocked twice: a LAN-only `A` record on IPv4 and a missing IPv6
allow rule on the host.

The cheap fix, before any tunnel:

1. `sudo ufw allow 443/tcp` creates the IPv4 and IPv6 rules (the IPv4 one is
   moot because the host has no public IPv4). This also matches the end state
   `H-005` already asks for: web ports 22/80/443, every subdomain reachable.
2. Test from the phone with Wi-Fi off. If the carrier hands the phone no IPv6,
   the relay below is still required for that network.
3. Pin the AAAA to the stable `::5` address instead of the temporary privacy
   address, which changes on a prefix change or reconnect (already recorded on
   2026-11-05).

## 2. The protocol is not the lever

"Replace HTTP with a binary protocol" can mean three different things. Only the
third describes an actual requirement:

| Reading | What it would buy | Why it does not apply |
|---|---|---|
| HTTP is text and slow | fewer round trips, less per-request overhead | HTTP/2 and HTTP/3 are already binary and multiplexed; request overhead is not what makes the phone fail |
| HTTP is identified and blocked | DPI evasion | binary plaintext is *easier* to fingerprint than TLS; with a domestic relay and an ICP-filed domain there is no DPI to evade |
| Clients cannot reach the host | reachability | framing does not create a public IPv4 address; a relay does |

Requirements that keep HTTP end-to-end:

- The Android app, the console, gateway keys and any future client already
  speak HTTP; the app relies on WebSocket (`/api/v1/push/ws`,
  `/api/v1/meetings/{id}/stream`) and server-sent events for assistant chat.
- Authentication is HTTP-shaped: tinyauth `forward_auth` at Caddy, bearer
  sessions for machine clients, OIDC for the app.
- A custom end-to-end binary protocol would need framing, multiplexing, flow
  control, heartbeats, reconnect, TLS, versioning and an SDK per client. That
  is a second product, and the repo's own `047-tunnel` review already concluded
  to reuse frp first.

The binary segment belongs on the hop between the public relay and this host:
one outbound long-lived connection, many multiplexed streams, heartbeats and
automatic reconnect. That is exactly what SSH, frp and QUIC tunnels already
implement, and this repo already runs the pattern for Radicale
(`winnie-cal-tunnel.service`, remote `127.0.0.1:15232`, key-only, no shell).

## 3. Architecture

```
phone (IPv4-only) ──HTTPS──▶ winnie.markjour.com
browser           ──HTTPS──▶        │  A 120.48.97.18
                                     ▼
                          nginx on woodyhosted01 (Baidu Cloud, Beijing,
                          ICP-filed markjour.com, wildcard cert to 2027-02-06)
                                     │ proxy_pass 127.0.0.1:18000
                                     ▼
                          tunnel endpoint (ssh -R or frps)
                                     │ connection opened outbound by the home host
                                     ▼
                          agent on the home host
                                     │ 127.0.0.1:8443
                                     ▼
                          Caddy (TLS internal, forward_auth → tinyauth :3000,
                          strips and re-adds Remote-* identity headers)
                                     │ 127.0.0.1:8000
                                     ▼
                          Winnie API
```

Two public names are needed, not one:

- `winnie.markjour.com` — console, `/api/*`, the push and meeting WebSockets.
- `auth.markjour.com` — tinyauth, because the OIDC issuer is currently
  `https://auth.eqr.hosts.d3v.cn`, which is IPv6-only as well.

Existing assets make this cheap: the relay already terminates TLS for
`www.markjour.com`, already runs the Radicale reverse tunnel, and the wildcard
certificate covers both new names. The nginx config belongs to the `staticize`
repository (`nginx.conf`, deployed by `tools/deploy-nginx.sh`); it is never
hand-edited on the VPS.

## 4. Options

| Option | What it is | Strength | Cost / limits | Verdict |
|---|---|---|---|---|
| **SSH -R** | remote forward over sshd | zero new software, already operated here, encrypted | one sshd session; no HTTP routing, health check or per-service auth; coarse reconnect; tuning limited | **use for the Phase 0 proof** |
| **frp** | dedicated tunnel server/client | HTTP vhost + TCP/UDP, yamux multiplexing, heartbeats, reconnect, TLS/QUIC/WS transports, dashboard, 111k stars, release 2026-12-11 | one more daemon, config and upgrade path | **recommended long-term** |
| rathole | Rust, lighter frp alternative | small binary, Noise transport, low memory | last release v0.5.0 in 2023-10; effectively stalled | no |
| chisel | tunnel over HTTP, SSH crypto | single binary, works through HTTP-only firewalls | less mature HTTP routing; not needed on a domestic relay | no |
| Pangolin | WireGuard + identity-aware proxy | SSO, per-resource rules, expiring shares | heavier stack (Traefik, WireGuard, DB), license needs checking | only if access becomes multi-user |
| Cloudflare Tunnel | outbound tunnel to Cloudflare edge | no VPS, TLS and DDoS included | overseas edge, variable domestic latency, no ICP, vendor dependency | no |
| WireGuard / Headscale / Tailscale | L3 VPN mesh | no public exposure at all, simple for the owner's own devices | every client needs a VPN client; cannot serve an app to arbitrary clients | complement for admin access only |
| custom binary protocol | own framing and mux | full control | months of work, no reachability gain, becomes a product to maintain | no |

## 5. Recommendation

1. Keep HTTP end-to-end. Add a relay and a reverse tunnel; do not touch the
   client protocol.
2. Use the existing `woodyhosted01` relay (120.48.97.18, Beijing, ICP-filed
   `markjour.com`) and the existing wildcard certificate.
3. Prove the path with SSH -R first; replace it with frp once it works.
4. Route the tunnelled request through Caddy, not straight to the API, so the
   tinyauth gate, the `Remote-*` stripping and the identity headers behave
   exactly as they do today. Caddy listens on a loopback HTTPS port with
   `tls internal`, so the request keeps its real scheme and no header needs
   rewriting.

### Phase 0 — proof (about 30 minutes, no new component)

First open the existing path; the tunnel is only needed if this fails:

- Owner runs `sudo ufw allow 443/tcp`, then tests `https://eqr.hosts.d3v.cn/healthz`
  from the phone with Wi-Fi off.
- Pin the AAAA to `::5` in ddns-go so a prefix change does not leave a stale
  record.

If that works on the mobile network, the tunnel is only needed for IPv4-only
clients. The rest of this phase is the tunnel proof.

- Relay nginx `server` for `winnie.markjour.com`, `proxy_pass
  https://127.0.0.1:18000`, `proxy_http_version 1.1`, Upgrade/Connection
  headers, `proxy_buffering off`, `proxy_read_timeout 3600s`,
  `client_max_body_size 200m`.
- Home Caddy site `https://winnie.markjour.com:8443` with `bind 127.0.0.1` and
  `tls internal`, repeating the console/API routes with the same
  `forward_auth` block.
- `ssh -R 127.0.0.1:18000:127.0.0.1:8443` with a dedicated key restricted to
  `permitlisten="127.0.0.1:18000"`, the pattern `scripts/calendar-relay.sh`
  already provisions.
- Verify from an IPv4-only network: `GET /healthz`, a console login, one
  assistant SSE turn, one push WebSocket, one meeting upload.

### Phase 1 — make it durable (about half a day)

- frps on the relay with a token, frpc on the home host as a systemd user unit;
  TCP proxies `18000 → 127.0.0.1:8443` and `18001 → 127.0.0.1:3000`, proxy
  ports bound to loopback or closed by the relay firewall.
- Relay nginx vhost for `auth.markjour.com` → `http://127.0.0.1:18001` with
  `X-Forwarded-Proto https`.
- Move the issuer: tinyauth `TINYAUTH_APPURL=https://auth.markjour.com`, API
  `oidc.issuer`, and the Android `DEFAULT_ISSUER` constant in both app modules.
  The OIDC redirect URI is the custom scheme `dev.winnie.app:/oauth`, so it does
  not change; existing tinyauth sessions are invalidated by the host change and
  one re-login is expected.
- Rebuild the APK with `WINNIE_PUBLIC_URL=https://winnie.markjour.com`.
- Reuse the calendar relay watch: a five-minute public-path check that pushes
  an outage alert over ntfy.

### Phase 2 — hardening (optional)

- `limit_req` and `limit_conn` on the relay vhosts; keep the API's own login
  lockout and per-address budget as the second layer.
- Decide on end-to-end TLS: either accept that the relay terminates TLS and can
  read tokens and audio (owner-controlled VPS), or move to SNI passthrough with
  `stream`/`ssl_preread`, which requires restructuring the relay's 443
  listener and rules out per-path rate limiting.
- Keep the direct IPv6 path as break-glass: the app stores a user-editable
  server URL, so pointing it back at `eqr.hosts.d3v.cn` works if the relay
  fails.
- Second relay or provider as a fallback if external access becomes critical.

## 6. Things this plan must not pretend away

- **Single relay is a single point of failure.** One VPS, one IPv4. If Baidu
  Cloud blocks, bills or dies, external access dies with it.
- **The relay sees plaintext** at the nginx layer: bearer tokens, cookies,
  meeting audio. Acceptable only because the VPS is owner-controlled; the
  alternative is the SNI-passthrough variant above.
- **Meeting audio is WAV**, roughly 115 MB per hour (16 kHz, 16-bit mono). It
  uploads through the relay, so the relay's egress and bandwidth cap decide how
  long an upload takes. Do not put the camera stream or any bulk video through
  the relay.
- **ICP compliance**: mainland providers require a filing for a domain served
  on 80/443, and subdomains inherit the filed name. This is the reason both new
  names live under `markjour.com` and not under `d3v.cn`.

## 7. Cost

Assumptions, to be replaced by the VPS invoice:

- Egress on the relay is billed per GB; assume about ¥0.8/GB in Beijing.
- One hour of meeting audio per day is about 3.5 GB per month, under ¥5 per
  month of egress.
- Ordinary API JSON, SSE and WebSocket traffic is negligible by comparison.
- The binding limit is the instance's bandwidth package, not the GB price: a
  5 Mbps cap turns a 115 MB upload into a three-minute transfer.

A request cap and a monthly ceiling on the relay are still worth setting;
without them a runaway client or a stolen token can spend real money. The
existing per-address auth budget belongs to the API, not to the relay.

## 8. Open questions

1. Which clients actually fail today, and where: the owner's phone on mobile
   data, office Wi-Fi, or a third party? That decides whether one relay is
   enough and whether multi-user identity (Pangolin) is ever needed.
2. Does the mobile carrier hand the phone IPv6 at all? With Wi-Fi off,
   `https://test-ipv6.com` answers it in a minute; if the answer is no, the
   relay is the only fix for that network.
3. Is the relay's bandwidth package known? It sets the acceptable upload time
   for meeting audio.
4. Is TLS termination on the relay acceptable, or is end-to-end TLS a
   requirement? The answer picks Phase 2's shape.
5. Should `eqr.hosts.d3v.cn` keep its IPv6 path, or should every public name
   move to `markjour.com` in one step? Keeping both is more resilient but two
   sets of names to maintain.

## 9. Sources

Fetched 2026-12-12:

- frp — <https://github.com/fatedier/frp> (Apache-2.0, 111k stars, v0.72.1 on
  2026-12-11)
- rathole — <https://github.com/rathole-org/rathole> (last release v0.5.0,
  2023-10-01)
- chisel — <https://github.com/jpillora/chisel> (MIT, v1.12.0)
- Pangolin — <https://github.com/Fosrl/pangolin> (WireGuard-based, v1.28.3)
- Self-hosted tunnel comparison —
  <https://wowhow.cloud/blogs/self-hosted-ngrok-alternatives-cloudflare-tunnel-frp-tailscale-2026>
