# Winnie TODO

Prioritized follow-ups for the personal-assistant backend. Keep entries concrete
enough to start without re-reading the design. The milestone view and completion
status are in [plan.md](./plan.md).

## P0 — M5 knowledge base (the next phase)

> Phase 2 of [plan.md](./plan.md) §8. Exit criterion: a finished meeting note is
> browsed, edited, reverted and searched in the console, and a chat answer cites
> a line it was built from.
>
> The note sink moved to `~/Documents/Mine/Winnie/knowledge/meetings` on
> 2026-12-14, inside the indexed `Documents/Mine` root: a finished meeting is
> searchable through `search_documents` after one sweep, verified against the
> 12-14 meeting note. What remains is deciding **where the versioned repository
> lives**: `git init` the documents root, ignore `conversations/` and
> `.state/`, and write knowledge through the `winnie-knowledge` layer so every
> change is a commit rather than a direct file write.

- [ ] Create the repository: `git init` at the documents root, a `.gitignore`
      for `conversations/` and `.state/`, a first commit, and a `README.md` that
      states what belongs in it and what does not.
- [ ] Add a repository layer to `winnie-knowledge`: `write(path, text, source)`,
      `delete(path, source)` and `revert(commit)`, each one commit whose message
      records the source (`ui-edit`, `auto-extract`, `reindex`). Nothing writes
      the working tree without committing it.
- [ ] Point the meeting note sink at `knowledge/meetings/` and write it through
      that layer, so a finished meeting is committed and immediately indexed
      instead of landing outside every root.
      Path done 2026-12-14; the app still writes the file directly, so the
      commit-per-write part is what this item is waiting on.
- [ ] Console Knowledge page: browse the tree, open a note, edit with a Markdown
      preview, save (a `ui-edit` commit), list the history, show a diff, revert.
- [ ] Classification: one category plus multi-tag, `unsorted` when confidence is
      low, front matter as the on-disk form; deterministic first (existing tags,
      path), the bound model only for notes that have none.
- [ ] Re-index the affected path after a revert (`POST /admin/index`) rather than
      waiting for the watcher, then prove the chat cites the restored line — that
      is the exit rehearsal, not an extra test.
- [ ] Fold the meeting note and the profile notes into this repository without
      changing their on-disk format; the note is the first real document the
      page and the citation are tested on.

## P0 — first real meeting and bilingual fixture

> The `volcengine` supplier key is configured in the gitignored `data/ai.yaml`
> for this checkout, with a mirrored copy in `packages/winnie-llm/.env`;
> `winnie-llm` is the only reader. A change needs no restart.

- [x] Verify the new-console API-key auth against the live endpoint: a valid
      `X-Api-Key` is accepted, while a bogus one returns
      `HTTP 401, code=45000010, message=Invalid X-Api-Key`.
- [x] Enable the Doubao recording-file service for the API key's project, then
      smoke-test `VolcengineASRProvider` on real audio. Model line 2.0
      (`volc.seedasr.auc`) submits, polls and returns segments for both
      Mandarin (`大家好，今天我们讨论一下产品发布的计划。请把预算和时间表发给我。`)
      and English; usage reports the audio duration. Model line 1.0
      (`volc.bigasr.auc`) is still `HTTP 403, code=45000030` for this account,
      so 2.0 is now the default. Streaming 2.0
      (`volc.seedasr.sauc.duration`) upgrades with `101 Switching Protocols`;
      streaming 1.0 is still not granted.
- [x] Give segments a language before relying on translation. The 2.0 response
      has no per-utterance language, and its file-level LID
      (`request.enable_lid` → `result.additions.lid_lang`) mislabels a Mandarin
      TTS clip as `speech_dia_nan`, so it is not used. The pipeline now uses a
      script detector (Latin/CJK/kana/hangul, 40% dominance) when ASR omits the
      label; short segments inherit the previous language, and the first segment
      falls back to `local_language`. A real language-ID model remains an
      option for accented or heavily code-switched audio.
- [ ] Record the first real meeting: upload, transcribe, translate, minutes,
      export. Fix provider payload or timestamp assumptions found there.
- [x] Smoke-test the internal LLM path with a real `DEEPSEEK_API_KEY`:
      two-line translation preserved order and length, structured minutes
      returned topics/action items, and usage was 109 and 365 tokens. An invalid
      model returned `RuntimeError` with the provider's HTTP 400 message. Prompt
      quality, cost and long-transcript behavior still need the bilingual
      fixture and a real meeting.
- [ ] Add a 10–30 minute bilingual fixture (Chinese, English, code-switching,
      names, numbers) under a local-only fixture directory, never in Git.

## P1 — ASR vendor evaluation

> Doubao 2.0 now works, so this is no longer gated on the ASR vendor. It still
> needs the bilingual fixture and the first real meeting before a fair
> comparison.

- [ ] Build a small evaluation harness that runs the same audio through each
      `ASRProvider` and stores raw results plus metrics.
- [ ] Candidates: Aliyun Tingwu, Tencent Cloud ASR, local `faster-whisper`.
- [ ] Metrics: Chinese CER and English WER, language-switch handling, segment
      timestamp drift, speaker diarization quality, p50/p95 latency, cost per
      audio hour, data residency and retention terms.
- [ ] Test noisy rooms, remote calls, accented speech and long meetings; do not
      pick a vendor from a feature list.
- [ ] Record the decision and the measurements in `docs/decisions.md` or this
      file before adding a second adapter.
- [ ] Only after evaluation: add the winning adapter behind `ASRProvider` and
      keep Volcengine selectable.

## P1 — validate LLM translation and minutes

- [x] Implement an LLM `Translator` adapter that translates non-local segments
      in batches and preserves segment order.
- [x] Implement an LLM `Summarizer` adapter returning the existing
      `MinutesDraft`, with shape validation and invalid-highlight filtering.
- [x] Add retry/backoff for transient provider failures; retryable HTTP
      statuses and transport errors are retried, while 4xx responses fail fast.
- [ ] Measure latency, token usage and quality on the bilingual fixture; write
      `usage_records` for each call and compare with the fake baseline.
- [ ] Decide whether translation uses the same model as summarization or a
      dedicated translation API.
- [x] Add chunking/map-reduce for transcripts that exceed one model context:
      split by rendered characters, summarize each chunk, merge the partials,
      and record the summed token usage.
- [ ] Move prompts into versioned files (`meetings/prompts/`) once the wording
      stabilizes; `prompt_version` is already stored with minutes.

## P1 — production data and jobs

- [x] Split the monolithic backend into `winnie-core`, `winnie-gateway`,
      `winnie-meetings` and `winnie-knowledge` packages; `apps/api` is now the
      thin host that registers capabilities. Boundary tests forbid capability
      imports of the host or of sibling implementations.

- [x] Add Alembic migrations for the initial schema; `alembic check` is clean
      and the test suite verifies upgrade, downgrade and startup without
      `auto_create_tables`.
- [x] Rehearse the migration path on PostgreSQL 16: seed the initial schema,
      upgrade to head, verify all rows survive, and run register/create/upload/
      transcribe/minutes with `auto_create_tables: false`. A production
      backup/restore rehearsal is still required before deployment.
- [x] Verify the arq/Redis path end-to-end: the API enqueues, a separate
      `WorkerSettings` process transcribes/uploads, and polling reaches `ready`.
- [ ] Make arq the default once every deployment runs a worker; keep `inline`
      for local demos and tests.
- [ ] Add a storage adapter for object storage (private bucket, short-lived
      URLs) while keeping local disk as the default.
- [x] Define audio retention: `audio_retention_days` purges only audio for
      terminal meetings, the meeting API already purges on delete, and the arq
      cron plus `python -m winnie_api.cli.cleanup_audio` cover deployments
      without a worker.
- [x] Add a session cleanup job for expired `auth_sessions`; the arq worker
      schedules it daily and a standalone CLI is available for cron.

## P1 — phone data

The sync and the confirmed-write path are implemented and unit-tested; a real
handset has not run them yet. These are the next concrete steps.

- [ ] Run the client on a physical phone and verify every permission path:
      runtime grants, the notification-access grant, "allow all the time"
      location, a vendor calendar provider insert/update/delete, and
      WorkManager surviving a reboot and a process kill.
- [x] Add a phone page to the admin console: device cards with scopes and
      counts, per-kind tabs with filters, a cross-kind search, the assistant
      action queue, and revoke/restore/delete. Verified in headless Firefox in
      light, dark and mobile layouts.
- [ ] Poll approved commands on a short interval separate from the data sync,
      so a confirmed calendar change or SMS does not wait up to 30 minutes.
- [ ] Report SMS delivery: the current result means "submitted to the carrier".
      Use the `SmsManager` sent/delivered `PendingIntent`s and report the final
      state, and show a clear error when `SEND_SMS` is revoked.
- [ ] Propagate SMS and call-log deletions and edits. The `_ID` cursor cannot
      see them; a periodic `_ID` snapshot diff against `GET /devices/{id}/ids`
      would, at a few hundred KB for a large history.
- [ ] Expand recurring calendar events through `Instances` while keeping a
      stable event id for writes, so the assistant can answer "what is on
      Thursday" for a weekly meeting.
- [ ] Move message/notification search to FTS if a device accumulates years of
      data; `LIKE` is fine for the current volumes but does not scale.
- [ ] Decide on a long-lived device token. Background sync currently dies with
      the 30-day account session and records "session expired"; a scoped,
      revocable device credential would fix it without weakening account auth.
- [ ] Evaluate encryption at rest for the phone tables (SQLCipher or encrypted
      body columns + a derived search index) before recommending the feature to
      anyone who syncs SMS over a public network.
- [ ] If the owner wants it, capture MMS subject and part metadata without the
      media itself.

## P1 — push notifications

The stream and the Android foreground service are implemented and tested; a
handset has not run them yet.

- [ ] Run the foreground service on a real phone through a full day: Doze,
      a reboot, a process kill, a network switch between Wi-Fi and cellular, and
      a vendor task killer. Record what actually survives; the boot receiver and
      `START_STICKY` are guesses until then.
- [ ] Add Redis pub/sub for the hub before running more than one API worker, or
      pin the deployment to one worker in the operations guide.
- [ ] Add notification actions (mark done, snooze) and a deep link into the
      relevant conversation; tapping currently only opens the app.
- [ ] Feed the weather watcher and meeting/news completion into the push
      service. The weather watcher already has a webhook; a `Notifier` there
      removes the need for an owner-run webhook receiver.
- [ ] Per-device read/delivery state if a second phone is ever used; today the
      cursor is per app installation.
- [ ] Quiet hours and per-kind preferences beyond Android's channel controls.
- [ ] Consider a short "priority" notification path for a reminder that arrives
      while the phone is in Doze; without a system push service the only option
      is an exact alarm, which needs its own justification.
- [ ] An end-to-end test that runs the Android service against a real server on
      an emulator once KVM is available.

## P1 — proactive assistance

Design and evidence are in [proactive.md](./proactive.md). The owner chose
push + ntfy + email, standing approval for Winnie's own reminders (dedicated
calendar, two a day), and birthdays plus the work week in the first version.
The order matters: the first four fix the question that started it, and each is
testable alone.

- [x] Decode a lunar yearly rule instead of trusting `dateutil`: a rule whose
      `BYMONTH`/`BYMONTHDAY` equal the event's lunar date is expanded in the
      lunar calendar. Ten of the eleven yearly birthday rows need it; all eleven
      are now a table-driven test with their expected dates.
- [x] Sync contact birthdays and anniversaries (`ContactsContract` Event rows)
      and expose them through a `birthdays(days_ahead)` tool that merges
      calendar, contacts and the owner's overrides.
- [x] Stop distilling a failed lookup into memory, and remove the existing
      `people.md` line that says 圆圆的生日 could not be found.
- [x] Build `winnie-proactive`: item store, planner, dispatcher, policy and the
      birthday detector, with push and a console inbox.
- [x] Add acknowledgement (console, signed email and ntfy link) and the
      escalation ladder with quiet hours and a digest.
- [x] Add the Android side of acknowledgement: a `收到`/`一小时后` action and the
      item in the notification payload.
- [ ] Open the item's conversation from the notification instead of the app
      home (a deep link).
- [ ] Add the `winnie` calendar write path: Winnie creates and cancels its own
      reminders and alarms without a per-item confirmation, capped at two a day.
- [ ] Wire the rest of the weekly schedule (`winnie-schedule`) as a source: the
      Monday review and week-scope items; leave-by and overdue are done.
- [x] Give the composer a model: the body is rewritten once per item, with the
      deterministic template as the fallback.
- [ ] Send the 126 authorization code (`WINNIE_SMTP_PASSWORD`) to make the email
      rung real; ntfy is configured through `WINNIE_NTFY_TOPIC`.

## P2 — projects the assistant can read

The console, `/api/v1/projects` and the read-only `projects` skill are in place
([projects.md](./projects.md)).

- [x] A read-only `projects` skill: `list_projects`, `list_project_tasks`
      (filters: project, state, priority, label, search) and `read_project_task`
      with the Markdown description and comment trail.
- [ ] A write that files or completes a task only after the confirmation gate.
      The gate is the executor policy, not a sentence in the prompt.

## P2 — accounts and security

- [x] Add login rate limiting: failures are counted per username, the account
      is locked temporarily after the configured threshold, and login returns
      `429` with `Retry-After`.
- [x] Add password change; the current password is required and every session
      is revoked.
- [x] Add password reset from the host: `python -m winnie_api.cli.reset_password`
      prompts or generates a password and revokes every session.
- [ ] Add email-based password reset if multi-user deployment needs it.
- [ ] Add account management/admin endpoints; the scope and sequencing are in
      the admin-console section below. Keep single-user registration closed by
      default until the role model lands.
- [x] Review token storage on Android: the bearer token is encrypted with an
      AES/GCM key held in the Android Keystore, not in plain preferences.
      Certificate pinning is not needed for the local MVP; revisit when the
      server is public.

## P2 — admin console: i18n and user management

> The console is English-only and has one implicit role. The shell, navigation
> and every page carry hardcoded copy, and a hidden menu is not access control.
> Sequence the work: role model and admin APIs first, then the Users page, then
> i18n over the final menu structure.

### Internationalization

- [x] Choose the frontend i18n layer before touching pages: evaluate
      `i18next` + `react-i18next` and `react-intl` against React 19 / Vite 8 /
      TypeScript 7, pin the maintained release, and record the reason in
      [decisions](./decisions.md). Do not hand-roll a dictionary or reload the
      page to switch language.
- [x] Extract every user-facing string under `apps/admin/src` into
      `src/i18n/locales/en.json` and `zh-CN.json`: navigation, page titles,
      cards, table headers, empty/loading/error states, form labels, help text,
      validation messages and action confirmations. API payloads, status codes
      and stored data stay English.
- [x] Add a language control in the header next to the theme menu (`en` /
      `zh-CN`): persist the choice in `localStorage`, default from
      `navigator.languages`, switch immediately without reload, update
      `document.documentElement.lang`, and format dates/numbers with `Intl`.
- [x] Add a key-coverage check (script or test) that fails when `zh-CN` misses a
      key or a component contains a hardcoded visible string; run it in
      `npm run build` or CI.
- [x] Verify all routes in Chinese and the switch back to English with the
      browser; a 390 px Chinese run also checked the mobile shell with no body
      overflow. Static key coverage is enforced by `npm run check:i18n`.

### User management

- [x] Add an explicit `admin` / `user` role to `users` with an Alembic
      migration. The first registered user becomes admin, later registrations
      are users, and an auth-disabled local deployment acts as admin. For an
      existing table, promote the oldest active user and document the backup.
- [x] Enforce the role server-side: `UserRead`, login and `GET /auth/me` return
      it, and an `admin_required` dependency protects every `/api/v1/admin/*`
      route with `403` for non-admins. Never rely on hidden menu items for
      security.
- [x] Classify the existing API surface before gating it: operator-only routers
      (AI registry, gateway route inspection, document-index admin, news, global
      usage, users) require admin; meetings, chat, tasks, skills and account
      remain owner-scoped. Add a test that a normal user gets `403` on every
      operator route, not only on the new Users endpoint.
- [x] Treat the cached role as UI state only: refresh `/auth/me` on load and
      after a `403`, and drop the Administration UI immediately when the server
      no longer grants the role. The API is the authority on every request.
- [x] Add admin user APIs: list/search with pagination; create a user with a
      generated temporary password shown once; reset a password (revoke all
      sessions); activate/deactivate (deactivation revokes sessions); change
      display name and role. Refuse to demote or deactivate the last active
      admin, or to deactivate the caller's own account.
- [x] Add **Administration → Users**: table with username, display name, role,
      status, created date and last session; search; create and reset-password
      dialogs; role/status actions; and a clear `403` state when a non-admin
      opens the route directly.
- [x] Emit one structured log line per role/status/password change (`actor`,
      `target`, `action`, `result`); never log a password or hash.
- [x] Tests: every admin route rejects a user, last-admin and self-deactivation
      guards, session revocation after deactivate/reset, pagination/search, and
      admin/user menu visibility with a guarded route.

### Menu information architecture

- [x] Replace the flat `NAVIGATION` array with one metadata source
      (`to`, `label`, `icon`, `group`, `adminOnly`) rendered through
      AdminLTE's `nav-header`/treeview, so i18n, menu rendering and route guards
      cannot drift.
- [x] Define the two groups:
      **Workspace** — Chat, Meetings, Phone data, Scheduled tasks, Skills,
      Account.
      **Administration** — Dashboard, Schedule, Users, AI providers, Gateway
      routes, Document index, News. (LLM usage lives in a tab of AI providers,
      not as a menu entry.)
- [x] Hide the Administration group for non-admin users; keep Account available
      to everyone. Guard each admin route, not only its link, and choose a safe
      non-admin landing page (Chat or a workspace overview) instead of rendering
      the admin Dashboard at `/`.
- [x] Verify both roles in the browser: admin sees both groups and lands on
      the Dashboard; a normal user sees only Workspace, lands on Chat, and gets
      the 403 panel on a direct admin route. The mobile shell was checked at
      390 px; the project still has no component-test runner.

## P2 — clients and realtime

- [x] Android client MVP in `apps/android`: sign in, record a 16 kHz mono WAV,
      upload, request transcription, meeting list, transcript and minutes views.
      Verified against the local backend with fake providers, including a
      JVM integration test that runs the same HTTP client the app uses.
- [x] Android sign-in and shell redesign: remembered username and password
      (Keystore-sealed, explicit opt-out, forgettable), a password eye, and a
      four-tab bottom-bar shell (Chat, Meetings, Phone, Account) instead of four
      text actions sharing one app bar.
- [x] Assistant chat in the Android client: Markdown rendering, cross-channel
      conversation history, collapsed tool output, resumed conversation. The
      wire contract and the renderer are tested; the device run is open.
- [x] 5-second change-checked phone sync: persisted per-scope tokens, content
      observers waking the loop, faster scopes on cheap probes, slower scopes on
      their own cadences, and a full-run fallback at WorkManager's 15-minute
      floor. Rule-level tests cover the decision, not the device.
- [x] English and Simplified Chinese UI: all user-facing strings in resources,
      system-locale selection, per-app language on Android 13+, and a test that
      keeps the key and format-argument sets identical.
- [ ] Run the chat, remembered-password, 5-second sync and live-caption flows
      on a physical phone; the current build predates that run, and the sync
      loop's battery cost is unmeasured.
- [ ] Streaming assistant replies, chat attachments and voice input on Android.
- [ ] Android client follow-ups: foreground-service recording so a backgrounded
      app keeps recording, export/share, offline cache, and automatic
      token-refresh handling.
- [x] Exercise the file-first flow from a physical phone against the LAN API:
      login, create, upload and transcribe. The first attempt exposed the
      missing server `VOLCENGINE_ASR_API_KEY`; the same meeting reached `ready`
      after the key was fixed. The app can read the resulting transcript.
- [ ] Run the live-caption build on a phone and fix the device-specific issues
      (mic permission UX, long-recording stability, cleartext/TLS
      configuration).
- [x] Realtime WebSocket ASR for live captions, reusing the final file-first
      pipeline for the finished recording. The backend proxies PCM to Doubao
      SAUC 2.0 over `/api/v1/meetings/{id}/stream`; the Android recorder shows
      provisional captions and still uploads the WAV for the canonical
      transcript. Remaining: foreground-service streaming, reconnect, streaming
      usage records, and incremental translation.
- [ ] Speaker diarization and per-speaker labels in transcript/minutes.
- [ ] Cross-meeting semantic search over knowledge notes (not raw transcripts).

## P2 — AI provider administration

- [x] Admin CRUD for suppliers, endpoints, model catalogs and feature
      bindings, with gateway routes derived from endpoints. Changing a
      supplier/model/binding applies on the next model call; the arq worker
      re-reads the file by mtime.
- [x] Seed gateway routes and the Volcengine ASR defaults on first start,
      leave model features unbound, validate kind/model compatibility when a
      binding is saved, and require an explicit model. There is no YAML or fake
      fallback. Covered by `apps/api/tests/test_ai_admin.py` and a Firefox run of
      create → bind → delete.
- [x] Remove `llm`, `assistant.model`, `meetings.translator` and
      `meetings.summarizer` from `config.yaml`; the registry is the only model
      choice. Move timeout/token/chunk tuning into the registry (`runtime`) and
      expose it in the console.
- [x] Separate gateway exposure from internal credentials: every
      OpenAI/Anthropic integration has a `gateway` flag, and a keyless provider
      cannot serve an internal feature. A `version: 1` file is migrated in place
      and keeps its old `internal-llm` record as a normal integration.
- [x] Group protocol endpoints under their supplier in the console (DeepSeek →
      one supplier). Features bind to a **model**, not an endpoint; the supplier
      API is resolved from the model. Models are synced from the supplier
      `/models` API or edited with **Models**, and supplier marks use the WLB
      vendor-icons set.
- [ ] Add an Anthropic Messages adapter for internal features if there is a real
      need to bind the assistant/translation/minutes to an Anthropic endpoint.
      DeepSeek's OpenAI-compatible endpoint already covers them today, so this is
      not on the critical path.
- [x] Add a **Check** action per supplier that performs one cheap call and
      reports the provider's answer. It is `GET /models` with the stored key
      (no tokens, read-only) and reports four verdicts: `ok` with the model
      count and any bound model the catalog no longer lists, `unauthorized`,
      `error` and `unsupported`; a missing key is a `409`. Covered by
      `packages/winnie-llm/tests/test_registry.py` (good key, rejected key,
      non-JSON body, Anthropic headers, gateway-only supplier, speech-only
      supplier) and `apps/api/tests/test_ai_admin.py` (the HTTP surface), plus a
      Firefox run that clicks the button on three suppliers and reads the line
      each renders. It proves the key and the endpoint, not that a completion
      succeeds; `docs/decisions.md` records why a one-token chat was rejected.
- [ ] Decide how the gateway route table should behave with more than one API
      process. Today only the process that handled the admin write refreshes its
      table; a TTL reload or a shared revision would remove the single-worker
      constraint. Keep this out of the provider-selection path until a
      multi-worker deployment is real.
- [x] Entering keys in the browser shipped: the value is stored on the supplier
      record in `data/ai.yaml` (mode `0600`, gitignored), written only by the
      console, never returned, and mirrored into `packages/winnie-llm/.env` as a
      backup. Encrypting it was considered and rejected — the master key would
      sit in the same trust boundary — and is still the thing to revisit if the
      registry ever serves a multi-tenant deployment. `docs/decisions.md` records
      both.

## P2 — news production follow-ups

> The pipeline is usable end to end with the fake model. These items are what
> stands between "works" and "trustworthy on a real batch".

- [ ] Run a real `news.write` model over a full batch and compare it with the
      fake drafts on the same material: factual misses, invented numbers,
      clickbait, whether the merged contract is met (about 200 characters,
      paragraphs, 2–7 tags, one of four categories, a brief, no source
      apparatus), length and cost. Record the measurement in
      [docs/news.md](./news.md) before tuning prompts.
- [x] Surface the digest in the console: a formats selector over the stored
      `digest.json`, rendered as Markdown, with a copy button for the source.
- [ ] Add one assistant tool that returns the rendered digest text, so a chat
      can deliver the briefing without a browser.
- [ ] Let a run choose its digest window and sections (今天, 本周, one category).
      `digest.window_days` is deployment configuration today, and a per-request
      window has to be stored on the run record so the digest and the drafts
      agree on what "recent" meant.
- [ ] Move a run into the arq worker. Today it executes in the API process, so a
      restart loses it and leaves its record `running`; add a startup sweep that
      marks abandoned runs `failed`.
- [ ] Render the draft Markdown in the console with a sanitizer, or keep the
      source view and document why. Do not add a renderer without tests for
      script/iframe injection through article text.
- [ ] Add per-draft regeneration and per-stage rerun from the console; the run
      directory already holds every stage document.
- [ ] Report source health (last success, consecutive failures, cache age) so a
      dead feed is visible before it silently empties a batch.
- [ ] Add a publication hand-off (Markdown to a chosen directory or a webhook)
      with an explicit human confirmation; keep publishing out of the pipeline
      until then.

## P3 — operational polish

- [x] Per-month LLM cost view in the console (`/ai?tab=usage`), built from the
      new usage ledger; it prefers provider-reported costs and estimates from
      `usage.prices`.
- [ ] Per-meeting ASR cost view from `usage_records`; ASR is not part of the LLM
      ledger, and streaming ASR still writes no row.
- [ ] Structured logs for `meeting_id`, `job_id`, stage and provider latency.
- [x] Health/readiness checks: `/healthz` is liveness and `/readyz` probes the
      database plus Redis when the arq backend is configured.
- [ ] Deployment guide: PostgreSQL, Redis, reverse proxy, backups, restore
      rehearsal.
- [ ] Keep adding to `docs/decisions.md` for every provider or architecture
      choice that is not obvious from the code. The Android client entries are
      recorded there.

## P3 — weekly schedule tool

The owner's schedule is Markdown in the WLB tree; `packages/winnie-schedule`
reads and edits it. Two follow-ups are deliberately open:

- [ ] `week create`: render a new week skeleton from the package instead of
      pointing at WLB `tools/weekly.py`. Only worth doing if the WLB generator
      goes away — two generators would drift, and the routine items in the
      skeleton are the owner's, not Winnie's.
- [ ] Edit continuation lines. `--text` rewrites the first line and `--note`
      appends, but a nested list or a fenced block still has to be edited by
      hand. A line-range selector would close that, at the cost of a second way
      to address an event.

- [ ] Create a week from the console. The page can edit any existing week but
      answers 404 for one that does not exist yet, because the skeleton is the
      WLB generator's job. If that generator is retired, this endpoint and the
      CLI would both need it.

## P4 — gateway on new-api (deferred, low priority)

The data plane moves to new-api (B: new-api public, SQLite, common channel
fields only); the Winnie console keeps accounts, API keys, channels and models.
Do not start before phase 2. Full plan: [newapi-gateway.md](./newapi-gateway.md).

- [ ] Bind new-api to loopback (fork patch) and bootstrap it: setup, a scoped
      PAT, `SelfUseModeEnabled`, `LogConsumeEnabled=false`, a large service-user
      quota, a SQLite backup job; audit which client paths and models are used.
- [ ] `newapi` client + bridge API: channels CRUD, test, fetch models, status;
      contract tests against a fake with the real envelopes (HTTP 200 with
      `success: false`).
- [ ] Key ↔ token bridge: create on key creation (find the id by listing, read
      the `sk-` secret once), delete on revoke, reconcile orphans; tests for
      new-api down and for a token created but unreadable.
- [ ] Console: Model gateway page with the common channel fields only; API keys
      page issues new-api tokens; remove the Gateway routes page at cutover.
- [ ] Migrate the registry's routes and virtual models to channels + model
      mapping; drop per-key overrides explicitly; reissue every client key
      (gateway keys are digests, so their plaintext cannot be recovered).
- [ ] Parallel run, then `gateway.enabled: false`; update `openai-proxy.md` and
      `operations.md`; keep the old key file for one release as rollback.
- [ ] Optional: per-token usage from new-api's `/api/log` in the console, and
      per-key model limits; optional fork early-return if the per-request quota
      writes hurt.
