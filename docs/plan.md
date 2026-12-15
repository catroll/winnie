# Winnie project plan and status

Last updated: 2026-11-18.

This is the single high-level view of what Winnie is trying to become, how the
work is sequenced, and what is actually finished. Deeper material stays in the
linked documents: [meeting-notes design](./meetings.md),
[backlog](./todo.md), [decisions](./decisions.md) and
[projects](./projects.md).

Status values used below:

- **Done** — implemented and verified end to end.
- **Core done** — the main path works and is verified; hardening or a named
  validation is still open.
- **Partial** — some pieces exist, but the capability is not usable end to end.
- **Planned** — not started.

## 1. Product goal

Winnie is a personal assistant that belongs to its user. The user owns the
knowledge, chooses the models, and keeps the rules; Winnie is not a chat window
rented from a vendor.

The assistant is the product. The model gateway, meeting notes, accounts and
knowledge base exist to serve it. A capability is only useful if its data can
later be read, corrected and used by the assistant.

Success for the current phase:

1. Capture a meeting end to end: record, see live captions, get an accurate
   transcript, translate it, produce structured minutes, and write a Markdown
   note.
2. Keep every model call observable, replaceable and attributable to a route or
   provider.
3. Keep the resulting knowledge readable, editable, diffable and revertible.

## 2. Scope and principles

### In scope

- One self-hosted backend and one Android client, for one user or a small
  trusted group.
- File-first meeting transcription as the canonical accuracy path, with live
  captions as a provisional view while recording.
- Provider ports behind stable interfaces: ASR, translation, summarization,
  and the OpenAI/Anthropic gateway.
- A personal knowledge base whose source of truth is Markdown in Git.
- Local observability: request/response logs, usage records, health checks.

### Out of scope for now

- Multi-tenant SaaS, billing, quotas and a multi-tenant admin console. The
  single-user operator console in `apps/admin` is in scope.
- A Go BFF or a second independently deployed service.
- Speaker diarization, real-time translation of live captions, and mobile
  background recording before the current path is validated.
- Hosting vendor credentials on the phone. The Android app never sees them.

### Engineering principles

- **One backend, capability packages.** `apps/api` is the composition root;
  capabilities cannot import the host or each other.
- **One canonical transcript.** The file pipeline owns the final transcript,
  translation and minutes. Live captions are a separate, provisional view.
- **File-first before realtime.** Accuracy and failure recovery are easier to
  prove on a recorded file; live captions reuse the same final pass.
- **Verify by driving the real path.** Provider claims need a real request;
  UI claims need a running app or a real HTTP/WebSocket call.
- **Record decisions where they are made.** Provider choices, deliberate
  non-goals and limitations belong in `docs/decisions.md` or the relevant
  document, not only in a commit message.

## 3. Capability map

| Layer | Capability | Where it lives | Status |
|---|---|---|---|
| Assistant | Chat engine (`winnie-chat`) with web, document index, memory, scheduled-task and local-execution skills | `winnie-assistant` | Core done |
| Knowledge base | Markdown in Git: browse, edit, classify, version, search | `winnie-knowledge` note sink only | Partial |
| Meeting notes | File-first upload, ASR, language detection, translation, minutes, export | `winnie-meetings` | Core done |
| Meeting notes | Live captions while recording | WebSocket + Android recorder | Core done |
| News | Seven-stage pipeline from public sources to a sourced, reviewed draft and a digest | `winnie-news` + `apps/admin` News page + assistant skill | Core done |
| Phone data | Calendar, calls, SMS, contacts, notifications, location, apps and device info synced from the phone; assistant reads, creates calendar events on request and executes confirmed SMS writes | `winnie-phone` + `apps/android` + assistant skills | Core done |
| Push | Durable notification backlog, WebSocket stream to the phone, assistant reminder tool, scheduled-task and phone-command events | `winnie-push` + `apps/android` + `notify` skill | Core done |
| Mail | One mailbox per account: send, receive, an incremental local cache the console and the assistant read, configured in the console; the proactive email rung reads it | `winnie-mail` + console Settings and Mail pages | Core done |
| Proactive | Detection, policy, composition and tracked delivery of interventions the owner did not ask for | `winnie-proactive` + console inbox | Core done — Android action, alarm path and device run open |
| Client | Android sign-in, record, live captions, transcript, minutes | `apps/android` | MVP done |
| Console | Browser console: assistant chat — typed, streamed, or a voice conversation with spoken replies — conversation history, chat skills, meetings, transcripts/minutes, phone data, projects, the weekly schedule, scheduled tasks, news, mail and settings, AI providers, LLM usage, gateway routes, collected errors with a read-only diagnosis, account | `apps/admin` | MVP done |
| Accounts | Local users, Argon2id, bearer sessions, throttling, reset | `winnie-core/auth` | Done |
| Gateway | Byte-level OpenAI/Anthropic proxy, Winnie gateway keys, server-held vendor credentials, SSE, logs | `winnie-gateway` | Done |
| Gateway | Run new-api as the data plane, managed entirely from the Winnie console (deferred) | new-api + `apps/api` bridge | Planned — low priority ([plan](./newapi-gateway.md)) |
| Observability | Per-call LLM usage ledger, price-based cost estimates and provider balances | `winnie-core/usage` + `apps/api/usage` | Done |
| Schedule | Read and edit the owner's weekly Markdown schedule: days, events, times, tags, week-level items | `winnie-schedule` + `apps/api/schedule` + console Schedule page | Done |
| Schedule sync | Three-way sync between the weekly Markdown schedule, the phone calendar and the Ubuntu calendar through a self-hosted CalDAV hub, with a stable item UID, per-field merge, deletion guards and a visible conflict record | `winnie-calendar-sync` + Radicale + markjour CalDAV/CardDAV relay + Winnie app (on-demand) + GNOME Online Accounts | **Partial** — bridge, Radicale, tunnel, public relay and a real byte-identical round trip verified; Ubuntu client done, the phone moved from DAVx⁵ to an on-demand app sync ([design](./schedule-calendar-sync.md), [phone sync](./phone-calendar-sync.md)) |
| Projects | Several projects, each with tasks and groups, keys with older ids resolvable, labels, comments, search and a 30-day trash. Each project also carries three Markdown bodies (description, requirements checklist, roadmap), project-specific lessons as one file per lesson, and a list of memo documents for agent working memory, rendered and editable in the console and writable from `eqr-task`. This is the host's task board since 2026-12-08 | `winnie-projects` + console Projects/All tasks pages + `eqr-task` + the assistant's read-only `projects` skill | Done ([design](./projects.md), [migration](./projects-vikunja-migration.md)) |
| State | Owner state (`place`/`body`/`focus`/`availability`): signal ingest, TTL projections, the every-turn digest and a `state` skill | `winnie-state` | Planned |
| Senses | Room cameras and microphones: ambient detection plus `look`/`listen`/`speak` | Frigate + senses tools | Planned |
| Operations | Health/readiness, migrations, retention, inline/arq jobs | `apps/api` | Partial |
| Self-repair | Every failure collected into one incident, supervision of the local services, one read-only model diagnosis per incident; isolation, patch and a gated verified diff | `apps/api/devloop` + `scripts/watchdog.py` + console Errors page | Core done — L0/L1 shipped; L2 (repair) planned |

## 4. Milestones

| ID | Milestone | Exit criteria | Status |
|---|---|---|---|
| M0 | Foundation | Repository, capability packages, host composition root, Alembic baseline, Makefile entry points | **Done** |
| M1 | Model gateway | Every route path forwards unchanged; a Winnie key authenticates and the supplier key is injected; SSE passes through; paired ask/answer logs; live upstream test | **Done** |
| M2 | Accounts | Register/login/logout, opaque bearer sessions, per-user meeting isolation, login throttling, password change and host reset | **Done** |
| M3 | File-first meetings | Real bilingual meeting is recorded, transcribed, translated, summarized, exported and written as a note; retention and jobs verified | **Core done** — pipeline and live ASR work; long bilingual fixture and real LLM minutes still pending |
| M4 | Live captions | PCM stream, live caption UI, canonical file pass, foreground recording and reconnect | **Core done** — captions and final pass work; foreground service, reconnect and streaming usage records are open |
| M5 | Knowledge base | Markdown in Git is the source of truth; browse/edit/classify/version/search; notes are indexed and retrievable | Planned |
| M6 | Assistant | A reachable assistant that chats, searches, runs conversation-managed tasks and remembers from local files through the index | **Core done** — chat with streamed replies, search, index-backed recall, chat-managed tasks and the nightly memory tidy work; vector retrieval and an out-of-process worker are open |
| M8 | News production | A run over real sources groups reports into events, writes one sourced draft per event, reviews it and stops at a reviewed Markdown file; console and assistant operate it | **Core done** — end-to-end verified with the fake model; real-model quality, a worker-backed run and Markdown rendering are open |
| M9 | Phone data | The phone syncs every enabled scope on a schedule; the console shows it; the assistant answers questions from it, creates a calendar event without asking, and executes a confirmed SMS write on the phone | **Core done** — sync, query, console page, tools and the command queue are implemented and tested; a physical-device run and SMS delivery receipts are open |
| M10 | Push | A notification published on the server reaches the phone while it is idle, survives a reconnect from the backlog, and is used for reminders, scheduled briefs and phone-action results | **Core done** — stream, backlog, tool and Android service are implemented and tested; a device run, Redis fan-out and notification actions are open |
| M11 | Proactive assistance | A birthday on the phone becomes dated interventions at the configured stages, arrives over a channel whose delivery is tracked, escalates when unacknowledged, and appears in the digest; the same question in chat answers from the data with its source | **Partial** — engine, push/ntfy/email ladder, digest, console Inbox, acknowledgement (console, email/ntfy link, Android actions) and the optional model composer implemented and tested; the `winnie` alarm path, the deep link and a device run are open |
| M12 | State sensing | A signal ingest, TTL projections, the every-turn digest and a `state` skill answer "where am I", "what am I doing" and "did I sleep", each correct or `unknown` with a reason | Planned |
| M13 | Room senses | A camera and a room microphone feed the same signals without a vendor cloud, on an isolated VLAN, with encrypted storage and a visible indicator | Planned |
| M14 | Mail | One mailbox per account, send and receive, configured in the console; the proactive email rung reads it | **Core done** — send/receive, settings API, console page, the incremental message cache, the Mail page and the assistant's read-only `search_mail`/`read_mail` verified against 126 |
| M15 | Self-repair | A failure is detected and recovered, collected as an incident, diagnosed from evidence and — for a named narrow class — repaired as a verified diff the owner approves | **P0/P1 done** — the watchdog, the incident store, the Errors page and read-only diagnosis work; P2 manual repair and P3 patrol are planned in [self-repair.md](./self-repair.md) |
| M16 | Gateway on new-api | Clients call `/v1` on new-api with Winnie-issued tokens; channels and models are managed from the console; the old gateway is off | Planned — low priority, after phase 2 ([plan](./newapi-gateway.md)) |
| M17 | Projects | The owner keeps several projects, files tasks, and groups them — a software project uses a group as a version. Deleting a group keeps the tasks. Each project records its own requirements, roadmap and lessons so an agent can continue without the chat | **Done** — console (board, all tasks, project information), API, CLI, migrated board and the assistant's read-only skill; a gated write is the next increment ([projects](./projects.md)) |
| M7 | Production readiness | TLS, PostgreSQL, Redis worker, reverse proxy, backups with a restore rehearsal, deployment guide | Partial |
| M18 | Schedule sync | An item added, edited, moved or deleted in any of the Markdown schedule, the phone calendar and the Ubuntu calendar converges within one client interval plus one bridge cycle; a wipe is stopped by the deletion guard, a simultaneous edit is merged or recorded, and the week file stays byte-identical outside the changed lines | **Partial** — all server-side pieces deployed and verified, including the ICP-safe markjour relay; the phone and Ubuntu clients are connected, the phone now syncs on demand from the app instead of DAVx⁵, and the two-client acceptance run is recorded in [calendar-activation.md](./calendar-activation.md) |

Rows are grouped by delivery phase, which is why M12/M13 (planned) and M14
precede M7: production readiness closes the sequence, and an ID is allocated
when a milestone is defined, not by order.

**M9** adds the phone as a data source: the Android client uploads the scopes
its owner enables, `winnie-phone` merges them by device and record id, and the
assistant reads them through two skills. Writes are commands the phone claims
after the owner confirms them in chat; creating a calendar event is the one
write that submits itself, because a correction is one message away
([decisions](./decisions.md)).

**M11** is under way: the engine plans birthdays and work items, delivers
through a bounded ladder, and records whether the owner acknowledged. The
design, the evidence that the data was already present, and the delivery ladder
are in [proactive.md](./proactive.md).

The current phase is **phase 2, the knowledge base (M5)**. Phases 0 and 1 are
complete enough to build on: the gateway, accounts, assistant, meetings, news,
phone data, push, mail and the proactive engine are implemented and tested, and
self-repair reaches as far as detecting, collecting and diagnosing a failure.
What remains in phase 1 is validation on real hardware and real model keys
rather than new surface area. The full sequence is §8.

## 5. Completion by capability

### 5.1 Model gateway — Done

- Every path and method under `/{route}/` is forwarded unchanged; there is no
  per-endpoint handler and no protocol translation, so embeddings, models,
  count-tokens and future endpoints work without new code.
- Callers authenticate with a Winnie gateway key; the server injects the
  supplier key stored with that supplier in the AI registry. A Winnie key
  belongs to the account that created it, can be limited to a set of routes, and
  is revoked, never recovered.
- Keys live in `data/gateway-keys.yaml` (digest only, mode `0600`) and are
  managed on the console's API keys page, separately for each account.
- SSE streaming is passed through chunk by chunk; each ask/answer pair is
  recorded locally and every call is attributed to its key in the usage ledger.
- The client's `model` name is resolved through the published catalog: a virtual
  model (an id plus alias spellings) maps to one supplier model, so the gateway
  forwards the supplier's own id and refuses an unpublished name with `400`
  before a byte leaves the process. A key may override where a published name is
  served; the session record keeps both the asked-for and the upstream name.
  With an empty catalog the name travels through unchanged.
- Covered by `apps/api/tests/test_gateway.py`, `test_gateway_keys.py` and
  `test_ai.py`.

**Deferred replacement.** A later, low-priority direction replaces this data
plane with new-api: clients call `/v1` directly, new-api owns channels and
protocol conversion, and Winnie keeps the accounts, keys and console. The plan,
the feature parity costs and the reasons it is not scheduled are in
[newapi-gateway.md](./newapi-gateway.md) (M16).

### 5.2 Accounts — Done

- Argon2id password hashes; only a SHA-256 hash of the session token is stored.
- Sessions expire after `auth.session_ttl_days`; password change and host reset
  revoke every session.
- First account can always register; later registration is controlled by
  `auth.allow_registration`.
- Login throttling is per normalized username and returns `429` with
  `Retry-After`.
- Android stores the bearer token encrypted with a Keystore-held AES/GCM key.
- Covered by `apps/api/tests/test_auth.py` and the Android token tests.

### 5.3 File-first meeting notes — Core done

Working:

- Meeting CRUD, 16 kHz mono WAV upload, local storage with a size limit.
- Volcengine Doubao recording-file ASR 2.0 (`volc.seedasr.auc`), with the
  original + translated segment model.
- Script-based language detection when the provider omits a per-utterance
  label; short segments inherit their neighbour.
- OpenAI-compatible translation and structured-minutes adapters, including
  chunking/map-reduce for long transcripts.
- Transcript, minutes, regenerate, Markdown/TXT export, audio retention and
  delete.
- Markdown knowledge note sink (summary, topics, decisions, action items).
- Inline and arq job backends; PostgreSQL migration path and worker path have
  been rehearsed.
- Usage records for file ASR, translation and summarization.

Verified:

- Live Doubao file ASR returns segments for Mandarin and English.
- A real meeting recording (`你好。`) reached `ready` with one segment.
- Minutes and transcript endpoints returned `200`.

Open:

- A 10–30 minute bilingual fixture (Chinese, English, code-switching, names,
  numbers) has not been recorded; provider quality, timestamp drift and cost
  are therefore not measured.
- The current checkout no longer has `translator`/`summarizer` switches in
  `apps/api/config.yaml`. The real LLM adapters have passed a small live
  smoke test but are not enabled here; a real bilingual meeting with
  `openai_compatible` translation/minutes is still pending.

### 5.4 Live captions — Core done

Working:

- `WS /api/v1/meetings/{id}/stream` accepts 16 kHz mono PCM, authenticates with
  the bearer header (or `?token=` for browser clients), and checks meeting
  ownership.
- A Volcengine SAUC 2.0 adapter (`wss://openspeech.bytedance.com/api/v3/sauc/bigmodel`,
  `volc.seedasr.sauc.duration`) returns cumulative captions; the vendor key
  stays on the server.
- The Android recorder sends 100 ms frames while writing the WAV and shows
  provisional captions under the timer.
- Stopping uploads the same WAV and runs the file pipeline; the final transcript
  replaces the provisional text. A failed stream is a caption failure, not a
  lost recording.

Verified:

- A real stream produced `ready` → `你好` → `你好。` → `final`.
- A meeting created with `source=realtime` accepted the WAV and reached `ready`
  through the file pass.
- The WebSocket auth/ownership and fake-provider paths are covered by
  `apps/api/tests/test_realtime_stream.py`.

Open:

- Foreground-service recording and reconnect after a dropped socket.
- Streaming ASR usage is not written to `usage_records`, so the cost view only
  counts the file pass. A realtime meeting currently pays for two ASR calls.
- The live-caption build has not yet been run on a physical phone.

### 5.5 Android client — MVP done

Working:

- Sign in or create the first account; server address is editable and persisted.
- The username and password are remembered on request, sealed with a
  Keystore-held AES/GCM key, with a show-password eye and an explicit opt-out;
  the Account tab can forget the pair.
- A four-tab shell — Chat, Meetings, Phone, Account — with detail screens
  (meeting, recorder, conversation history, alerts) on top, and no title sharing
  its app bar with four text actions.
- Assistant chat with Markdown rendering (headings, lists, tables, fenced code,
  quotes, links), the cross-channel conversation history, and collapsed tool
  output. The open conversation resumes after a restart.
- A 5-second phone-data sync loop while the process is alive: each tick is a
  local change check against persisted per-scope tokens, only changed scopes
  are uploaded incrementally, and the slow/expensive scopes have their own
  cadences. The 15-minute WorkManager worker is the fallback when the process
  is killed.
- English and Simplified Chinese UI following the system locale, with
  per-app language on Android 13+ and a key/format parity test.
- Record 16 kHz mono PCM to a WAV, with live captions over the meeting stream.
- Meeting list, transcript with original + translation, structured minutes.
- Discarding a recording deletes the draft meeting; finishing keeps it.

Verified:

- JVM unit tests pass, including the API client, WAV header, ws:// URL
  derivation, the credential store, the remember-on-success rule, the
  5-second change-decision rules and the English/Chinese resource parity.
- Robolectric renders every new screen; the layout screenshots under
  `apps/android/app/build/screenshots/` are the only visual check available on
  this machine.
- The debug APK builds at
  `apps/android/app/build/outputs/apk/debug/winnie-debug.apk`.
- The file flow has been exercised from a physical phone against the LAN API
  (login, create, upload, transcribe); the first attempt exposed the missing
  server ASR key, and the same meeting reached `ready` after the key was fixed.

Open:

- Run the live-caption build and the chat/credential flow on the phone; the
  current build predates that run, and the remembered-password UI is only
  exercised under Robolectric.
- Foreground service, offline cache, export/share, token refresh, speaker
  labels, certificate pinning.
- Streaming chat replies; chat attachments.
- Voice wake: implemented (on-device keyword spotting, a hands-free turn and a
  transcription endpoint) but **not measured on a device** — wake rate, false
  accepts, battery and microphone contention are open, see
  [voice-wake.md](./voice-wake.md).
- Android voice output: replies are spoken by the platform's text-to-speech
  engine (a dictated turn's answer automatically, any reply from its speaker
  button, with a switch and four rates on the Account tab, and the wake service
  paused while speaking). Unit tested and screenshotted, but **not heard on a
  device** — the engine's voice choice, its Chinese pronunciation and whether the
  paused detector stops hearing the loudspeaker are open.
- Measure the 5-second loop's battery cost on a real phone and tune the
  per-scope cadences from the measurement rather than from intuition.
- Chinese copy review by a native speaker; the parity test only proves coverage.
- The meeting language is fixed to `zh` in the Android MVP.

### 5.6 Management console — MVP done

Working:

- AdminLTE 4 console in `apps/admin`, built with Vite, React and TypeScript; no
  separate backend service.
- Password sign-in through `/api/v1/auth/login`, session validation through
  `/api/v1/auth/me`, and sign-out through `/api/v1/auth/logout`.
- Dashboard: meeting count, configured routes, API version and readiness, and
  the five most recent meetings.
- Chat: a ChatGPT-like conversation with the assistant, plus the full history
  from every channel (console, phone page, API and scheduled task runs),
  filterable by channel. Any transcript can be reopened, including its tool
  blocks; a task-run record is read-only. Replies are streamed as the model
  writes them, so the bubble grows instead of showing a spinner. Markdown is
  rendered — lists, task items, fenced code, tables, links, quotes and
  emphasis — while the owner's own turn is shown as typed. A microphone button
  runs a hands-free voice conversation: the browser records 16 kHz mono WAV, the
  server transcribes it on the phone's ASR binding, the transcript is sent, and
  the reply is spoken with the platform's own voices before the microphone
  reopens. Any assistant message can be replayed from its speaker button, and a
  Voice / Rate menu picks the voice; a dictated turn is marked so the model
  answers for the ear.
- Meetings: paginated list; detail with stage, processing error, transcript and
  translations, structured minutes, Markdown/TXT export, minutes regeneration
  and deletion.
- News: pipeline readiness and bindings, the run list with stage badges and
  counts, the drafts a run produced with their review status, and the selected
  draft with its review and Markdown. A run is started from this page and polled
  while it is in flight.
- Phone data: a card per synced device with scopes, per-kind counts, device
  details, last sync and sync errors; per-kind tabs for calendar, calls, SMS,
  contacts, notifications, location and apps with a window, text filter and
  limit; a cross-kind search; the assistant action queue; revoke, restore and
  delete-server-data actions.
- Scheduled tasks: the assistant-created definitions with schedule, active or
  paused state, next and last run, last result and error, prompt, webhook target,
  ignored definitions and the scheduler's timezone. The page is read-only.
- Run history: every recorded execution, newest first, filterable by task and
  paged 25 at a time, with start time, duration, result, conversation id and both
  execution and delivery errors.
- Skills: the registered chat skills with title, description, tools,
  permissions, prompt instructions, availability and scheduled-run safety. The
  switch calls `PUT /assistant/skills/{name}`; the core skill is always on.
- AI suppliers: add, edit and delete suppliers (DeepSeek, OpenAI, Qwen,
  Anthropic, Volcengine), their APIs and model catalogs. The console groups
  endpoints under one supplier, so DeepSeek's gateway/API records do not read as
  three suppliers. Each feature selects a **model**; the supplier and its
  internal API are resolved from that model. The supplier model list is fetched
  with **Sync models** from its `/models` API, and vendor marks come from the WLB
  newicon catalog. This registry is the only model choice; `config.yaml` has no
  `llm`, `assistant.model`, `meetings.translator` or `meetings.summarizer`. A
  fresh registry leaves model features unbound; the owner adds a supplier
  API/model and binds them. Each
  OpenAI/Anthropic endpoint is independently a gateway route or an internal-only
  provider. Changing a binding takes effect on the next model call; adding a
  gateway endpoint adds its route immediately. A supplier's key is entered in
  the console and stored on its registry record — the page reports
  `api_key_present` and the last four characters, never the value — and a
  rotation takes effect on the next call with no restart; a keyless OpenAI
  endpoint is gateway-only and cannot serve an internal feature.
- Model runtime: shared timeout, token, temperature, retry and chunk limits live
  in the registry and are editable in the console; they apply to the next call.
- Gateway routes: protocol, upstream, API base and proxy paths from the AI
  provider registry (or from `config.yaml` when the registry is disabled).
- Errors: one row per failure shape with count, service, level and innermost
  application frame; filters by status, service and message; the detail opens
  the traceback, request context and — on request — a read-only diagnosis
  (component, `file:line`, cause, confidence, next steps). Nothing on the page
  writes, restarts or deletes.
- Account: profile, session expiry and password change. A password change
  revokes every session and returns to login with a notice.
- AdminLTE's own colour-mode control (light/dark/auto) and responsive sidebar.

Boundary:

- Read-and-operate for recordings and tasks: recording and audio upload stay in
  the Android client, and task creation/cancellation stays in the assistant
  chat. The console owns the AI provider registry and feature bindings, and
  writes through the API rather than editing files directly.
- Same-origin by default (Vite proxy in development, reverse proxy in
  production); the API has no CORS middleware.
- The bearer token is kept in `sessionStorage`, or `localStorage` with
  **Remember me**; it is never rendered or sent anywhere except the API.

Verified:

- `npm run build` passes TypeScript 7 and Vite 8.
- A real Firefox session against the API covered login, dashboard, meeting list
  and detail, transcript/minutes, export, regenerate, delete, routes, account,
  password change and re-sign-in, dark mode, the mobile sidebar, and redirect to
  login after the server session was revoked.
- The scheduled-tasks page was checked against a disposable assistant root with
  active, paused, failing and ignored definitions, in light and dark mode.
- The chat page was checked in Firefox against a disposable API and assistant
  root: sign-in, a new console conversation, the four-channel history and its
  filter, a task-run record with no composer, a transcript with a collapsed
  `web_search` block, light and dark mode, and a 390 px viewport with no
  horizontal overflow.
- A chat reply containing every Markdown construct was rendered and measured in
  Firefox against a fake model: heading, lists, task items, fenced code, table
  with alignment, quote, hard breaks, links, inline code and emphasis; a hostile
  reply's `<script>`, `onerror=` image and `javascript:` link stayed inert text;
  computed link and inline-code colours cleared 4.5:1 in both themes; the tool
  trace stayed a `<pre>`; and the owner's own turn kept its literal `**not
  bold**`.
- The AI suppliers page was checked in Firefox against a disposable API and
  registry: a fresh seed left model features unbound; DeepSeek's
  gateway routes were grouped under one supplier; the feature table exposed a
  single model selector (no provider column); model sync/editor, supplier
  icons, API create and the unbound state were exercised; the Model runtime
  card saved new limits; the Volcengine defaults, light and dark mode were
  captured at 1440×1200.
- A `version: 1` registry (combined route + internal LLM) was loaded and checked:
  the migration split it into `deepseek-openai` + `internal-llm`, cleared the
  route key/model, repointed the bindings and wrote `version: 2`.

Open:

- No committed frontend test suite; the browser checks ran against a disposable
  database copy.
- Production serving (reverse proxy plus SPA fallback) is documented in
  `apps/admin/README.md`, but no deployment configuration is checked in.
- The knowledge-base UI remains planned; this console now covers the assistant
  chat, meetings, scheduled tasks, AI providers, routes, mail, the schedule,
  phone data, errors and the account.

### 5.7 Knowledge base — Partial

- `winnie-knowledge` writes a Markdown note for finished minutes, with
  summary/decisions/actions only.
- The Git commit/versioning layer, browse/edit/classify/search UI, re-indexing
  and retrieval are not implemented. This is the next deliverable (M5); the
  sequence is §8.

### 5.8 Operations — Partial

Working:

- `/healthz` and `/readyz` (database and, when configured, Redis).
- Alembic migrations; `alembic check` is clean; upgrade/downgrade tested.
- Audio retention, session cleanup and standalone CLI jobs.
- `make start`, `make status`, `make stop`, `make restart` manage the API,
  index and admin console as one stack; `make api`, `make index-serve` and
  `make admin` remain foreground development commands. The same three run as
  tracked systemd user units with restart-on-failure and autostart at login
  (`make stack-service`, drift check `make stack-service-check`); the two
  managers refuse a service the other owns.
- Vendor keys are stored per supplier in the AI registry (`data/ai.yaml`) and
  mirrored into `packages/winnie-llm/.env` as a backup; `winnie-llm` is the only
  reader. `make api` loads the gitignored `apps/api/.env` for non-secret local
  settings such as the Android default URL.

Open:

- TLS termination is done (2026-11-18, `eqr.hosts.d3v.cn`); the gap is
  reachability: the phone path is HTTPS over IPv6 only, so an IPv4-only network
  cannot reach the API. Proposal: [remote-access.md](./remote-access.md).
- Production PostgreSQL + Redis deployment and a backup/restore rehearsal.
- Reverse proxy, deployment guide, structured per-stage logs and a cost view.
- The public domain's DNS still contains a stale `A` record (the LAN address);
  IPv6 is the verified path.

### 5.9 Assistant — Core done

Working:

- `POST /api/v1/assistant/chat` runs a bounded tool loop in
  `packages/winnie-chat`; the page at `/api/v1/assistant/ui` is phone-sized and
  needs no build step, and the console at `/chat` is the desktop surface.
- The same route answers server-sent events when the body carries
  `"stream": true`: `start` (so a new conversation has an id), `token`, `tool`,
  `done` and `error`. The assistant message is stored only on `done`, so a
  stream cut mid-sentence leaves no half reply in the transcript; there is no
  retry mid-stream. The JSON path is unchanged for the scheduler and the phone.
- The chat engine selects enabled skills and builds the system prompt from their
  instructions. Registered skills include core, web, weather, gold, documents
  (the local index), memory, tasks, news and local (files/commands); phone
  bundles appear when the phone service is configured. The registry persists
  enable/disable state in `skills/skills.json`; the assistant only creates the
  conversation and records the blocks.
- Local tools are opt-in and live in `packages/winnie-local`:
  `list_files`, `read_file`, `write_file`, `run_command` and `confirm_action`.
  File paths are confined to `assistant.workspace.root` and protected paths;
  overwrites carry the sha256 they read, are backed up and require a later
  explicit confirmation. Every non-whitelisted action gets one LLM review
  (the bound assistant.chat model, fail-closed) before it can become pending;
  whitelisted read-only operations skip the review and the confirmation, and run
  straight away. Commands run as the API user after review and confirmation and
  are audited under `.state/`; they are not sandboxed.
  Scheduled task runs get neither group.
- Each conversation records where it started (`channel`: `admin`, `web`, `api`
  or `task`); the console filters the history by channel and opens task runs
  read-only.
- Files live in `~/Documents/Mine/Winnie`: append-only conversations, profile
  notes per memory category, `tasks/tasks.json` and `tasks/runs.jsonl`. The
  directory is created on startup with a README explaining the layout.
- Recall is served by `winnie-index`: `search_documents` returns ranked hits
  with `path:line`, `read_document` revalidates before returning text. The
  assistant has no index of its own; the pinned profile digest is the only
  memory read in process.
- Memory is distilled from the conversation files with a per-conversation
  watermark, deduplicated, and written back with provenance.
- A nightly tidy pass (default 04:00, `memory.tidy.schedule`) merges
  near-duplicate notes and retires entries whose premise the owner corrected:
  deterministic comparison first, then one narrow model question per candidate,
  and the code refuses a merge that would drop a content character or a
  retirement that cannot be quoted verbatim. Every run copies the pre-image and
  the plan to `.state/memory-backups/`; `GET`/`POST /assistant/memory/tidy`
  expose the schedule, the last result and a manual run.
- Scheduled tasks are created, listed and cancelled **in conversation**
  (`schedule_task`, `list_tasks`, `cancel_task`); the model must confirm the
  schedule and content before creating one. Task runs cannot create tasks.
- Web tools: `web_search` (Bing RSS) and `fetch_page` (SSRF-guarded).
- The `weather` skill is on by default: `weather_forecast` answers weather
  questions in chat, and a deterministic daily watch (07:00) fetches Open-Meteo
  and records a notice (`source: weather`) only when the umbrella, clothing or
  severe-weather advice changed. The console's Skills page toggles the tool and
  the watch together.
- The `gold` skill samples gold-api.com every five minutes, keeps its own
  samples in `.state/gold.json`, and on a ≥1% hourly or ≥2.5% daily move records
  a notice (`source: gold`) and pushes the Winnie app through the same notifier
  as `notify_user`. The owner is resolved by the host (`cleanup` here). The
  manual check never pushes and never moves the schedule.

Verified:

- A live DeepSeek turn restated a daily 07:30 brief and waited; after "可以" it
  called `schedule_task`, wrote `tasks/tasks.json`, and reported the id and next
  run.
- `remember` wrote `profile/preferences.md`; the index build added the new
  `Winnie/` files, and a later question was answered with
  `Winnie/profile/preferences.md:7` after `search_documents` + `read_document`.
- A manual task run finished in 6.7 s, wrote a task-sourced conversation with
  tool blocks and one `runs.jsonl` line; after a restart the task, next run,
  conversations and profile survived.
- A live weather check returned in 0.9 s with the `rain` and
  `temperature_drop` advisories; the notice asked for an umbrella and an extra
  layer, and a real model turn called `weather_forecast` and cited Open-Meteo.
- A live gold check returned in 0.75 s at XAU/USD 3,876.40 with the rules and
  the first-run "history insufficient" message; a real model turn called
  `gold_price` and refused to invent a 24-hour change. The push is wired through
  the notifier (`push: true`); a real move has not occurred yet.
- A disposable service with a scripted model exercised the local tools:
  `read_file`/`write_file` worked, a command stayed pending until the next
  "确认" turn, and both audit files were written.
- The `winnie-local` suite covers the whitelist policy (paths, git options,
  path-qualified executables), reviewer JSON/timeout/error handling, redaction,
  whitelisted bypass, review allow/deny, and the fail-closed disabled path.
- `586 passed` in the backend suite.
- A real socket returned chunked SSE with `start`/`token`/`done` and the right
  headers; a real DeepSeek turn arrived in three chunks, the first at 0.55 s.
- The tidy pass ran against a copy of the real profile with the configured
  model: it tried to collapse three separate appointment days into one line and
  the content guard refused it, writing nothing.

Open:

- The scheduler lives in the API process, so tasks do not run while the API is
  down; a separate worker is the next step for true 24/7 behaviour.
- Vector retrieval would grow a dense tier in the index, not in the assistant.
- A task cannot be edited or paused yet; cancel and recreate is the current path.
- Commands are not sandboxed: they run as the API user. A bubblewrap/firejail or
  container sandbox is the next hardening step.
- The LLM reviewer reuses the bound assistant.chat model; a separate reviewer model is a
  follow-up.
- Scheduled task runs deliberately have no file or command tools; there is no
  human turn to confirm them.

### 5.10 News production — Core done

Working:

- Seven stages behind versioned JSON contracts: material, clean, aggregate,
  search, generate, review, digest.
- RSS, Tencent hot list and tophub collectors with per-source failure isolation
  and a one-hour cache; a failing source is reported, never fatal.
- Rule filtering before any model call; extraction as a second filter; hard
  aggregation conflicts (type, location, time) decided without a model.
- Event store as a JSON file with indexes rebuilt on load; articles are never
  attached twice.
- Sourced drafts: invented URLs are removed, the writer may cite only input
  URLs, and a number that appears nowhere in the material fails review.
- Bounded generate/review loop, then `needs_human`; run status `done`,
  `partial` or `failed` with per-stage status and counts.
- Three AI bindings (`news.extract`, `news.write`, `news.review`), one search
  provider shared with the assistant, and a deterministic offline model.
- Console News page (run list, stage badges, drafts, review, Markdown) and an
  assistant `news` skill that is scheduled-safe.

Verified:

- A real run over two RSS feeds with the fake model: 60 materials, 10 cleaned,
  10 events, 10 drafts, 10 passing reviews.
- The console page in headless Firefox: sign-in, run table, draft list, review
  and Markdown for a selected draft.
- 81 package tests and 205 API tests, including an API-level run and the
  assistant tool path.

Open:

- A real writing model has not been run over a full batch; draft quality and
  cost are unmeasured.
- A run executes in the API process; a restart leaves its record `running` and
  the `arq` backend does not move news yet.
- Rare Markdown (footnote references, embedded HTML blocks) renders as visible
  text instead of richly; that is the shared renderer's deliberate trade, not a
  missing sanitizer.
- Publication is out of scope: the pipeline ends at a reviewed file.

### 5.11 Phone data — Core done

Working:

- `winnie-phone` stores devices, per-kind sync state, calendar events, calls,
  messages, contacts, ambient signals (notifications, location, apps) and
  deferred commands in the application database.
- A device registers once with a stable client key; batches are upserted by
  `(device, external_id)` and deletions are soft. Full snapshots are supported
  for calendar, contacts, apps and device info, with an optional time window
  for calendar so a 12-month sync never deletes older history.
- The Android client reads calendar, call log, SMS, contacts, notifications,
  one location fix per sync, installed apps and a device profile. Each scope is
  an explicit opt-in with its own permission; nothing syncs by default.
- WorkManager runs the periodic sync (30 minutes by default, 15 minimum) and
  debounced one-shot syncs follow content changes and new notifications.
- The assistant has a read skill (`phone`) and a write skill (`phone_write`).
  Creating a calendar event submits directly and reads the event back (title,
  local start–end, place) for correction; update, delete and SMS stay proposed,
  expire unconfirmed, and are executed by the phone on its next sync with the
  result reported back. The split is a module constant checked where the write
  happens, not prompt wording. The prompt also carries a small digest: last sync,
  next 24 hours, unread SMS, missed calls today.
- A phone screen in the app shows consent, per-scope permission state, sync
  status, server counts and a confirmed delete-on-server action.
- Server-side retention is per kind and runs on every sync.

Verified:

- `apps/api/tests/test_phone.py` covers registration, every upload kind,
  incremental and full sync semantics, the calendar window, text truncation,
  search, retention, wipe, cross-account isolation, revocation, the command
  lifecycle and expiry.
- `apps/api/tests/test_phone_tools.py` covers tool formatting, proposals,
  confirmation, unattended calendar creation, the prompt digest and the
  scheduled-turn exclusion.
- Android unit tests cover the wire contract, cursor mapping for SMS/calls/
  calendar, preferences, the notification buffer and a Robolectric render of
  the consent screen. The debug APK builds.

Open:

- No run on a physical phone: permission flows, vendor calendar providers,
  notification access and background location are unverified on a handset.
- The console cannot edit a synced record; the phone owns the data.
- SMS edits/deletions on the phone are not propagated; recurring events sync as
  one row with an RRULE rather than expanded instances.
- MMS, attachments and delivery receipts are out of scope.

### 5.12 Push — Core done

Working:

- `winnie-push` stores every event before delivering it: `seq` cursor, optional
  device target, TTL for control messages, retention. A reconnecting client
  replays what it missed; the socket is an accelerator, not the contract.
- `WS /api/v1/push/ws` serves the backlog and live events with auth, heartbeats
  and device filtering; REST endpoints provide the same backlog and a test
  notification.
- The assistant's `notify_user` tool and `notify` skill send reminders, and a
  scheduled task pushes its brief (opt-out with `assistant.tasks.notify_results`).
- Approving a phone command publishes a `sync` control event, so the phone
  executes it in seconds instead of waiting for the periodic sync; the result
  publishes a `phone_command` notification.
- The Android client runs a foreground service with type `specialUse`, reconnects
  with backoff, restarts after a reboot, uses two notification channels, and
  shows connection, permission and server state on an **Alerts & background**
  screen with a test button.

Verified:

- `tests/test_push.py` covers REST publish/backlog, a live WebSocket, auth,
  device targeting, expiry, retention and the phone-command events.
- `tests/test_notify_tools.py` covers the tool, its error paths and the skill's
  scheduled-run availability.
- Android tests cover frame parsing, routing, preferences, the REST contract and
  a Robolectric render of the screen.
- A real uvicorn process plus a real WebSocket client received a live
  notification, a device-targeted `sync`, a `phone_command` result, and the
  backlog after a reconnect.

Open:

- No physical-device run: Doze, vendor task killers and the notification
  permission flow are unverified on a handset.
- In-process fan-out only; multiple API workers need Redis pub/sub.
- No notification actions, quiet hours or deep link into a conversation.
- The gold watcher publishes through the assistant notifier; meetings, news and the weather watcher still do not.

### 5.13 Mail — Core done

Working:

- `packages/winnie-mail` owns one mailbox per account: SMTP send and IMAP
  receive, with the account in `data/mail/<user_id>.yaml` (mode `0600`) read
  fresh on every operation.
- The console's **Settings** page edits the account and runs a send and a
  receive test; the API exposes get, put, test and messages under
  `/api/v1/settings/mail`.
- The proactive `email` rung is built from the same mailbox and is registered
  only when a saved account can send, so an empty form does not add a rung that
  fails on every item; the old environment settings remain a fallback.
- Verified against the owner's 126 account: the SMTP and IMAP tests returned
  `ok`, and the ten newest INBOX messages decoded with subject and sender.
- Recent mail is mirrored into `mail_folders` / `mail_messages`: one sweep of all
  24 folders read 664 headers (the newest 300 per folder) in 3.6 s, the second
  read 0 new in 2.4 s, and a body is downloaded on first open, marks the message
  read, and is cached with both its HTML and its raw source. The cursor is per folder
  (`uid_validity` + `last_uid`, POP3 `UIDL`), so a sweep is incremental.
- The console's **Mail** page lists folders, searches the cache and opens a
  message; the assistant has `search_mail` / `read_mail` over the same cache and
  answered a live chat turn from it. Both are read-only: there is no send tool.

Open:

- The cache window is the newest 300 per folder; attachments and a background
  polling loop are not implemented, and HTML is rendered in a sandbox rather
  than sanitised.
- No filters, rules or moving messages between folders.

## 6. Verification snapshot

| Check | Command or path | Result |
|---|---|---|
| Backend suite | `cd apps/api && .venv/bin/python -m pytest -q` | **586 passed** |
| Live assistant chat | DeepSeek + Bing RSS + `weather.com.cn` | Answer with a source URL in 3.0 s |
| Memory distillation | `POST /api/v1/assistant/memory/distill` | One fact written to `profile/preferences.md` |
| Assistant memory recall | `search_documents` + `read_document` through `winnie-index` | Cited `Winnie/profile/preferences.md:7` |
| Tasks created in chat | DeepSeek turn, confirmation, `schedule_task` | `tasks/tasks.json` with model-written prompt and next run 07:30 |
| Task execution | Manual run of the chat-created task | 6.7 s, `ok`, task conversation and one `runs.jsonl` line |
| Weather watch | `POST /api/v1/assistant/weather/check` + Open-Meteo | 0.9 s; rain + temperature drop; notice conversation `source: weather`, assistant-only opening block |
| Weather in chat | DeepSeek turn asking about tomorrow | called `weather_forecast`; umbrella and clothing advice with the source |
| Weather feature toggle | `PUT /api/v1/assistant/skills/weather` | removed and restored the tool and watcher; state persisted in `skills/skills.json` |
| Gold price check | `POST /api/v1/assistant/gold/check` + gold-api.com | 0.75 s; XAU/USD 3,876.40; rules and the first-run history note |
| Gold in chat | DeepSeek turn asking about the price | called `gold_price`; quoted the price and refused to invent a 24-hour change |
| Gold push wiring | `GET /api/v1/assistant/gold` | `push: true`; the notifier used by `notify_user`, already reached for `cleanup` by the app's push test |
| Live file ASR | Doubao recording-file 2.0 on real audio | `ready`, one segment |
| Live streaming ASR | Doubao SAUC 2.0 via the WebSocket | `ready` → partial → `你好。` → `final` |
| Realtime final pass | `/meetings/{id}/audio` + `/transcribe` on a `realtime` meeting | `uploaded` → `ready` |
| Android JVM tests | `./gradlew testDebugUnitTest` | Passed |
| Android APK | `make android` | `winnie-debug.apk` built |
| API liveness | `curl http://[::1]:8000/healthz` | `{"status":"ok","version":"0.1.0"}` |
| Admin console build | `cd apps/admin && npm run build` | TypeScript + Vite build passed |
| Admin console flows | Firefox against a disposable API copy | Login, meetings, export/regenerate/delete, routes, account, password change, dark mode, mobile, revoked session passed |
| Admin scheduled-tasks page | Firefox against a disposable assistant root | Active, paused, failing and ignored definitions rendered with schedule, next/last run, error and prompt; run history filtered by task, paged newest first, with errors and unreadable lines; light, dark, mobile and empty states passed |
| Admin chat page | Firefox against a disposable API and assistant root | Login, new console conversation, four-channel history and filter, task record read-only, tool trace, light/dark, 390 px mobile; no horizontal overflow |
| Chat streaming | `curl -N` against the real socket with `"stream": true` | `text/event-stream` with `start`/`token`/`done` and `X-Accel-Buffering: no`; a real DeepSeek turn in three chunks, the first at 0.55 s |
| Memory tidy | `POST /assistant/memory/tidy` on a copy of the real profile | the model's attempt to collapse three appointment days was refused by the content guard; pre-image and plan written under `.state/memory-backups/` |
| Admin errors page | Firefox against a throwaway API | Counts, status/service/message filters, table, traceback, request context and diagnosis in both themes; **Diagnose** without a bound model showed the API's `503` |
| Local assistant tools | Disposable service with a scripted model | `read_file`/`write_file`; command pending until the next "确认" turn; file and command audit lines |
| Local LLM review | `winnie-local` test suite | Whitelisted reads skipped the reviewer; non-whitelisted write/command allowed or denied; malformed JSON, timeout and provider errors denied; denied actions changed nothing |
| Chat engine and skills | `winnie-chat` and API tests | Registry persistence and duplicate rejection; enabled-only schemas and prompt; disabled-tool rejection; scheduled filtering; skills list/toggle/persistence |
| Admin skills page | TypeScript/Vite build + Firefox production preview | Page typechecks and builds; seven skills listed with instructions; unavailable index and always-on core; web toggle persisted; light/dark/mobile |
| Admin AI suppliers page | Firefox against a disposable API and `ai.yaml` | Fresh seed left model features unbound; DeepSeek gateway routes were grouped under one supplier; added a model through **Models**; created `ui-llm`, rebound `assistant.chat` (`source=admin`), deleted it and the feature became unbound; saved Model runtime limits; Volcengine defaults, light/dark captured |
| AI registry migration | `pytest` against hand-written v1/v2/v3 files | v1 split into gateway + internal API; v2 grouped under suppliers and collected models; v3 converted bindings to `{vendor, model}`; v4 removed the fake supplier; rewritten `version: 5` |
| News pipeline | `pytest packages/winnie-news/tests` | 81 passed; six stages, fake model, file store, retry and duplicate-attach paths |
| News run end to end | Throwaway API + two real RSS feeds + fake model | 60 materials → 10 cleaned → 10 events → 10 drafts, all reviews passed |
| Admin news page | Firefox against the same disposable API | Sign-in, run table, stage badges, draft list, review and Markdown rendered; no console errors |
| Usage recording | Synthetic OpenAI-compatible upstream through the gateway (`WINNIE_CONFIG=.tmp/usage-e2e/config.yaml`) | 6 real gateway calls (4 ok, 500, 401) plus 12 seeded historical records: 18 calls, 131.71K tokens, `0.0410 USD`, 16 priced / 2 without usage |
| Admin LLM usage page | Firefox against the same disposal API | Period switch, metrics, balances (not-exposed and missing-key states), by-day/by-feature/by-model tables, feature filter (8 gateway calls), detail row without column resize, price table, light/dark and 500 px width with no page overflow |

Not yet verified:

- A clean live-caption run from the installed APK on a physical phone.
- A long bilingual meeting with real LLM translation and minutes.
- TLS, public-domain routing and a production backup/restore.

## 7. Known gaps and risks

| Gap | Impact | Next action |
|---|---|---|
| Two ASR calls per realtime meeting | Double provider cost; streaming usage is invisible | Add streaming usage records; alternatively make the file pass configurable |
| Cleartext HTTP/WS on a public IPv6 domain | Tokens, audio and transcripts cross the network unencrypted | Terminate TLS before real use; narrow the Android network-security config to that domain |
| No foreground service / reconnect | Backgrounding or locking the phone stops recording and captions | Foreground service with a persistent notification; reconnect with bounded retry |
| Current translation/minutes may be unbound | No fake supplier ships; a fresh registry has no model | Bind those features to a supplier model on the AI suppliers page; tune timeouts in Model runtime; run a real bilingual meeting |
| No long bilingual fixture | Provider quality, timestamps and cost are unmeasured | Add a local-only 10–30 minute fixture and an evaluation harness |
| Cost estimates need a hand-maintained price table | A stale or missing price shows as unpriced; peak/off-peak vendor rates are not modelled | Prefer provider-reported costs, keep the table small, review it when a vendor changes prices |
| Knowledge base is only a note sink | Minutes cannot yet be browsed, corrected or retrieved | M5: Git write, index, browse/edit/search |
| Admin console has no automated tests | Its flows are only checked manually | Add a Vitest/Playwright suite when the console grows beyond these pages |
| SQLite + inline jobs in the current checkout | Not a production topology | PostgreSQL, arq worker, reverse proxy, backups |
| Stale domain `A` record | IPv4 to the domain can resolve to a different host | Remove it or set it to the LAN address; verify the router's inbound rules |
| News drafts are only as good as the writer model | Tests use a deterministic test model; real quality is unmeasured | Bind `news.write` to a real model and compare the same batch; tune prompts and review rules |
| A news run is not worker-backed | A restart loses an in-flight run and leaves its record `running` | Move runs into the arq worker and add a recovery sweep |
| No speaker diarization or export/share on Android | Limited usefulness for multi-speaker meetings | Follow-ups after M4 hardening |

## 8. Development plan

The sequence, not the backlog. Each phase is a checkable deliverable, and a
later phase depends on the data model and index the earlier one builds.

| Phase | Milestones | Status | Exit criteria |
|---|---|---|---|
| 0 — Foundation | M0, M1, M2 | Done | Packages, host, migrations, gateway and accounts verified |
| 1 — Capabilities | M3, M4, M6, M8, M9, M10, M11, M14, M15 | Core done | Each capability works end to end; device runs, real-model quality and the M11 alarm path open |
| **2 — Knowledge base (next)** | M5 | Planned | A note is browsed, edited, reverted and searched; a chat answer cites a line of it |
| 3 — Senses | M12, M13 | Planned | State answers carry freshness; a room event reaches the assistant without a vendor cloud |
| 4 — Release | M6 remainder, M7 | Partial | A worker runs out of process; a clean deploy is backed up and restored |

Phase 1 is complete enough to build on. The gateway, accounts, assistant,
meetings, news, phone data, push, mail and the proactive engine are implemented
and tested; what remains there is validation, and none of it blocks phase 2.

### Phase 2 — knowledge base (M5), next

- Git-backed Markdown: a per-user repository (or directory tree); every write is
  a commit whose message records the source (`ui-edit`, `auto-extract`,
  `reindex`).
- Browse, edit, classify and tag in the console; version history and diff;
  revert then re-index.
- A derived vector index aligned to Git HEAD and served through `winnie-index`;
  automatic single-category + multi-tag classification with a low-confidence
  `unsorted` bucket.
- The meeting note sink and the assistant's memory files become ordinary
  knowledge documents without changing their on-disk format — the finished
  meeting note is the first real document this phase is tested on.

Exit criteria: the meeting note is browsed, edited, reverted and searched in the
console, and a chat answer cites a knowledge line it was built from.

### Phase 3 — senses (M12, M13), after phase 2

- `packages/winnie-state`: ingest, TTL projections (`place`, `body`, `focus`,
  `availability`), the every-turn prompt digest, and a `state` skill. The phone
  `motion`/`screen`/`place` scopes and the PC agent come first
  ([state.md](./state.md) §9 P0); the Health Kit sleep spike runs as a gate
  before anything is built on it.
- Room cameras and microphones stay behind their own gates
  ([senses.md](./senses.md) §8, §10): no vendor cloud, isolated VLAN, encrypted
  storage, a visible indicator, no bathroom or bedroom camera.
- Both remain proposals until the owner answers [state.md](./state.md) §10; the
  answers gate the first collected signal.

### Phase 4 — release (M6 remainder, M7)

- M6 remaining: vector retrieval in the index, an out-of-process worker, task
  editing.
- M7: TLS, PostgreSQL, Redis/arq, reverse proxy, backups with a restore
  rehearsal, deployment guide and structured logs.

### Deferred — gateway on new-api (M16, low priority)

Not part of phases 0–4. The in-process gateway works; moving the data plane to
new-api trades byte-level transparency for protocol conversion, channel
management and per-channel retries. The decision and the executable plan are in
[newapi-gateway.md](./newapi-gateway.md); the backlog entry is P4 in
[todo.md](./todo.md). It should not start before phase 2 is delivered.

### Cross-cutting backlog

Not a phase; picked up when a device or a real model key is available. The full
list is [todo.md](./todo.md).

- Device runs: M4 live captions with a foreground service and reconnect, M9
  phone permission flows, M10 push under Doze, M11 proactive acknowledgement,
  the voice wake word.
- Validation: the M3 bilingual fixture with real translation and minutes, the M8
  real-model news comparison.

## 9. Running and verifying

```bash
# Full local stack: API 8000, index 8790, admin 5173
make start
make status
make stop
make restart

# Foreground single service
make api
make index-serve
make admin

# Android debug APK
make android

# Tests
cd apps/api && .venv/bin/python -m pytest -q
cd apps/android && ./gradlew testDebugUnitTest
```

The default `SERVICES` is `api index admin`; stop runs in reverse order. Logs
and PID files live under `.cache/logs/` and `.cache/run/`. The arq worker is
not part of the default stack because the checked-in configuration uses inline
jobs; see [operations](./operations.md).

Local settings are in `apps/api/.env` (gitignored):

- `WINNIE_PUBLIC_URL` — build-time default server address for the APK.

Vendor keys are stored per supplier in `data/ai.yaml` (gitignored, mode `0600`)
and set on the console's AI providers page; `packages/winnie-llm/.env` is a
mirrored backup of the same values:

- the `volcengine` supplier's key — file and streaming Doubao ASR;
- the `deepseek` supplier's key — only needed when a feature is bound to it.

A key change needs no restart: the next model call reads the new value, and the
running API refreshes its gateway credential at the same time. Editing
`apps/api/.env` still needs `make restart`; `uvicorn --reload` watches Python
files, not environment files.

## 10. References

- [README](../README.md) — product overview, quick start, security notes.
- [Operations](./operations.md) — service inventory, ports, lifecycle and
  production shape.
- [Meeting-notes design](./meetings.md) — domain model, API, provider
  interfaces, delivery phases.
- [Backlog](./todo.md) — concrete, prioritized follow-ups.
- [Usage ledger](./usage.md) — what is recorded, token normalization, prices,
  provider balances and limits.
- [Decisions](./decisions.md) — provider, storage, Android and live-caption
  rationale.
- [Android client](../apps/android/README.md) — build, run, tests and
  limitations.
