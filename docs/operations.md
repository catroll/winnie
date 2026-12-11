# Operations: services and lifecycle

This page is the authoritative list of processes the project can run, the
addresses they bind, and how to manage them locally. The API configuration
lives in `apps/api/config.yaml`; this page does not repeat it. The role model and
the admin/operator route inventory are in [admin-api.md](./admin-api.md).

## Service inventory

| Service | Default bind | Role | Needed for |
|---|---|---|---|
| **API** | `127.0.0.1:8000` (behind Caddy) | Model gateway, accounts, meetings, assistant, index proxy, admin API | Always |
| **Document index** | `127.0.0.1:8790` | `winnie-index` HTTP API and MCP: search, read, status, admin endpoints | Knowledge recall, console Knowledge page |
| **Admin console** | `127.0.0.1:5173` | Vite dev server for local development; the public console is the built `apps/admin/dist` served by Caddy | Browser management UI |
| **Room camera** | `127.0.0.1:8077` | `winnie-roomd`: the only process that opens `/dev/video0` — capture, retention, detection and MP4 replay; the API proxies it under `/api/v1/senses` | Console Camera page, Android Camera tab, Ciwo Monitor APK (CWM) |
| **arq worker** | no listening port | Background meeting jobs and retention cleanup | Only when `jobs.backend: arq` |
| **Redis** | `127.0.0.1:6379` | arq queue and job state | Only with the arq worker |
| **PostgreSQL** | `127.0.0.1:5432` | Production database | Optional; SQLite is the local default |
| **Caddy** | `:443` (public) | TLS for `eqr.hosts.d3v.cn`: built console at `/`, API at `/api`, WLB homepage at `/home` | Public access |
| **Radicale** | `127.0.0.1:5232` | CalDAV store for the `WLB 计划` collection | Schedule sync |
| **Calendar tunnel** | outbound SSH; remote `127.0.0.1:15232` | Reverse tunnel to the markjour nginx relay | Phone/Ubuntu CalDAV |
| **Schedule sync** | no port; 60 s timer | `winnie-calendar-sync`: reconciles week files with the collection | Schedule sync |

Notes:

- The **model gateway is not a separate process**. It is a capability mounted
  inside the API, so the same port serves `/{route}/...` and the Winnie routes.
  Its route table lives in that process, so one API worker owns the live table;
  a second worker sees a console change on its next restart. Gateway keys are in
  `data/gateway-keys.yaml` and are re-read by mtime, so they need no restart.
- The **Android app is a client**, not a service. It connects to the API at
  build-time `WINNIE_PUBLIC_URL` or the address entered on the login screen.
- **Push has no process of its own.** It is a capability inside the API: a
  durable table plus an in-process fan-out. One API worker is enough; more than
  one needs Redis pub/sub, because a publish reaches only the connections on its
  own worker (the backlog still delivers on reconnect). A reverse proxy must pass
  the WebSocket upgrade for `/api/v1/push/ws` (and
  `/api/v1/meetings/{id}/stream`).
- **Phone data has no process of its own.** The Android client uploads batches,
  the API stores them in the application database, and per-kind retention runs
  during each sync; there is no phone worker to supervise. Deleting a device's
  copies is an action on the phone screen or
  `DELETE /api/v1/phone/devices/{id}/data`; revoking the device needs
  `DELETE /api/v1/phone/devices/{id}` (see
  [phone.md](./phone.md#8-privacy-and-security)).
- **Mail has no process of its own.** It is a capability inside the API: the
  owner's SMTP/IMAP/POP3 account is read from `data/mail/<user_id>.yaml` on each
  operation, so a settings change needs no restart. Synchronisation is
  caller-driven — the console's **Sync mailbox** button or the assistant's
  gateway when the cache is older than 15 minutes — and it writes to
  `mail_folders` / `mail_messages` in the application database, which is why
  browsing mail needs the database and answers `503` without it. One sweep logs
  in once and visits every folder: 126 refused rapid per-folder logins at the
  TCP level (see [mail.md](./mail.md#sync-one-login-for-the-whole-mailbox)).
- **CalDAV and CardDAV share one public path and no port on this host.** Clients
  use `https://www.markjour.com/winnie-dav/`; nginx on `woodyhosted01` proxies
  the ICP-filed domain to an SSH remote forward at `127.0.0.1:15232`, which
  reaches Radicale on loopback. `/winnie-cal/` remains a calendar-only alias. `scripts/calendar-service.sh` installs the Radicale,
  tunnel and sync units; `scripts/calendar-relay.sh` provisions the remote
  account. The design and the security/cost review are in
  [schedule-calendar-sync.md](./schedule-calendar-sync.md).
- **Only Caddy on :443 is public.** API, index, console dev server and room
  camera all bind `127.0.0.1`. Caddy terminates TLS with the existing
  `*.hosts.d3v.cn` certificate, serves the built console, and proxies `/api/*`
  plus `/healthz`, `/readyz` and `/routes` to the loopback API. The public
  console is static files, not the Vite dev server; `5173` stays for local
  development and its `allowedHosts` list still rejects unknown `Host` headers.
- **API, index and admin have two supervisors.** `scripts/services.sh` detaches
  them as PIDs (`make start`); the tracked systemd user units run them with
  restart-on-failure and autostart at login (`make stack-service`). Only one may
  be active per service: each manager refuses to start or stop a service the
  other owns. See [systemd units for the stack](#systemd-units-for-the-api-index-and-admin).
- The **room camera is not part of `make start`**. It owns an exclusive USB
  device, has to survive a stalled stream and a reboot, and must not compete
  with a video call, so it runs as a systemd user unit instead of a detached
  PID. The unit is tracked in git; see [Room camera daemon](#room-camera-daemon).
- In production the admin console is built once (`make admin-build`) and served
  as static files by the reverse proxy; the Vite server on 5173 is development
  only. Caddy serves a *copy* at `/usr/share/caddy/winnie`, so a build is not
  live until it is copied: `make web-dist`. That needs no root because the
  directory is owned by the service account, and `make web-dist-check` compares
  the two so "I rebuilt it" cannot be mistaken for "it is deployed".

## Local lifecycle

The full local stack is the API, the index daemon and the admin console:

```bash
make start      # start API, index and admin in the background
make status     # service, port, state and PID
make stop       # stop them in reverse order
make restart    # stop, then start
```

`make start` detaches each process, writes logs under `.cache/logs/` and PID
files under `.cache/run/`, and waits for a health check before reporting
success. If a port is already owned by the matching service it is left alone;
if it is owned by another program, start refuses and stop refuses to kill it.

The same three services can run under systemd user units instead; see
[systemd units for the stack](#systemd-units-for-the-api-index-and-admin). The
two managers are mutually exclusive, and `scripts/services.sh` enforces that:
start defers to an active unit, stop refuses to kill a unit-owned process.

Individual services remain available in the foreground for development:

```bash
make api          # API with reload, logs in the terminal
make index-serve  # index daemon, logs in the terminal
make admin        # Vite dev server, logs in the terminal
```

The API reloader watches `apps/api` **and** every `packages/*/src`, so an edit in
a capability package is live without a restart. An edit to `apps/api/.env` is
not: the Make recipe sources that file into the shell that execs `uvicorn`, so
use `make restart SERVICES=api` after changing it.

## systemd units for the API, index and admin

API, index and admin can be supervised by systemd user units instead of
detached PIDs. The units are tracked in git; the checkout remains the source of
truth, and the install script is the only writer of the installed copies:

```bash
make stack-service          # render, install, enable --now all three
make stack-service-check    # diff installed units against git; non-zero on drift
make stack-service-status   # state, port and health
bash scripts/stack-service.sh restart api     # one unit, by name
bash scripts/stack-service.sh start|stop|status [api|index|admin]
```

| Unit | Service | Port | Installed copy |
|---|---|---|---|
| `winnie-api.service` | API | `127.0.0.1:8000` | `~/.config/systemd/user/winnie-api.service` |
| `winnie-index.service` | document index | `127.0.0.1:8790` | `~/.config/systemd/user/winnie-index.service` |
| `winnie-admin.service` | console dev server | `127.0.0.1:5173` | `~/.config/systemd/user/winnie-admin.service` |

The templates are `deploy/systemd/winnie-{api,index,admin}.service.in`. Edit the
template, run `make stack-service`, and `make stack-service-check` reports any
drift between the rendered unit and the installed one. Never edit the installed
copy by hand.

Operational notes:

- The API unit runs the production shape: **no `--reload`**, one worker. A code
  change needs `systemctl --user restart winnie-api` (use `make api` while
  developing); an `apps/api/.env` change needs the same restart. The index
  daemon still reloads its config file without a restart.
- Ports in the templates are the documented defaults. Changing one means editing
  the tracked template and reinstalling. The admin unit sets
  `VITE_API_PROXY_TARGET=http://127.0.0.1:8000`, the address the API binds and
  Caddy proxies to; the Makefile and `scripts/services.sh` default to the same
  loopback for the detached console. An install that still points at `[::1]`
  answers 502 through the dev proxy (see [LESSONS-api.md](./LESSONS-api.md),
  host family mismatch).
- Logs go to the journal: `journalctl --user -u winnie-api -f` (same for
  `winnie-index`, `winnie-admin`).
- `Restart=always` replaces `scripts/watchdog.py` for these three: systemd
  restarts a crashed process with a 2-second delay, and the start limit turns a
  crash loop into a failed unit instead of an endless retry. The watchdog now
  refuses a service a unit owns.
- A **user** unit starts at login, not at boot. This host is deliberately
  `linger=no` (the owner's decision, 2026-11-18): starting with a login session
  and stopping with the last one is intended, not a gap, so do not enable linger
  here. On a host where these must run before login, enable it there.
- To go back to detached-PID management, `bash scripts/stack-service.sh stop`
  (or `uninstall` to also remove the units), then `make start`.

## Room camera daemon

`winnie-roomd` is managed by systemd, not by `scripts/services.sh`, because a
detached PID cannot restart itself and the camera device is exclusive:

```bash
make senses                         # foreground, useful while developing
make senses-service                 # install/refresh the unit, enable --now
make senses-service-check           # does the installed unit still match git?
bash scripts/roomd-service.sh status
bash scripts/roomd-service.sh restart
```

The unit is `deploy/systemd/winnie-roomd.service.in`, rendered with this
checkout's absolute path by `scripts/roomd-service.sh install` into
`~/.config/systemd/user/winnie-roomd.service`. Edit the tracked template, then
run `make senses-service`; the script is the only writer of the installed copy,
and `senses-service-check` reports drift (`diff` of the rendered unit).

Operational notes:

- A user unit starts at **login**, not at boot. This host stays `linger=no` by
  the owner's decision (2026-11-18), so capture begins when a session opens and
  stops with the last one; that is intended here. Enabling linger is only for a
  headless host that must capture before anyone logs in.
- The daemon logs to `data/camera/roomd.log` (`StandardOutput=append:` in the
  unit), so the history survives journald rotation. It logs **one line per
  camera-state change** — `camera running`, `camera error: …` — rather than one
  per retry, so an outage is visible after the fact.
- A silent device is handled inside the daemon: if no frame arrives for
  `--frame-timeout` seconds (default 10), it closes ffmpeg and reopens the
  camera. `systemd` restarts the process only when the process itself exits.
- Current deployment uses the bed mask `--mask 0,0.28,0.55,1` in the unit's
  `ExecStart`. Change it there and re-install; `make senses ARGS=...` does not
  affect the service.
- Verify with `curl -s http://127.0.0.1:8077/health` (`{"ok": true, "camera":
  "running"}`) and `curl -s http://127.0.0.1:8000/api/v1/senses/status` (401
  without a token — the API is the only public door).

Useful overrides:

```bash
make start API_PORT=8010 ADMIN_PORT=5174 INDEX_PORT=8791
make start SERVICES="api index"          # skip the console
make stop  SERVICES="api"                # stop one service
make status
```

`SERVICES` defaults to `api index admin` in start order; stop walks it in
reverse. The API and index are independent, but the admin proxy and the API's
index client assume the default ports. If you move the index, update
`index.base_url` in `apps/api/config.yaml` as well as `INDEX_PORT`.

Logs and PID files:

```text
.cache/logs/api.log
.cache/logs/index.log
.cache/logs/admin.log
.cache/run/<service>.pid
```

`api.log` carries two kinds of line: uvicorn's access log (`INFO: <client> -
"POST /api/v1/phone/…/sync" 200 OK`) and the application's own records
(`2026-11-01 20:18:57,259 INFO winnie_phone.service phone sync user=… device=…
kind=location mode=incremental accepted=1`). The second kind is what says *what*
a request did — which phone kind it carried and how many rows it touched — and
it also holds every other capability's operational log, which was silently
dropped before `winnie_api.main._configure_logging` installed a root handler.
`WINNIE_LOG_LEVEL=DEBUG make api` lowers the threshold for a session; `httpx`,
`httpcore`, `sqlalchemy.engine` and `watchfiles` stay at `WARNING` so their
chatter does not bury those lines.

State and credentials on disk (all outside git except the database schema):

| Path | Mode | Holds | Notes |
|---|---|---|---|
| `data/winnie.db` | `0644` | Application database | SQLite default; PostgreSQL in production |
| `data/gateway-keys.yaml` | `0600` | Gateway key digests | Re-read by mtime |
| `data/mail/<user_id>.yaml` | `0600` | Mailbox settings **including the password** | Read per operation; `data/mail/` is gitignored |
| `mail_folders`, `mail_messages` | database | Cached headers, cursor and any opened body | Newest 300 per folder; `DELETE /api/v1/settings/mail` purges them |
| `apps/api/.env` | — | Deployment secrets (`AMAP_API_KEY`, the SMTP fallback, …) | Sourced by `make api`; a change needs a restart |

The mailbox file is the reason `data/mail/` must stay in `.gitignore`: unlike the
gateway keys it holds a real secret that can log in to the owner's mail.

`make start` needs:

- `uv` (or `apps/api/.venv`) for the API;
- `apps/admin/node_modules` and `npm` for the console;
- `~/.config/winnie-index/config.yaml` and the API venv for the index — run
  `make index-init` if the config is missing.

## Database and calendar snapshots

The task board lives in `data/winnie.db`, so that file is the only copy of the
cross-session task list. The calendar is not in it: `~/.local/state/winnie/radicale`
holds the CalDAV/CardDAV items and `data/schedule-sync` holds the bridge's
pairing, so a database-only snapshot restores an empty calendar. Both are taken
by the same daily unit:

```bash
make backup                  # snapshot the database now
make backup-restore-check    # restore the newest database snapshot in a scratch dir and compare row counts
make calendar-backup         # snapshot Radicale + the schedule-sync state
make calendar-backup-check   # restore the newest calendar snapshot in a scratch dir and round-trip an event
make backup-service          # install/refresh the units and enable the timer
make backup-service-check    # drift check against git
```

`scripts/backup-db.sh` uses SQLite's `.backup`, not a file copy: a copy taken
while the API has the database open can capture a torn write-ahead log and
restore corrupt. Snapshots land in `~/.cache/winnie-backup/<timestamp>/` and are
pruned after 30 days, newest kept.

`scripts/calendar-backup.sh` writes `<stamp>/calendar.tar.gz` and a `MANIFEST`
under `~/.cache/winnie-backup/calendar/`, pruned after 30 days. Radicale writes
each item through `os.replace`, so the archive holds whole resources even while
the service runs; `.Radicale.lock` and `.Radicale.cache` are excluded. The
CalDAV password is deliberately not in the archive (it stays in
`apps/api/.env`), so a restore onto another host also needs the password or a
fresh `make calendar-install`.

The timer fires at 03:10 with `Persistent=true`, so a missed run happens at the
next login instead of being skipped. `restore-check.sh` is the gate that keeps
this honest: it checks `PRAGMA integrity_check` and compares the row counts of
`projects`, `project_tasks`, `project_labels`, `project_task_labels` and
`project_task_comments` against the live database, exiting non-zero on a
mismatch. `scripts/calendar-restore-check.sh` does the same for the calendar:
it extracts the newest snapshot into a scratch directory, checks the bridge's
`PRAGMA integrity_check`, starts a throwaway Radicale on a free loopback port
from the tracked config, and proves a `PUT`/`GET`/`DELETE` round trip plus a
read of every restored item. It never touches the live store.

## Supervision and errors

The API records what it sees itself; a separate process covers the rest.

```bash
make watchdog          # supervise api,index,admin every 15s (Ctrl-C to stop)
make watchdog-once     # one pass, to check the wiring
make watchdog WATCHDOG_INTERVAL=10 WATCHDOG_SERVICES=api
```

`scripts/watchdog.py` polls each service's health endpoint, restarts a dead one
through `scripts/services.sh restart <name>` with an exponential backoff
(5s, 15s, 45s, 120s, 300s, then a 10-minute cooldown), and writes what it saw as
JSON lines into `data/devloop/spool/`. It writes to the spool rather than to the
API because the incident that matters most — "the API was down" — cannot be
posted to the API while it is down.

The API drains that spool every `devloop.detector.interval_seconds` and folds it
into the same incidents table as its own failures:

| Source | Caught by | Example |
|---|---|---|
| `api` | ASGI middleware | an unhandled exception, or any 5xx a handler returned |
| `log` | root log handler | an `ERROR` from any capability, including background tasks |
| `detector` | in-process poller | the index daemon or console not answering (it cannot see its own death) |
| `watchdog` | the spool drain | a service that died and was restarted |

Every failure is folded by fingerprint: one row per distinct failure shape, with
`occurrences` and `last_seen` moving on each repeat. `devloop.capture_client_errors`
is off by default — a 4xx is usually the caller's mistake and would bury a real
500. Resolved and ignored incidents are pruned after `devloop.retention_days`.

**Run the watchdog deliberately.** It treats "not answering" as "should be
running", so `make stop` while it is running will be undone. Stop the watchdog
first (Ctrl-C, or the systemd unit), then the stack. With the stack under
systemd units, supervision is `Restart=always` and the watchdog is unnecessary:
its `restart` goes through `scripts/services.sh`, which refuses a service a unit
owns, so a watchdog pass reports the refusal instead of fighting systemd.

The console shows all of it under **Administration → Errors**: open / last 24h /
total counts, a status and service filter, the detail panel with traceback and
context, and **Diagnose** — a read-only model call over a bounded evidence bundle
(the incident, `git status`/`git log`, the service's log tail, and a health
snapshot). A diagnosis never changes the repository; without a bound chat model
the button answers `503 diagnosis is unavailable: no chat model is bound`.

## Background jobs

The checked-in configuration uses `jobs.backend: inline`, so the API processes
meetings in the request and **no worker or Redis is needed**. With
`jobs.backend: arq`, start a worker separately (it has no port):

```bash
cd apps/api
uv run arq winnie_api.jobs.worker.WorkerSettings
```

`make start` deliberately does not include the worker: it needs Redis and a
configuration that actually uses arq, and starting it against an inline setup
would add a second consumer without a queue to consume. Use a supervisor or a
systemd unit for it in production.

## Public TLS front (Caddy)

`eqr.hosts.d3v.cn` is terminated by the host Caddy on `:443`; everything else
stays on loopback:

```text
:443 Caddy (TLS, *.hosts.d3v.cn certificate)
  -> /            built console (apps/admin/dist copied to /usr/share/caddy/winnie)
  -> /api/*      127.0.0.1:8000 API   (also /healthz, /readyz, /routes)
  -> /home/*     127.0.0.1:8080 WLB homepage (existing site, untouched)
```

The console document and `/api/*` also pass through the host tinyauth gate
(Caddy `forward_auth` to `127.0.0.1:3000`). A browser request is authenticated
at the edge and reaches the API with `Remote-User`; a request that carries its
own credential (`Authorization`, `x-api-key` or `x-winnie-key`) skips the gate,
so the phone app and gateway keys keep using the API's bearer auth. Every
route strips a client-supplied `Remote-*` header before an upstream sees it:
the API trusts that header from a loopback peer, so leaving it in place would
be an impersonation path. `/healthz`, `/readyz` and `/routes` stay ungated.

The API's trust check reads the transport peer, not `request.client`:
`scripts/serve-api.py` runs uvicorn with `proxy_headers=False`, and
`winnie_api.proxy.TransportAwareProxyHeaders` records the peer before rewriting
it from `X-Forwarded-For`. Do not re-enable uvicorn's `proxy_headers` (or the
`--proxy-headers` flag in `make api`): that rewrites `request.client` to the
browser's address and hides the loopback peer, so the edge identity stops
working even though Caddy sent `Remote-User`.

One identity wrinkle is deployment state, not code: `apps/api/config.local.yaml`
sets `auth.proxy_user_map: {catroll: admin}` because the owner signs in to
tinyauth as `catroll` while Winnie's single account (and gateway-key owner) is
`admin`. Drop the entry if the two names ever converge.

**The Android app signs in through the same tinyauth account.** It opens
tinyauth's `/authorize` in a Custom Tab, receives a one-time code on
`dev.winnie.app:/oauth`, and posts it to `/api/v1/auth/oidc/exchange`; the API
redeems the code over loopback and issues an ordinary bearer session. Caddy
exempts that one path from `forward_auth` (the request has no session yet),
while the `Remote-*` strip still runs on every upstream route. The client
id/secret live in the KeePass entry `主机/eqr/winnie-oidc`: tinyauth reads them
from `/etc/tinyauth/tinyauth.env`, the API from `apps/api/config.local.yaml`.
`sudo bash scripts/tinyauth-oidc-client.sh` registers the client and restarts
tinyauth; re-running it is a no-op.

The block is tracked in `deploy/caddy/winnie-console.caddy`; `scripts/install-caddy-winnie.sh`
copies the build, backs up `/etc/caddy/Caddyfile`, validates, reloads, and
restores the backup if validation or the reload fails. `/etc/caddy` is
root-owned, so installing needs sudo:

```bash
make admin-build                 # rebuild apps/admin/dist
make web-dist                    # copy the build into Caddy's web root
make web-dist-check              # does the served copy match the build?
sudo bash scripts/install-caddy-winnie.sh      # or: sudo make web-service
make web-service-check           # Caddy config drift; no root needed
```

The console is then `https://eqr.hosts.d3v.cn/` and the phone page
`https://eqr.hosts.d3v.cn/api/v1/assistant/ui`. Android builds should use
`WINNIE_PUBLIC_URL=https://eqr.hosts.d3v.cn` (the login screen also accepts the
URL by hand); the old `http://eqr.hosts.d3v.cn:8000` no longer listens.

Residual risks and limits: the Caddyfile is root-owned (the installer is the
only writer), the certificate is a copy under `/etc/caddy/certs` that acme.sh
does not currently refresh or reload automatically, and the edge has no WAF or
per-IP rate limit — the API's own login lockout (`login_max_attempts`) is the
brute-force control. Caddy's admin API listens on localhost only.

## Production shape

A single host with TLS runs:

```text
:443 Caddy (TLS, built console, /api to the API)
  -> 127.0.0.1:8000 API
  -> 127.0.0.1:8790 index (loopback only)
  -> 127.0.0.1:8077 room camera (loopback only)
  -> arq worker (no port) -> 127.0.0.1:6379 Redis
  -> 127.0.0.1:5432 PostgreSQL
```

Only the reverse proxy listens publicly; the API and console no longer bind a
wildcard. See [README](../README.md) for the remaining security caveat: HTTP on
the loopback and the development path are still cleartext.

## Diagnostics: the local microphone

A voice turn that fails is usually one of two questions: did the room reach the
microphone, and did the server turn it into text? The first one is measurable
without the app:

```bash
make audio-check                                  # speak when prompted
make audio-check ARGS="--play clip.wav"           # speaker -> room -> mic
make audio-check ARGS="--json --quiet 2 --speech 2"
```

`scripts/check-audio-input.py` records a quiet phase and a spoken phase from the
default capture source (`parec`, 16 kHz mono), then reports RMS, peak, DC offset,
clipping, 20 ms frame levels, the 300-3000 Hz band level and the share of power
per band, and writes both phases to `.cache/audio-check/` so they can be played
back. The pass/fail decision is taken in the speech band, because broadband RMS
cannot tell a voice from a hot input's own rumble.

Two limits worth knowing before reading its output:

- The browser's `echoCancellation`, `noiseSuppression` and `autoGainControl`
  change the numbers a lot — the console can read -80 dBFS where this script
  reads -20 dBFS. This is the hardware baseline; the app on top of it is a
  separate measurement.
- A capture chain at high gain (mic boost plus capture gain) makes an open input
  look loud, so a loud broadband number with an empty speech band means "nothing
  audible is connected", not "the microphone is sensitive". `alsamixer -c <card>`
  shows the boost; the script prints the card number.
