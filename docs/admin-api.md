# Admin API and route authorization

The API is the authority on roles. The console may hide navigation for a normal
user, but every operator route checks the caller's role server-side on every
request. A cached role in the browser is UI state only.

## Roles

`users.role` is a short string, currently `admin` or `user`.

| Rule | Behaviour |
|---|---|
| First registration on an empty `users` table | `admin` |
| Later registrations | `user` |
| Existing database upgraded before this change | Oldest **active** user becomes `admin`; everyone else is `user`. If every existing user is inactive, nobody is promoted; set `role = 'admin'` manually once the account is reactivated. |
| Accounts disabled (`auth.enabled: false`) | The configured local user (`meetings.default_user_id`, or `local`) acts as `admin` |
| Last active administrator | Cannot be demoted or deactivated (`409`) |
| Caller's own account | Cannot be deactivated (`400`) |
| Password reset or deactivation | Revokes every session belonging to the target |
| No hard delete | Accounts are deactivated, never removed, in this iteration |

`UserRead`, `POST /api/v1/auth/register`, `POST /api/v1/auth/login` and
`GET /api/v1/auth/me` all return `role`. A role change applies on the caller's
next request because the session lookup reloads the user; it is not cached in
the token.

## User management

Mounted at `/api/v1/admin/users`; every route requires `admin` and returns `403`
for a normal user.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/admin/users` | List/search. Query: `q`, `role`, `is_active`, `limit` (1-200, default 50), `offset`. Returns `items`, `total`, `limit`, `offset`; each item has `id`, `username`, `display_name`, `role`, `is_active`, `created_at`, `updated_at`, `last_session_at`, `active_sessions`. |
| `POST` | `/api/v1/admin/users` | Create `{username, display_name?, role}`. Returns the user plus `temporary_password` once. |
| `PATCH` | `/api/v1/admin/users/{user_id}` | Partial update of `display_name`, `role`, `is_active`. Omitted fields are unchanged; explicit `null` clears `display_name`. |
| `POST` | `/api/v1/admin/users/{user_id}/reset-password` | Generate a password (returned once) and revoke all sessions. |
| `POST` | `/api/v1/admin/users/{user_id}/activate` | Activate the account. |
| `POST` | `/api/v1/admin/users/{user_id}/deactivate` | Deactivate and revoke all sessions. |

Responses never contain `password_hash` or a token. Passwords are generated
server-side, returned exactly once, and only an Argon2 hash is stored.

## Signed-in sessions

`GET /api/v1/admin/sessions` lists every bearer session that has not expired,
one row per device, newest activity first. Query parameters: `q` (username or
display name), `user_id`, `include_expired` (default `false`), `limit` (1-200,
default 50) and `offset`. Each item carries `id`, `user_id`, `username`,
`display_name`, `role`, `ip`, `user_agent`, `device`, `created_at`,
`last_used_at`, `expires_at` and `is_expired`. A normal account gets `403`.

`device` is a display label derived from the stored User-Agent ("Chrome on
macOS", "Android app"); `ip` is the address seen when the session was issued.
Neither is a credential, and no token or hash is ever returned. Sessions created
before the device columns existed keep `ip`/`user_agent` as `null` and show
"Unknown device" rather than a guessed value.

Only Winnie bearer sessions appear. The console's own edge login is a tinyauth
session, which stores the account and expiry but no device or address, so it is
not in this list; ending it happens at the auth portal. The console page is
**Administration → Sessions**.

A normal user also receives `403` for every route below, even when its feature is
disabled: the gate is a router-level dependency and runs before the endpoint can
answer `503`.

## Operator-only routes

| Area | Routes | Gate |
|---|---|---|
| Users | `/api/v1/admin/users*` | `admin_required` per route |
| Signed-in sessions | `GET /api/v1/admin/sessions` | `admin_required` on the route |
| AI registry | `GET /api/v1/ai/config`; `POST /api/v1/ai/vendors`; `POST /api/v1/ai/vendors/{id}/models/sync`; `PUT /api/v1/ai/vendors/{id}`; `POST/PUT/DELETE /api/v1/ai/integrations*`; `PUT /api/v1/ai/runtime`; `PUT /api/v1/ai/features/{feature}` | router-level `admin_required` |
| Gateway inspection | `GET /routes` | `admin_required` on the route |
| Document index proxy | `GET /api/v1/index/status`; `GET/PUT /api/v1/index/config`; `POST /api/v1/index/{search,build,skill}` | router-level `admin_required` |
| News | every `/api/v1/news/*` route (status, runs, drafts, sources, events) | router-level `admin_required` |
| Global usage | `GET /api/v1/usage/overview`; `GET /api/v1/usage/records`; `GET /api/v1/usage/balances`; `POST /api/v1/usage/balances/refresh` | router-level `admin_required` |
| Errors | `GET /api/v1/errors`; `GET /api/v1/errors/summary`; `GET /api/v1/errors/{id}`; `POST /api/v1/errors/{id}/status`; `POST /api/v1/errors/{id}/diagnose` | router-level `admin_required` |

The errors router is mounted even when `devloop.enabled` is false, and answers
`503 error collection is disabled (devloop.enabled is false)` — a 404 would look
like a broken deployment instead of a switched-off feature. A diagnosis with no
bound chat model answers `503 diagnosis is unavailable: no chat model is bound`. A
traceback names internal paths and data shapes, which is why the whole surface is
administrator-only rather than owner-scoped.

The AI and news routers are only registered when their feature is enabled, and
the index proxy only when `index.enabled` is true. When they are registered, the
gate is always present.

## Owner-scoped routes (any authenticated role)

These remain available to a normal user because they operate on the caller's own
data, not the instance:

- **Account** — `POST /api/v1/auth/logout`, `POST /api/v1/auth/password`,
  `GET /api/v1/auth/me`.
- **Meetings** — `/api/v1/meetings*` and
  `WS /api/v1/meetings/{meeting_id}/stream`; rows are filtered by owner.
- **Assistant / chat / tasks / skills** — `/api/v1/assistant/*`: chat,
  conversations, memory, document search, skills, tasks and task runs, gold,
  weather, and the local `/assistant/ui` page.
- **Phone** — `/api/v1/phone/*`; owner-scoped through `get_user_id`. These files
  were deliberately not modified by the user-management change.
- **Push** — `/api/v1/push/notifications`, `/status`, `/test` and
  `WS /api/v1/push/ws`; a device belongs to one account.

## Public routes

| Route | Why it is public |
|---|---|
| `GET /healthz`, `GET /readyz` | Liveness and readiness probes. |
| `POST /api/v1/auth/register` | Bootstrap. The first account can always register even when `auth.allow_registration` is false; later registrations are refused with `403`. Shares the per-address budget. |
| `POST /api/v1/auth/login` | Obtain a session. Per-address token bucket; a wrong password also freezes the address for 1, 4, 9, 16 ... seconds. The per-username lock still applies, so changing the username does not help. |
| `POST /api/v1/auth/oidc/exchange` | Redeem a tinyauth authorization code for a session (the Android app). Mounted only when `auth.oidc` is configured; shares the per-address budget. |
| `/{route}/{path}` | The model gateway's data plane. It authenticates with a Winnie gateway key, not a console session, and injects the supplier key stored in the AI registry; this is not a console surface and gating it on a session would break non-console clients. |

The credential routes share one token bucket per client address:
`auth.ip_rate_limit_burst` immediate attempts refilling at
`auth.ip_rate_limit_requests` per `auth.ip_rate_limit_window_seconds`.
Exhausting it answers `429` with `Retry-After`, as does retrying during a
failure freeze. The freeze length is the square of the consecutive failures
(`1, 4, 9, 16, 25 ...`), capped by `auth.ip_failure_backoff_max_seconds` and
forgotten after `auth.ip_failure_reset_seconds` of quiet or one successful
login. The address is the client Caddy forwards in `X-Forwarded-For`; a direct
loopback call is counted as `127.0.0.1`.

Gateway keys are managed through the console API. Every signed-in account sees
its own keys; `scope=all` is administrator-only:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/gateway/keys` | The caller's own keys plus the route names an allowlist may use. Keys carry id, label, owner, allowlist and times; never the secret or digest. |
| `GET` | `/api/v1/gateway/keys?scope=all` | Every account's keys. Returns `403` for a normal user. |
| `POST` | `/api/v1/gateway/keys` | Create a key owned by the caller; the response contains `secret` exactly once. An allowlist may only name configured routes. |
| `DELETE` | `/api/v1/gateway/keys/{id}` | Revoke a key the caller owns, or any key as an administrator. Another account's key answers `404`. The record stays for attribution; a second call is idempotent. |

## Deliberately not gated

- **Phone routes** stay owner-scoped. Another workstream owns
  `packages/winnie-phone/**`; changing its authorization is out of scope here.
- **Gateway data-plane routes** stay open (see the table above): a caller may
  reach them without a session, because a key is the credential there. Route
  inspection (`GET /routes`) is admin-only; key management is owner-scoped with
  an administrator override.
- **Meetings, chat, assistant tasks, skills and account** stay available to
  normal users by product decision; they are owner-scoped rather than global.

No operator router was too entangled to gate in this iteration.

## Known limits

- Deactivation and password reset revoke bearer sessions. An **already-open**
  push or meeting WebSocket authenticated only at connect and is not force-closed
  by the user-management endpoints; the same is true of logout today. The
  revoked token cannot be used to open a new connection.
- The last-administrator guard is checked and updated in one transaction, with a
  row lock on the active administrator rows on PostgreSQL. SQLite ignores
  `FOR UPDATE`; its writer lock still serializes the update, but the guard has
  not been stress-tested under concurrent SQLite writers.

## Accounts disabled

With `auth.enabled: false` there is no login, so every request is the trusted
local operator and `admin_required` treats it as `admin`. User-management
endpoints work when a database-backed runtime exists, which lets a local
deployment prepare accounts before turning login on. Without a database runtime
they return `503`; they never silently create a user.
