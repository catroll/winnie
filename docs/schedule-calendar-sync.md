# Three-way schedule sync: Markdown, phone and Ubuntu

Status: proposal, not implemented. Last updated: 2026-11-18.

## 1. Goal

Keep one planned item consistent in three places:

1. the weekly Markdown schedule in the WLB `work/` tree (the owner's canonical
   planning record),
2. the phone's calendar (Android `CalendarContract`, shown by the system
   calendar app),
3. the Ubuntu calendar (GNOME Calendar through Evolution Data Server).

The same item must be creatable, editable and removable from any of the three,
without silently losing the other sides' changes.

Success criteria:

- An item added or edited in the Markdown schedule appears on the phone and in
  GNOME Calendar without a manual export.
- An item added, moved, retitled or deleted in the calendar appears in the week
  file, or is visibly held with a reason (missing week file, recurring event).
- A sync cycle never rewrites a week file except for the lines it changes; the
  byte-preserving property of `winnie-schedule` survives.
- A deletion is either propagated or blocked by a guard that names the count and
  asks for approval. A wiped calendar must not wipe the schedule.
- A simultaneous edit is merged per field where possible; when it is not, both
  values are kept in a conflict record and the chosen winner is logged.
- Every cycle is idempotent: running it twice with no external change writes
  nothing.

This is **eventual** consistency. The phone client polls on its own interval and
the bridge polls on a timer; the expected latency is one client interval plus one
bridge interval, not real time (§7).

## 2. What exists today

| Piece | State | Consequence |
|---|---|---|
| `winnie-schedule` | Parses and edits week files by splicing lines; ids are positional (`202610-05-11#10/05#2`) | A good local editor, but an item has no identity that survives a text edit |
| Schedule API and console page | Read and edit the week; admin-only | The schedule is visible in the console only |
| `winnie-phone` | The Android app uploads calendar rows; the server can create an event through the phone command queue | One-way read plus deferred writes, no update/delete from the server, no Ubuntu path |
| Ubuntu | GNOME 50, `gnome-calendar` 50.0, EDS 3.56.2, GNOME Online Accounts 3.58.0 (its backend carries generic CalDAV support); Evolution not installed | A CalDAV client is available, but there is no server to point it at |
| CalDAV | Nothing runs | No shared calendar store, no stable event identity between tools |

The missing piece is not a converter but a **hub with a stable item identity and a
reconciler**. Markdown has no ids, the phone has event ids only inside its
provider, and Ubuntu has yet another local store.

## 3. Architecture

```
Android (DAVx⁵) ── CalDAV/HTTPS ─┐
                                 ├──► Radicale ──► calendar store (VEVENT, one
Ubuntu (GOA/Evolution) ─ CalDAV ─┘        ▲         resource per item, stable UID)
                                         │
                              winnie-calendar-sync (bridge, timer)
                                         │
                              WLB work/<yyyy>/Q<q>/<mm>/*.md
```

- **Radicale** is the shared calendar store. It is deliberately dumb: it
  authenticates, authorizes, stores and serves iCalendar. It has no merge logic,
  which is correct — the merge rules belong to us, not to a server.
- **Phone and Ubuntu are ordinary CalDAV clients.** DAVx⁵ adds a local calendar
  account on Android; GNOME Online Accounts (or Evolution) adds a CalDAV account
  on Ubuntu. Both edit the same collection directly. No app changes are needed.
- **The bridge is the only component that understands Markdown.** It maps the
  dedicated collection to week-file lines, reconciles by UID, and enforces the
  guards. It talks to Radicale over loopback HTTP with a dedicated account.
- **The existing Android app remains a reader.** It will upload the new calendar
  too, because DAVx⁵ calendars are `CalendarContract` rows; that gives the
  assistant read access for free. Its `calendar.create` command keeps writing to
  the phone's default calendar, not this collection (a later change can route it
  through the hub).

### One dedicated calendar, not "all calendars"

Only a collection named `WLB 计划` (path `/winnie/wlb/`) is mirrored. The phone's
birthdays, holidays, personal appointments and the imported QQ calendar stay out
of the Markdown schedule. This is what makes the mapping finite and the deletion
guard meaningful. Conversely, the schedule does not import the owner's whole
life into `work/`.

### Why not use a vendor calendar as the hub

| Option | Verdict |
|---|---|
| Google Calendar as the shared store, bridge via Google API | Entire work schedule leaves the host; OAuth token handling; API quotas and deprecations; only works if every client is on Google. Rejected as the default. If the phone's calendar is Google and the owner accepts the privacy trade, it is a valid variant, but it is a different project. |
| iCloud/QQ calendar as the hub | No write API suitable for a self-hosted bridge; private formats; rejected. |
| Implement CalDAV inside `apps/api` | PROPFIND/REPORT/MKCALENDAR, XML, etags and client discovery are a protocol implementation, not a capability. Radicale is maintained and already speaks it. Rejected. |
| Syncthing on `.ics` files | No per-item merge, no server-side UID semantics, conflicts become file conflicts. Rejected. |
| Extend the Android app to be the only bridge | Still leaves Ubuntu without a sync path; two sync engines would drift. Rejected. |

## 4. What maps, and what does not

A Markdown item is a candidate only when it is in a day section and inside the
configured window (default: 8 weeks back, 16 weeks forward). Week-scope items
(`## 工作事项`) have no date and never map.

| Markdown | Calendar (`VEVENT`) | Notes |
|---|---|---|
| day section date | `DTSTART` date (all-day) or date part of a timed start | The day section is authoritative for the date |
| `` `MM/DD` `` tag | not mapped | Equal to the section by contract; a mismatch is a warning, not a sync input |
| `[HH:MM~HH:MM]` | `DTSTART`/`DTEND` with the configured time zone (`Asia/Shanghai`) | Start only gets a default duration (default 30 min, configurable) |
| no time | all-day `DTSTART;VALUE=DATE` with `DTEND` on the next day (exclusive) | The item still appears on the day |
| item text (inline Markdown stripped) | `SUMMARY` | The week file keeps the Markdown; inline formatting is not round-tripped through the calendar |
| continuation block (`note`) | `DESCRIPTION` (Markdown) | Round-trips; calendar-side plain text is accepted as note |
| tags such as `[newapi]` | `CATEGORIES` | Reserved tags (`[每天]`, `[周X]`, `[cal]`, time, date) are never exported |
| `[x]` | `X-WINNIE-DONE: TRUE` | There is no standard "done" on `VEVENT`; the phone does not render it |
| UID marker (§5) | `UID` | One resource per UID at `<uid>.ics` |
| — | `LOCATION`, `ATTENDEE`, `VALARM`, `URL`, `ORGANIZER` | Calendar-owned; preserved when the bridge rewrites a resource, never written into Markdown |
| — | `RRULE`/`RDATE`/`EXDATE`, multi-day events | **Not synced in v1**: calendar-only, reported once per resource. A recurring event cannot become a finite set of checkbox lines without freezing a horizon |

Scope policy (`schedule_sync.scope`):

- `timed` (recommended default): only items with a time tag, plus items carrying
  a `[cal]` tag for intentional all-day appointments. `[cal]` is a reserved
  marker: it selects the item and is not written to `CATEGORIES`. Ordinary
  one-off tasks stay a checklist, so the calendar does not fill with all-day
  events.
- `tagged`: only `[cal]` items, for an explicit opt-in workflow.
- `all`: every dated non-routine item. Complete, but the calendar becomes a task
  list; switch only if that is what the owner wants.

Routine items (`[每天]`, `[周X]`) are never synced in any mode. They are fixed
habits whose calendar form would be a recurrence, which v1 rejects; the week
template already carries them.

Completion is Markdown-owned. Checking an item does not remove or grey the
calendar event by default (`done_policy: keep`). Optional values:
`transparent` (`TRANSP:TRANSPARENT`) and `cancel` (`STATUS:CANCELLED`), both
reversible by unchecking. Unchecking always restores `STATUS:CONFIRMED`. The
round-trip is keyed on `X-WINNIE-DONE`: a cancellation set by another client is
preserved on the calendar but does not check the Markdown item, so an accidental
cancellation cannot silently close a planned task.

## 5. Stable identity: a hidden UID marker

A calendar event needs a UID that survives retitling, moving and reordering.
`winnie-schedule` cannot provide one: its ids are positions. The proposal is a
trailing HTML comment, which Markdown renderers do not display:

```markdown
- [ ] `11/18` [09:30~10:30] [newapi] 评审邮件模板 <!-- winnie:uid=0f3c1e5a-6b2d-4c9e-8a71-2d4f6b8c0a11 -->
```

- Parser: a trailing `<!-- winnie:uid=<uuid> -->` is stripped from `text` and
  exposed as `Event.uid` (also in `parse --json`). `show`/`list` never print it.
- Editor: rebuilding a line writes the marker back unchanged. `sc add` does not
  create one; the bridge assigns a UUID the first time an item enters scope, so
  non-calendar items stay clean.
- The bridge uses the UUID as the CalDAV `UID` and file name. No second mapping
  key.
- Duplicate markers (a copied line): keep the marker at the last known location,
  strip it from the copy and assign a fresh UID; log a warning. Two brand-new
  items with the same marker cannot happen because the bridge generates them.
- Old files and hand-written lines have no marker; the first sync adds one,
  changing only that line.

This is a format change, so it needs a `winnie-schedule` version bump, tests for
`parse`/`update`/`show`, and an update to the `winnie-schedule` skill text. It is
backward compatible for reading: a line without a marker is simply an item that
has not been synced yet.

## 6. State and reconciliation

### State store

A SQLite file outside the work tree (default `data/schedule-sync/state.sqlite3`,
gitignored) holds one row per UID:

| Column | Meaning |
|---|---|
| `uid` | Primary key, same as the marker and CalDAV UID |
| `href`, `etag` | Resource path and last seen ETag |
| `base_json` | Last state both sides agreed on, canonical fields only |
| `md_week`, `md_day` | Last known location, to resolve duplicates and moves |
| `cal_modified`, `md_modified` | Observation times, for logging only |
| `deleted_side`, `deleted_at` | Tombstone: `md` or `cal`, retained 30 days |

A second table, `pending`, holds calendar events that cannot become a line yet
(`uid`, `event_json`, `reason`, `first_seen`).

The state file is not authoritative content; it is memory of the last agreement.
If it is lost, the bridge can rebuild it from markers plus current calendar
resources, but deletion history is lost, so a restore should be treated as a new
pairing and run read-only first.

### One cycle

0. Take an exclusive `flock` on the schedule tree lock file. The console
   `ScheduleService` must take the same lock: it currently uses a
   process-local `threading.Lock`, which does not protect against the bridge.
   Without this, two processes can read-modify-write the same week file.
1. Check preconditions: week tree readable and non-empty; collection reachable
   and authenticated. On failure, change nothing and report.
2. Scan the window, parse items, filter by scope, map to canonical fields. Items
   with duplicate UIDs are quarantined.
3. Fetch calendar changes with `REPORT sync-collection` and the stored
   `sync-token` (falling back to `PROPFIND`/`GET` on first run or an expired
   token). On `401`, stop with a backoff instead of retrying.
4. For each UID in the union of state, Markdown and calendar, reconcile (§6.1).
5. Apply each decision independently. Markdown writes go through the
   `winnie-schedule` editor under the flock; calendar writes use conditional
   `PUT` (`If-Match: <etag>` on update, `If-None-Match: *` on create) and
   increment `SEQUENCE`. A `412` means another client won the race: re-fetch and
   reconcile again next cycle.
6. Read back each changed resource/line and compare canonical fields. Update
   `base_json` and ETag only after both sides match. A crash before that step is
   safe: the next cycle sees both sides identical and just rebases.
7. Commit the state transaction and write one JSON log line with counts:
   `pulled`, `pushed`, `merged`, `conflicts`, `deleted`, `held`, `errors`,
   `duration_ms`.

Deterministic order and per-UID transactions make re-runs idempotent. The
"both sides equal" check comes before change detection, so a crash that wrote
both sides but not the state does not create a false conflict.

### 6.1 Three-way merge

`base`, `markdown`, `calendar` are compared per field: `summary`, `date`,
`start`, `end`, `all_day`, `note`, `tags`, `done`.

| Markdown vs base | Calendar vs base | Action |
|---|---|---|
| unchanged | unchanged | no-op (refresh ETag/location) |
| changed | unchanged | push to calendar |
| unchanged | changed | apply to Markdown |
| changed | changed, disjoint fields | merge both changes, write each side |
| changed | changed, same field | conflict policy below; log both values |

Conflict policy (configurable, defaults chosen so the planning record wins on
meaning and the appointment wins on time):

| Field | Winner | Why |
|---|---|---|
| `summary`, `note`, `tags` | Markdown | The week file is the owner's written plan |
| `date`, `start`, `end` | Calendar | A move made on the phone while travelling is usually the correction |
| `done` | Markdown | Not representable as an event |

The losing value is written to `data/schedule-sync/conflicts/<yyyy-mm-dd>.jsonl`
with UID, field, both values and timestamps. A conflict is never silently
dropped; an optional push/ntfy notice can be enabled.

### 6.2 Creation, deletion, tombstones

- New Markdown item in scope → create resource with a new UUID, `SEQUENCE:0`,
  `DTSTAMP`, optional default `VALARM` for timed items.
- New calendar resource → insert into its start date's day section, appended and
  sorted by start time; assign no marker until the line exists, then write the
  marker in the same edit.
- Markdown line gone, calendar resource still there → delete the resource.
- Calendar resource gone (404, not an auth/network failure) → remove the
  Markdown line, after copying it to `data/schedule-sync/trash/<yyyy-mm-dd>/<uid>.md`.
- Tombstones prevent a just-deleted event from being recreated by a stale client
  and a deleted line from being re-imported. A reappearance after 30 days is
  treated as a new item.
- **Deletion guard:** if one cycle would delete more than 3 resources or more
  than 20% of the paired items, apply no deletions, record an alert naming the
  count, and require `schedule-sync run --approve-deletions` (or a console
  action). This is the guard against a wiped/failed calendar or a bad scan.
- **Rebuild:** `--rebuild-calendar` pushes the Markdown side as the truth and
  leaves calendar-only resources untouched; `--rebuild-markdown` is deliberately
  not offered, because it would mass-create lines.

### 6.3 Moves, missing weeks, legacy files

- A date change moves the line to the target week file and day section. The
  editor gains a cross-file move (the current `--move` is within one week), with
  the same splice semantics: only the two affected files change.
- If the target week file does not exist (the WLB generator fills the current and
  next three weeks), the event is held in `pending` with a reason and retried.
  The bridge never invents a week skeleton; that remains `tools/weekly.py`'s job.
- Week files before 2024 are read-only. Events dated there are never mirrored;
  a warning is logged once.

## 7. Deployment

### Components

| Component | Runs as | Address | Artifact |
|---|---|---|---|
| Radicale 3.9.x | systemd user unit `winnie-radicale.service` | `127.0.0.1:5232` | tracked `deploy/radicale/config` + `scripts/install-radicale-winnie.sh` |
| TLS / public entry | existing Caddy | `https://dav.hosts.d3v.cn` | tracked `deploy/caddy/winnie-calendar.caddy` + install script |
| Bridge | systemd user timer `winnie-schedule-sync.timer` (60 s) | loopback client | `packages/winnie-calendar-sync` + `scripts/schedule-sync.py` + unit/timer templates |
| State | filesystem | `data/schedule-sync/` | gitignored |
| Calendar data | filesystem, `0700` | `~/.local/state/winnie/radicale/collections` | backed up; not in git |

All installed files follow the repository rule: the tracked copy is edited
first, an installer script applies it, and `--check` reports drift. The htpasswd
file and the bridge password are generated on the host (`0600`) and never
committed.

### Radicale

```
[server]
hosts = 127.0.0.1:5232
max_connections = 20
max_content_length = 2000000
max_resource_size = 262144
timeout = 30

[auth]
type = htpasswd
htpasswd_filename = ~/.config/radicale/users
htpasswd_encryption = autodetect
delay = 1

[storage]
filesystem_folder = ~/.local/state/winnie/radicale/collections

[rights]
type = owner_only
```

The account is one owner (`winnie`) with a 32-byte random password; the calendar
is created with `MKCALENDAR` at `/winnie/wlb/` with display name `WLB 计划`.
`owner_only` means no sharing and no cross-user access. Radicale is GPLv3; it is
run as a separate process over HTTP, not linked into this Apache-2.0 code.

Public exposure is a choice:

- **LAN/VPN only:** bind to the LAN interface or keep loopback plus WireGuard;
  the phone needs the VPN when away. Lowest risk, more friction.
- **Public HTTPS (recommended end state):** a dedicated hostname behind the
  existing Caddy and wildcard certificate. This matches the console's current
  exposure and lets DAVx⁵ sync anywhere. Before phase 1, confirm the DNS name
  resolves and the certificate's SAN covers it (`dig +short
  dav.hosts.d3v.cn`, `openssl x509 -text`); a wildcard certificate without a
  wildcard DNS record still needs an explicit A record. The protection is a
  high-entropy password, loopback binding, Radicale's failed-login delay and
  connection limits, and TLS only.

### Clients

Phone:

1. Install DAVx⁵ 4.5.x (F-Droid build is free; the Play build is a paid one-time
   purchase).
2. Add account with URL `https://dav.hosts.d3v.cn`, the Radicale user and
   password; select only `WLB 计划`.
3. Set the sync interval to 15 minutes; Android battery optimization must allow
   DAVx⁵ to wake. The system calendar shows the new local calendar; editing it
   syncs back.

DAVx⁵ stores this as a local calendar account. Check that the ROM's vendor sync
adapter does not also upload other accounts' calendars to a vendor cloud; the
work schedule stays on the host and the two devices, not on a third party.

Ubuntu:

1. GNOME Settings → Online Accounts → *Calendar, Contacts and Files* → enter the
   URL and credentials, then turn **Files** off. GNOME 46+ discovers CalDAV; the
   installed GOA 3.58 backend contains the CalDAV service.
2. If the provider is not shown on this install, `sudo apt install evolution`,
   add a CalDAV calendar there (`File → New → Calendar`), and it appears in
   GNOME Calendar through EDS.

### Bridge configuration

`apps/api/config.yaml` (host config, `enabled: false` by default):

```yaml
schedule_sync:
  enabled: false
  url: http://127.0.0.1:5232
  collection: /winnie/wlb/
  username: winnie
  # Password comes from WINNIE_CALDAV_PASSWORD in apps/api/.env.
  scope: timed            # timed | tagged | all
  timezone: Asia/Shanghai
  window_back_weeks: 8
  window_forward_weeks: 16
  default_duration_minutes: 30
  done_policy: keep       # keep | transparent | cancel
  max_deletions_per_cycle: 3
  max_deletion_fraction: 0.2
  state_dir: ../../data/schedule-sync
```

Paths resolve like the other `apps/api` roots (relative values are relative to
`apps/api/`). The timer runs a `Type=oneshot` service, so a slow cycle cannot
start a second copy; the flock is the second line of defence.

The CLI is composed like `scripts/serve-api.py`: `scripts/schedule-sync.py`
loads `Settings`, passes plain values into the package, and supports
`run --dry-run`, `run --approve-deletions`, `status --json` and
`verify`. The timer runs `run`; the console can show `status`.

Sync latency: bridge 60 s, DAVx⁵ 15 min (its minimum is a tradeoff against
battery), GNOME Calendar refreshes when open and on account refresh. A change on
the phone reaches Markdown in one DAVx⁵ interval plus one bridge cycle; a change
in Markdown reaches the phone in one bridge cycle plus one DAVx⁵ interval. This
is stated here so "synced" is never mistaken for "instant".

### Proof of concept already run

On this host, Radicale 3.9.2 ran under Python 3.14.4 on a loopback port with a
temporary storage directory and `auth = none` (test only). The following were
driven with `curl` and are reproducible as the integration test's starting
point:

- `MKCALENDAR /winnie/wlb/` → `201`;
- `PUT` of a `VEVENT` with `TZID=Asia/Shanghai` → `201` and an ETag;
- `PROPFIND Depth: 1` → the collection as `C:calendar` and the resource with its
  ETag;
- `REPORT sync-collection` → a `sync-token` and the resource entry;
- stale `If-Match` on `PUT` → `412` (the conditional-write primitive the bridge
  needs);
- `GET` round-trip preserved `UID`, `SUMMARY`, `DTSTART` and `CATEGORIES`;
- `DELETE` → `200`.

Artifacts are in `/tmp/winnie-caldav-poc/` (ephemeral, test-only). The test used
no system service and changed nothing in the checkout.

## 8. Security review

| Boundary | Risk | Mitigation | Residual |
|---|---|---|---|
| Internet → Caddy → Radicale | Unauthenticated read/write of the calendar | TLS only; HTTP Basic over TLS; high-entropy password; `owner_only`; loopback bind so direct port 5232 is unreachable | A leaked password gives full calendar access until rotated |
| Password guessing | Online brute force | Radicale `auth.delay = 1`, failed-login cache, `max_connections`; optional fail2ban on 401s | Slow guessing remains possible; entropy makes it infeasible |
| Radicale parser | Malformed/hostile iCalendar or XML | Size limits (`max_resource_size`), defused XML in the bridge, `icalendar` parser, reject unsupported structures, no shell/eval | Parser bugs in a dependency; update promptly |
| Bridge → work tree | A bad merge or a wiped calendar erases the planning record | Byte-splicing edits, flock, per-UID state, trash copies, deletion guard with explicit approval, git history in WLB | An approved mass deletion still deletes; the trash and git history are the recovery |
| Calendar → Markdown | Injected HTML/script in a summary rendered by the console | Strip raw HTML from imported text; rely on the console's existing Markdown sanitization (verify before shipping) | Markdown feature injection (links) is possible but visible |
| Secrets | Password in logs or a committed file | `.env`/htpasswd `0600`, gitignored; logs redact `Authorization`; no password in state DB | Host compromise exposes it |
| Availability | Radicale down stalls the schedule | Bridge holds changes and reports; clients keep local copies; no writes when the server is unreachable | Sync pauses for the outage |
| Audit | "Who changed this?" | JSON log per change with UID and fields (no body text at `info`); conflict records; git in both stores | Content-level audit is local only |

Fail-closed points: Radicale denies by default (`denyall` when auth is not
configured), the bridge makes no Markdown changes when the collection is
unreachable or authentication fails, and deletions require approval above the
guard. The bridge does not retry a `401` in a tight loop, to avoid locking the
account.

Data at rest (calendar resources and the state DB) is protected by host file
permissions, not application encryption; the threat model is the same as the
existing Winnie data directory.

## 9. Cost review

| Resource | Unit cost | Expected volume | Ceiling / control |
|---|---|---|---|
| Third-party API | 0 | 0 calls | No vendor is involved |
| Radicale | local CPU/RAM | idle; ~40 MB RSS, bursts on sync | `max_connections = 20`, per-resource 256 KB |
| Bridge | local CPU | 1,440 runs/day, ~50–100 ms each | Timer interval; per-cycle work bounded by the 24-week window |
| Storage | local disk | ~1–2 KB per event; 1,000 events ≈ 2 MB; Radicale history/cache pruned by its sync-token age (30 days) | Alert above 2,000 events or 50 MB; backup includes it |
| Network | LAN/loopback; phone sync over mobile | a few KB per client sync | No egress to a vendor; phone data plan only |
| Phone app | 0 (F-Droid) or one-time Play purchase | 1 device | Owner's choice |
| Maintenance | one service + one timer + one package | monthly dependency update | Pinned versions, `--check` drift scripts |

There is no paid side effect a user can trigger: no SMS, email, LLM call or
metered API is on this path. A runaway sync cannot spend money; its worst case
is local disk churn, bounded by the collection size and the guards.

## 10. Failure modes and operations

| Symptom | Behavior | Operator action |
|---|---|---|
| Radicale down / timeout | No Markdown writes; status `unreachable`; retry next cycle with backoff | Restart the unit; `status` shows the last success |
| `401` | Stop retrying; alert | Rotate/fix the password in `.env`, reinstall |
| Week file missing for an imported event | Event held in `pending` with the expected path | Run the WLB weekly generator; the next cycle inserts it |
| Duplicate UID | Copy's marker stripped, new UID assigned, warning | None unless it repeats |
| Recurring/multi-day event in the collection | Calendar-only; one warning per resource | Keep it elsewhere or extend the bridge (not v1) |
| More deletions than the guard | No deletions; `held` count and a named alert | Inspect; then `run --approve-deletions` |
| Calendar wiped | Guard blocks; state still has the pairs | Restore backup, or `--rebuild-calendar` if Markdown is the truth |
| Bridge crash mid-cycle | Per-UID state not advanced; next run sees equal sides or retries | None; `verify` reports |
| Phone client reinstall | New local calendar, same server collection; no data loss server-side | Re-add the account; allow one full sync |
| A client's own conflict copy creates a second resource | It has a different UID and no marker, so it imports as a second line | The owner merges or deletes it; the bridge does not guess that two resources are the same item |
| Clock skew | Content comparison is primary; timestamps are only for logging and the conflict winner | Fix NTP if it persists |

The status command reports: last successful cycle, duration, counts, conflicts,
held items, collection reachability, state DB age, and the next timer run. A
repeated failure is pushed through the existing `winnie-push`/ntfy path rather
than only logged.

## 11. Tests and acceptance

Unit (`packages/winnie-calendar-sync`):

- canonical mapping both ways, including all-day, start-only, time zone, inline
  Markdown stripping, note/description round-trip, tags;
- the merge matrix in §6.1, including disjoint and same-field conflicts;
- scope filter (routine, week-scope, `[cal]`, legacy files);
- UID marker parse/emit/preserve and duplicate handling;
- deletion guard thresholds and tombstone behavior;
- idempotency: a second run with no changes returns zero writes.

Integration:

- start a real Radicale 3.9.2 in a temp directory and storage, over HTTP, with a
  test user; the bridge runs against it;
- simulate the phone with direct `PUT`/`DELETE`/`If-Match` calls (including a
  `412` race) and assert the week file and the calendar converge;
- assert every untouched byte of the week file is identical, including the
  badge definitions and the calendar block;
- kill the bridge between the Markdown write and the calendar write, rerun, and
  assert no duplicate and no conflict.

End-to-end on real clients:

1. Add a timed item in the console; within the stated latency it appears in the
   Android system calendar and GNOME Calendar with the right title, date, time
   and description.
2. Retitle and move it on the phone; the line changes text and moves to the
   target week file, with the rest of the file unchanged.
3. Create an event in GNOME Calendar on a free day; the line appears in that
   day's section.
4. Delete in each direction; the trash/guard behaves as specified.
5. Stop Radicale, edit Markdown, restart; the edit is pushed once.
6. Unauthenticated `PROPFIND` and `GET` return `401`; plain HTTP is redirected to
   HTTPS; the password does not appear in either log.

## 12. Rollout

| Phase | Work | Exit gate |
|---|---|---|
| 0 | UID marker in `winnie-schedule` (parser, editor, JSON, skill text, tests); cross-file move; shared flock for API and bridge | Existing tests pass; a byte-identical round-trip on a real week file |
| 1 | Radicale, Caddy site, collection, phone and Ubuntu accounts; **Markdown → calendar only** | Items appear correctly on both clients; no write-back yet |
| 2 | Calendar → Markdown for new and edited items; deletions disabled; pending/duplicate handling | Retitle/move from phone updates the right line; untouched bytes preserved |
| 3 | Deletion propagation with guard and trash, conflict records, status and alerts | Four deletion tests pass; guard blocks a simulated wipe |
| 4 | Backup/restore drill, `verify`, docs in `docs/operations.md`, weekly review of conflicts | Restore from backup reproduces the collection; a week of real use has no unexplained conflict |

The first day of phase 3 runs with `--dry-run` deletions so the owner can see
what would be deleted before it is.

## 13. Decisions needed from the owner

1. **Scope:** `timed` plus `[cal]` (recommended), or every dated item? The first
   keeps the phone calendar readable; the second is literal but noisy.
2. **A dedicated `WLB 计划` calendar** alongside the existing phone calendar
   (recommended), or must the existing personal/vendor calendar itself be the
   one that syncs? The latter changes the hub choice and the privacy trade.
3. **Exposure:** public HTTPS at `dav.hosts.d3v.cn` (recommended, matches the
   console) or LAN/VPN only?
4. **Completion:** keep completed events visible (recommended), make them
   transparent, or cancel them on the phone?
5. **Deletion guard threshold:** 3 items / 20% per cycle (recommended) or a
   different pair? This is the setting that decides how loudly a wipe stops.

Until 1–3 are answered, the design is complete but the implementation defaults
to the recommended values.