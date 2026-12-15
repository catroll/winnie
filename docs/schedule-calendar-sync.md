# Three-way schedule sync: Markdown, phone and Ubuntu

Status: deployed and running. The bridge writes two collections (`WLB 计划`
and the phone mirror `手机镜像`), Ubuntu is connected over CalDAV, GitPIM
syncs two-way on a five-minute timer, and the daily backup covers every state
dir. Last updated: 2026-12-15. **The phone is no longer a CalDAV client**:
DAVx⁵ was replaced by an on-demand sync between the app and the host, designed
in [phone-calendar-sync.md](./phone-calendar-sync.md). The sections below
describe the bridge, which is unchanged.

Redeploy runbook: [calendar-deployment.md](./calendar-deployment.md).

## 1. Goal and decisions

Keep one planned appointment consistent in three places:

1. the weekly Markdown schedule in the WLB `work/` tree (the owner's canonical
   planning record),
2. the phone calendar (Android `CalendarContract`, shown by the system
   calendar app),
3. the Ubuntu calendar (GNOME Calendar through Evolution Data Server).

The owner confirmed three choices on 2026-11-18:

| Decision | Choice |
|---|---|
| What syncs | **Only a day item carrying the `[日程]` tag.** Every other task, routine item, and week-level item is ignored |
| Calendar | A dedicated **`WLB 计划`** collection; the phone's personal calendars stay untouched |
| Public path | **`https://www.markjour.com/winnie-dav/`** for both CalDAV and CardDAV, because `markjour.com` is the domain with ICP filing. Traffic enters nginx on `woodyhosted01.hosts.d3v.cn` and reaches the home host through an SSH reverse tunnel. The older `/winnie-cal/` prefix stays as a calendar alias |

Success is eventual consistency: an edit converges after one client interval
plus one bridge cycle, not instantly. A deletion is either propagated or
blocked by a guard that reports the count; a wiped calendar must not wipe the
schedule.

## 2. Architecture

```
Android (Winnie app) ──HTTPS, on demand──► Winnie API ──┐
Ubuntu (GOA/Evolution) ──CalDAV/CardDAV────────────────┤
                                │  https://www.markjour.com/winnie-dav/
                                ▼
                    nginx on woodyhosted01 (TLS, ICP-filed)
                                │  proxy_pass 127.0.0.1:15232
                                ▼
                    SSH reverse tunnel (restricted key)
                                │
                                ▼
                    Radicale 127.0.0.1:5232
                                ▲
                                │ loopback CalDAV
                    winnie-calendar-sync (timer, 60 s)
                                │
                    WLB work/<yyyy>/Q<q>/<mm>/*.md
```

- **Radicale** is the shared store. It authenticates, authorizes, stores and
  serves iCalendar and vCard; it has no merge logic. Version 3.9.2, pinned,
  GPLv3, run as a separate process.
- **Ubuntu is an ordinary CalDAV client.** GNOME Online Accounts (or Evolution)
  adds an account at the public URL. The phone is not a CalDAV client any more:
  the Winnie app posts its calendar rows to the API, which diffs them against
  this collection and returns the operations the app applies.
- **The bridge** is the only component that understands Markdown. It maps the
  dedicated collection to week-file lines, reconciles by a stable UID, and
  enforces the guards.
- **The home host has no public CalDAV port.** The only listener is loopback;
  the relay is an SSH remote forward, and the key may only open
  `127.0.0.1:15232` on the remote, with no shell.
- **The Android app is the phone client.** It still uploads `CalendarContract`
  rows for the assistant, and its `calendar.create` command still writes to the
  phone's default calendar; the managed `WLB 计划` calendar is synced only when
  the owner presses the sync button.

### Why not a vendor calendar

Google/iCloud/QQ as the hub would put the work schedule in a third-party cloud,
need OAuth and write APIs, and only work if every client uses that vendor. The
ICP constraint also rules out a new self-hosted public domain. The hub-and-relay
design keeps the data on the home host and uses the already-filed domain.

## 3. What maps, and what does not

A second collection, `/winnie/phone/` (`手机镜像`), carries the phone-local
calendar. Items tagged `[手机]` are excluded from `WLB 计划` and published
there; the app never reads it, so the same phone keeps one copy.
A recurring phone event is special: WLB gets two weeks of `[手机] [系列实例]`
lines, the mirror gets **one RRULE event**, and GitPIM gets one event with
`rrule`. The mirror excludes `系列实例` and GitPIM skips it, so the recurring
class is not duplicated as two weeks of instances.

The mirror is a **one-way projection**: a remote-only event is ignored (never
imported as a new line), a remote edit is overwritten from WLB, and a deleted
remote resource is recreated from the line. A CalDAV client that writes into
`手机镜像` cannot create a second WLB line; its change is discarded.
A new event created in the mirror is imported with the `[手机]` tag, keeping
routing stable.

A day item is a candidate when it is an **active plan**: not the `xxx`
template placeholder, not a routine (unless it also carries `[日程]` or
`![重点]`), and not a completed one-off without a UID. Week-level items
(`## 工作事项`) never sync: they have no date.

The sync window is 8 weeks back to 52 weeks forward. A remote event that falls
in a week with no file gets a minimal skeleton from `ensure_week`; the WLB
weekly generator can fill the rest later.

Time syntax:

| Markdown | Meaning | Calendar |
|---|---|---|
| `[日程]` with no time | all-day item | `DTSTART;VALUE=DATE`, `DTEND` next day |
| `[09:30]` | a point in time | 09:30 plus the default duration (30 min) |
| `[09:30~10:30]` | a time range | 09:30–10:30; `-` is accepted on input and normalized to `~` |

Field mapping:

| Markdown | Calendar (`VEVENT`) | Notes |
|---|---|---|
| day section date | `DTSTART` date / start date | The day section is authoritative |
| `` `MM/DD` `` tag | not mapped | Equal to the section by contract; a mismatch is a parse warning |
| `[日程]` | not mapped | Reserved selector; never a `CATEGORIES` entry |
| other tags | `CATEGORIES` | e.g. `[newapi]` |
| item text | `SUMMARY` | Inline Markdown is stripped; the week file keeps the formatting |
| continuation block | `DESCRIPTION` | Round-trips as the note |
| `[x]` | `X-WINNIE-DONE: TRUE` | No standard "done" on `VEVENT`; the phone does not render it |
| `[手机]` | routing tag | Excluded from `WLB 计划`, published to `手机镜像`; imported mirror events get it |
| `![重点]` | `X-WINNIE-PRIORITY: TRUE` + two `VALARM`s | Marked plan; the badge is stripped from `SUMMARY` |
| UID comment | `UID` | One resource per UID at `<uid>.ics` |
| — | `LOCATION`, `ATTENDEE`, `VALARM`, `URL` | Preserved when the bridge rewrites a resource; it writes only its own `X-WINNIE-ALARM` pair |
| — | `RRULE`/`RDATE`/`EXDATE`, multi-day | Not synced in v1; calendar-only, counted in the run report |

Completion is Markdown-owned. `done_policy: keep` (the default) leaves the
calendar event visible when the checkbox is checked. `transparent` and `cancel`
are implemented as optional policies; the round-trip is keyed on
`X-WINNIE-DONE`, so a cancellation set by another client is preserved but does
not check the Markdown item.

### Marked plans (`![重点]`)

A day item carrying the badge is mirrored even without `[日程]`, so the plan
reaches the phone calendar and its OS alarm. The event carries three portable
markers so every client can show it as important, plus two alarms owned by the
bridge:

| Layer | Value | Seen by |
|---|---|---|
| summary prefix | `【重点】…` | every client, including Huawei Calendar and GitPIM |
| iCalendar priority | `PRIORITY:1` | clients that render priority |
| category | `CATEGORIES:重点` | clients that show categories |
| alarms | `VALARM` pair | the phone's OS |

Huawei Calendar's own "重点提醒" toggle is stored inside the Huawei app, not
in `CalendarContract` (the priority column is not exposed by this ROM) and it
is not carried over CalDAV. It cannot be set from the server; the prefix and
`PRIORITY` are the portable substitute.

The bridge strips the prefix when it imports a calendar edit, so the week file
keeps its `![重点]` badge rather than a duplicated title marker.

The event also carries `X-WINNIE-PRIORITY:TRUE` and two alarms owned by the
bridge:

| Alarm | Local time | Trigger |
|---|---|---|
| evening before | T-1 20:00 | `TRIGGER:-PT4H` for an all-day item |
| morning of | T-0 09:00 | `TRIGGER:PT9H` for an all-day item |

The triggers are **durations**, not absolute date-times. DAVx⁵ stores an alarm
as minutes from the event start; an absolute UTC trigger was read as a local
wall-clock time, so a 20:00 alarm arrived as 12:00 and the 09:00 one as 01:00.
A relative trigger maps correctly for all-day and timed items alike.

Rules:

- the badge is stripped from `SUMMARY`; the week file keeps it;
- ticking the box removes only the bridge's alarms (they are marked
  `X-WINNIE-ALARM:TRUE`), so a reminder the owner set on the phone survives;
  the event stays as a completed record;
- unmarking a priority-only item drops it from the calendar; the line stays;
- only items inside the sync window are considered, and a historical ticked
  plan without a UID is left byte-identical (old week files are full of the
  badge and must not gain UID comments).

### CardDAV: shared transport, no Markdown bridge

CardDAV uses the same Radicale, the same `winnie` user and the same SSH tunnel,
but it is **not** mapped into Markdown. Contacts stay a three-way CardDAV sync
between phone, Radicale and Ubuntu; the bridge never reads an address book.

- `/.well-known/carddav` → `/winnie-dav/`.
- Address book: `/winnie-dav/winnie/contacts/`, display name `个人通讯录`.
- `scripts/calendar-service.sh install` creates the address book with a
  `MKCOL` and the CardDAV `addressbook` resourcetype; a second install is a
  no-op (`405`).
- The public entry is neutral (`/winnie-dav/`) so one account URL discovers
  both services. `/winnie-cal/` is a calendar-only alias kept for clients that
  were configured before the neutral path.
- No new state, no new process and no new credential. The data is covered by
  the same `owner_only` rights, tunnel and 0700/0600 permissions.

## 4. Stable identity

A calendar event needs a UID that survives retitling, moving and reordering.
`winnie-schedule` ids are positions, so a trailing HTML comment carries the
identity and is invisible in rendered Markdown:

```markdown
- [ ] `11/18` [09:30~10:30] [日程] 评审邮件模板 <!-- winnie:uid=0f3c1e5a-6b2d-4c9e-8a71-2d4f6b8c0a11 -->
```

- The parser strips the marker from `text`, exposes `Event.uid`, and includes it
  in `parse --json`; `show`/`list` never print it.
- The editor writes the marker back unchanged and never reorders the prefix
  when only the marker is set.
- The bridge assigns a UUID on the first sync of a `[日程]` item. A hand-written
  non-calendar item never gets one.
- Duplicate markers (a copied line) are detected and reported; the first item is
  kept.
- The `winnie-schedule` skill documents that the marker is program-managed and
  must not be edited or copied.

## 5. Reconciliation

### State

`data/schedule-sync/state.sqlite3` holds one row per UID: `href`, ETag, the last
agreed payload (`base`), and timestamps. The payload fields are `summary`,
`note`, `tags`, `done`, `date`, `start`, `end`, `all_day`. The state is memory,
not content: deleting it turns the next run into a first-time pairing.

`data/schedule-sync/trash/<date>/<uid>.md` keeps a removed line, and
`conflicts/<date>.jsonl` records both values of a same-field conflict.

### One cycle

0. Take an exclusive `flock` on the `work/` directory. The console
   `ScheduleService` takes the same lock, so its edits and the bridge cannot
   interleave a read-modify-write.
1. Verify the tree is readable; fetch the calendar collection. Any failure
   changes nothing.
2. Scan every week file, select `[日程]` day items, assign a UID when missing,
   and map them to canonical items.
3. Fetch every resource with `PROPFIND Depth: 1` and `GET` (full listing, ETag
   cache not used in v1: the collection is small and a missed resource would be
   ambiguous).
4. Reconcile each UID by a three-way comparison of `base`, Markdown and the
   calendar.
5. Apply each decision. Markdown edits go through `winnie-schedule`; calendar
   writes use conditional `PUT` (`If-Match` on update, `If-None-Match: *` on
   create). A `412` means another client won the race; the next cycle merges.
   A bridge that sends a malformed `If-Match` fails the same way on every
   cycle instead of once: that was the double-quoted ETag fixed on 2026-12-13
   (see [calendar-activation.md](./calendar-activation.md) §10.2).
6. Read back the result and update the state only after both sides match. A
   crash before that is safe: the next cycle sees equal sides and rebases.
7. Write one JSON log line and the last-run record.

### Three-way merge

| Markdown vs base | Calendar vs base | Action |
|---|---|---|
| unchanged | unchanged | no-op |
| changed | unchanged | push to calendar |
| unchanged | changed | apply to Markdown |
| changed | changed, different fields | merge both |
| changed | changed, same field | configured winner; both values logged |

Default field ownership: `summary`, `note`, `tags`, `done` follow Markdown;
`date`, `start`, `end`, `all_day` follow the calendar. The losing value is
written to `conflicts/<date>.jsonl`; there is no silent loss.

### Creation, deletion, moves

- New Markdown item → create `<uid>.ics` with `SEQUENCE:0`, `DTSTAMP` and the
  configured time zone.
- New calendar resource → append a line to its date's day section, with the
  `[日程]` tag and UID; the note is written in the same operation when present.
- Markdown line gone → delete the resource.
- Calendar resource gone (404 after a successful full listing) → remove the
  Markdown line, after copying the block to `trash/`.
- **Deletion guard:** a cycle that would delete more than 3 resources, more than
  20% (when at least 10 paired items), or anything when the calendar is empty,
  deletes nothing and reports the count. `--approve-deletions` is required.
- **Moves:** a date change moves the whole block (including nested lines) to the
  target week file. If the target week does not exist yet, the change is held;
  the bridge never invents a week skeleton.
- **Tombstones are not implemented in v1 — accepted limitation (2026-12-08).**
  A resource deleted on the server and re-uploaded by a client that has not
  synced since becomes a new Markdown line. The bridge cannot tell that
  re-upload from a genuine new event: without a tombstone table keyed by UID and
  a deletion timestamp, "this resource is gone" and "this resource was never
  seen" are the same observation.

  The alternative is a `deleted` table plus a rule ("ignore a PUT whose UID was
  deleted after the client's last sync"), which needs a per-client sync cursor
  the bridge does not keep. The exposure is bounded and the cost of being wrong
  is low: the owner sees a duplicated line and deletes it, nothing is lost, and
  the line carries the same UID comment as the original so the duplicate is
  recognisable. The accidental-deletion case — the one that actually loses data
  — is covered by `trash/` and the volume guard.

  Revisit if a stale client starts recreating deleted items in practice, or if
  the collection gets a second writer whose sync cursor the bridge can read.

### Additions to `winnie-schedule`

- `Event.uid` and the trailing comment grammar.
- `set_event_uid`, `set_event_note` (replace), `note_replace` in
  `update_event`.
- `move_event_to_week` for a cross-file move.
- `winnie_schedule.lock.tree_lock`, an advisory `flock` on `work/`.
- CLI mutations take the tree lock.

## 6. Deployment

### Public path

```
https://www.markjour.com/winnie-dav/
  → nginx (woodyhosted01)  location ^~ /winnie-dav/
  → proxy_pass http://127.0.0.1:15232/  (X-Script-Name: /winnie-dav)
  → SSH reverse tunnel
  → 127.0.0.1:5232 (Radicale)
```

- `/.well-known/caldav` and `/.well-known/carddav` both redirect to
  `/winnie-dav/`; `/winnie-cal/` remains a live alias for old calendar clients.
- The nginx location lives in the **staticize** repository (`nginx.conf`,
  installed by `tools/deploy-nginx.sh`), because that repository owns the
  markjour vhost.
- The home host's Caddy is **not** used for CalDAV/CardDAV; there is no public
  port on the home host.

### Components and artifacts

| Component | Runs as | Artifact |
|---|---|---|
| Radicale 3.9.2 | user unit `winnie-radicale.service`, loopback 5232 | `deploy/radicale/config.in`, `scripts/calendar-service.sh` |
| Tunnel | user unit `winnie-cal-tunnel.service` | `deploy/systemd/winnie-cal-tunnel.service.in`, `scripts/calendar-relay.sh` |
| Relay watch | user timer `winnie-cal-relay-watch.timer`, 5 min | `deploy/systemd/winnie-cal-relay-watch.*.in`, `scripts/calendar-relay-watch.sh` |
| Sync | user timer `winnie-schedule-sync.timer`, 60 s | `deploy/systemd/winnie-schedule-sync.*.in`, `scripts/schedule-sync.py` |
| Bridge package | Python | `packages/winnie-calendar-sync` |
| Host config | `apps/api/config.yaml` `schedule_sync` | password in `apps/api/.env` (`WINNIE_CALDAV_PASSWORD`) |
| Remote account | `winnie-cal` on woodyhosted01, key-only, no shell | provisioned by `scripts/calendar-relay.sh` |
| Address book | collection `/winnie/contacts/` (`个人通讯录`) | created by `scripts/calendar-service.sh` |
| State | `data/schedule-sync/` | gitignored |

The remote key is restricted with
`restrict,port-forwarding,permitlisten="127.0.0.1:15232"`; sshd must keep
`GatewayPorts no`. The account has `/usr/sbin/nologin`.

### Commands

```bash
make calendar-install       # Radicale, credentials, units, timer
make calendar-check         # diff installed units/config against git
make calendar-status        # unit states, loopback Radicale and the public path
make calendar-relay ARGS=provision|check|test
make calendar-backup        # snapshot Radicale + the bridge state
make calendar-backup-check  # restore the newest snapshot in a scratch dir
make calendar-test          # schedule + sync tests
apps/api/.venv/bin/python scripts/schedule-sync.py --dry-run
apps/api/.venv/bin/python scripts/schedule-sync.py --status
```

### Clients

Phone (Winnie app, on demand):

1. Install the app and grant the Calendar and Contacts scopes.
2. Account → *Calendar & contacts sync* → *Sync now*: the app creates the local
   `WLB 计划` calendar, posts its rows, applies the returned operations and then
   exports the contact snapshot.
3. There is no account, no sync interval and no background sync. See
   [calendar-deployment.md](./calendar-deployment.md) §5 and
   [phone-calendar-sync.md](./phone-calendar-sync.md).

Ubuntu (GNOME 50 / GOA 3.58):

1. Settings → Online Accounts → *Calendar, Contacts and Files*, URL
   `https://www.markjour.com/winnie-dav/`, credentials; turn **Files** off and
   leave Calendar and Contacts on.
2. If the provider is not offered, `sudo apt install evolution`, add a CalDAV
   calendar there, and GNOME Calendar shows it through EDS.

The bridge uses loopback (`http://127.0.0.1:5232/winnie/wlb/`), not the public
path; only the clients use the relay. DAVx⁵ should be given
`https://www.markjour.com/winnie-dav/`; it then sees both the `WLB 计划`
calendar and the `个人通讯录` address book. GNOME Online Accounts (or
Evolution) accepts the same URL; enable Contacts if the owner wants the address
book on Ubuntu.

## 7. Verification evidence

Run on 2026-11-18 on this host:

- Radicale 3.9.2 under Python 3.14.4, loopback: `MKCALENDAR` 201, `PUT` 201 with
  ETag, `PROPFIND` 207, `REPORT sync-collection` with a sync-token, stale
  `If-Match` 412, `DELETE` 200.
- Real Radicale E2E on a scratch tree: two items pushed, second run zero pushes,
  Markdown got the UID comments.
- Public path: `/.well-known/caldav` and `/.well-known/carddav` → 301;
  unauthenticated `PROPFIND` → 401; authenticated `PROPFIND` → 207 with
  principal `/winnie-dav/winnie/`; calendar home lists
  `/winnie-dav/winnie/wlb/`; `PUT` → 201; `GET` returns the event; `DELETE` →
  200.
- CardDAV: `addressbook-home-set` → `/winnie-dav/winnie/`; address book
  `个人通讯录` created with `MKCOL` 201; a test vCard `PUT` 201, `GET`
  returned `UID`/`FN`/`TEL`, `DELETE` 200; `/winnie-cal/` still works for
  calendar clients.
- The bridge itself was pointed at the public base with a scratch collection:
  one item pushed, the second run was a no-op, and an approved deletion removed
  it; the scratch collection was then deleted.
- Real WLB item: added one `[日程]` item, one cycle pushed it
  (`SUMMARY`, `DTSTART;TZID=Asia/Shanghai`, `DTEND`, `UID`,
  `X-WINNIE-DONE`), deleted the remote resource, one approved cycle removed the
  line, and the week file compared **byte-identical** to its pre-test backup.
- `make calendar-test`: 131 schedule tests + 10 sync tests pass.
- `make calendar-check`: installed units and config match the templates.

Test events were removed afterwards; the real collection was empty when the
timer was restarted. A single test artifact remains under
`data/schedule-sync/trash/2026-11-18/` by design.

## 8. Security review

| Boundary | Risk | Mitigation | Residual |
|---|---|---|---|
| Internet → markjour nginx → tunnel | Unauthenticated calendar/contact access | HTTPS only; HTTP Basic over TLS; 64-hex-character password; `owner_only`; no public port on the home host | A leaked password gives calendar and contact access until rotated |
| Remote web host | Root on woodyhosted01 can read the proxied Basic header and the calendar stream | The host is the owner's, already trust boundary for the blog; no password is stored there; the tunnel key is restricted and cannot open a shell | Web-host compromise exposes the relay while the tunnel is up |
| Tunnel key | Key theft grants port forwarding | `restrict,port-forwarding,permitlisten="127.0.0.1:15232"`, no shell, key mode 600, only remote loopback listener | An attacker with the key can impersonate the local Radicale port |
| Password guessing | Online brute force | Radicale `auth.delay=1`, failed-login cache, 20-connection cap; strong password | Slow guessing remains theoretically possible |
| Radicale parser | Hostile iCalendar/vCard/XML | Resource size limits; `icalendar` parser; defused XML in the bridge; unsupported structures skipped | Dependency parser bugs; update promptly |
| Bridge → work tree | A bad merge or wipe erases the plan | Byte-splicing edits, shared flock, per-UID state, trash, empty-calendar and volume guards, WLB git history | Approved mass deletion still deletes; trash/git are recovery |
| CardDAV data | Contact names and phone numbers on the same public endpoint | Same TLS, Basic auth, `owner_only`, loopback Radicale and 0700/0600 files | Contacts are more sensitive than events; a leaked password exposes both |
| Calendar → Markdown | Injected HTML in a summary | Inline Markdown is stripped for `SUMMARY`; imported text is plain; the console's renderer must still sanitize Markdown (checked by existing behaviour) | Markdown link injection is visible to the owner |
| Secrets | Password in logs or git | `.env`/htpasswd mode 0600, gitignored; no password in state; logs redact Authorization | Host compromise exposes it |
| Availability | Tunnel down, bridge down | systemd restarts the tunnel; bridge holds and retries; no writes when the calendar is unreachable | Clients fail until the tunnel recovers |

Fail-closed: Radicale's auth default is deny; the bridge changes nothing when
the collection is unreachable or authentication fails; deletions require the
guard. Data at rest is protected by host permissions (0700 directories, 0600
files), not application encryption.

## 9. Cost review

| Resource | Cost | Volume | Ceiling |
|---|---|---|---|
| Third-party API | 0 | 0 | None involved |
| Radicale | local CPU/RAM | idle, ~40 MB RSS | 20 connections, 256 KB/resource |
| Bridge | local CPU | 1,440 runs/day, ~1 s | 60 s timer, 120 s start timeout |
| Tunnel | one SSH connection | idle keepalive | systemd restart every 5 s on failure |
| Storage | local disk | ~1–2 KB/event; history/cache | 50 MB alert target; backup includes it |
| Egress | mobile client sync only | a few KB per sync | No vendor egress |
| Phone app | 0 (F-Droid) or one-time Play purchase | 1 device | Owner's choice |

There is no user-triggerable paid side effect on this path: no SMS, email, LLM
call or metered API. The worst case is local disk churn, bounded by the event
count and the guards.

## 10. Failure modes and operations

| Symptom | Behaviour | Action |
|---|---|---|
| Radicale down | Bridge reports `unreachable`, changes nothing; clients get 502/connection error | `make calendar-status`, restart the unit |
| Tunnel down | nginx 502; bridge still works locally | `systemctl --user status winnie-cal-tunnel`; `calendar-relay test` |
| Relay watch | One push after three failed probes (~15 min), one on recovery | `scripts/calendar-relay-watch.sh --status` |
| `401` | Bridge stops; alert | Fix/rotate `WINNIE_CALDAV_PASSWORD`, recreate htpasswd |
| Week file missing | Event held; no skeleton invented | Run the WLB weekly generator |
| Duplicate UID | First kept, duplicate reported | Inspect the week file |
| Recurring/multi-day event | Calendar-only; counted as skipped | Keep it out of the collection |
| Deletion guard | No deletions; count reported | Inspect, then `--approve-deletions` |
| Calendar wiped | Empty-calendar guard blocks | Restore backup, or approve with a reason |
| Bridge crash | No state advance; next cycle rebases | `verify`/dry run |
| Phone reinstall | Local calendar recreated; server data intact | Re-add the account, one full sync |
| Client conflict copy | Second UID imports as a second line | Owner merges; the bridge does not guess |

Status command: last successful cycle, counts, linked items, collection
reachability, state path. The timer's JSON log is in the user journal.
`make calendar-status` prints the loopback answer and the public answer; the
relay watch keeps the public one honest between manual checks.

### Monitoring the public path

`systemctl is-active winnie-cal-tunnel.service` is not a health signal. On
2026-12-05 the unit restarted **619 times** during a DNS outage and reported
`active` throughout, because each restart succeeded; only the far end knew. The
watch therefore probes the public URL itself, every five minutes, and reports a
transition rather than a tick:

- `WINNIE_RELAY_FAILURES` (default 3) consecutive failures before an alert,
  because the tunnel reconnects on its own after a blip;
- one push on the way down and one on the way back, never one per probe;
- the push is a durable row (`POST /api/v1/push/notify`), so an alert raised
  while the phone is offline arrives on its next connect;
- if the API is down there is nowhere to send: the failure goes to the journal
  and the state file keeps `alerted=0`, so the next run retries.

State lives in `~/.local/state/winnie/calendar-relay-watch.state` (0600) and is
readable with `--status`; `--dry-run` probes without notifying.

### Backups

The database snapshot does not cover this feature. `data/winnie.db` holds the
task board; the calendar lives in `~/.local/state/winnie/radicale`, and the
pairing in `data/schedule-sync`, so a perfect database restore would leave an
empty calendar.

| Command | What it does |
|---|---|
| `make calendar-backup` | `<stamp>/calendar.tar.gz` plus `MANIFEST` under `~/.cache/winnie-backup/calendar/`, pruned after 30 days |
| `make calendar-backup-check` | extracts the newest snapshot into a scratch dir, checks the bridge SQLite, starts a throwaway Radicale on a free port from the tracked config, and round-trips an event |

The daily `winnie-backup.timer` runs both scripts. The archive excludes
`.Radicale.lock` and `.Radicale.cache` (derived sync tokens; a client without
them does one full resync). The CalDAV password is **not** in the archive — it
stays in `apps/api/.env`, so a restore on a new host also needs the password or
a fresh `make calendar-install`.

## 11. Tests

- `packages/winnie-schedule/tests`: parser UID marker, time point/range,
  editor preservation, cross-week move, byte-identical unrelated content.
- `packages/winnie-calendar-sync/tests`: canonical mapping, first push,
  idempotent second run, Markdown→calendar, calendar→Markdown, new event import,
  remote deletion with trash, deletion guard, dry run, recurring skip, and
  calendar-only property preservation (LOCATION, VALARM).
- `apps/api/tests` schedule tests pass unchanged.

Real clients (DAVx⁵ on the phone, GNOME Calendar on Ubuntu) were connected on
2026-12-13; the phone create/update/delete and the Ubuntu create paths are
verified in [calendar-activation.md](./calendar-activation.md) §10.4.

## 12. Rollout status

| Step | State |
|---|---|
| UID marker, `[日程]`, time syntax, cross-week move, flock | Done |
| Radicale, credentials, units, timer, tunnel | Deployed |
| markjour nginx relay and discovery redirects | Deployed |
| Public CalDAV PUT/GET/PROPFIND/DELETE | Verified |
| CardDAV discovery, address book, vCard PUT/GET/DELETE | Verified |
| One real WLB item end to end, byte-identical restore | Verified |
| Phone DAVx⁵ account | **Done 2026-12-13**: account connected, calendar row created, create/update/delete verified; see the activation doc |
| Ubuntu GNOME/Evolution account | Account reads and writes (Evolution-created event imported 2026-12-13); switching GOA **Files** off and the neutral `/winnie-dav/` URL remain cleanup |
| `[重点]` plans in `WLB 计划` with a `VALARM` | **Done 2026-12-13**: mirrored with `X-WINNIE-PRIORITY` and two relative alarms; ticking removes only the bridge alarms |
| GitPIM two-way sync | **Running 2026-12-13** every 5 min (`winnie-pim-sync.timer`); deletion import and conflict log pending; see [gitpim-sync.md](./gitpim-sync.md) |
| Two-client conflict scenario | Unit-tested; real-device run pending |
| Backup and restore rehearsal | Done (2026-12-08): snapshot, scratch restore with a real item, event round trip |
| Public relay check and outage alert | Done (2026-12-08): `make calendar-status`, `winnie-cal-relay-watch.timer`, push on transition |
| Tombstone suppression | Decided 2026-12-08: not implemented, accepted limitation (§5) |

## 13. Remaining work

1. Keep [calendar-activation.md](./calendar-activation.md) as the reinstall
   checklist; the 2026-12-13 activation and its three incident write-ups live
   there. Re-run the six-row acceptance table after any client or ROM change.
2. Add the `个人通讯录` address book to the phone and Ubuntu contacts if the
   owner wants contact sync; CardDAV has no Markdown bridge.
3. Build the GitPIM two-way bridge described in
   [gitpim-sync.md](./gitpim-sync.md). It is a separate writable store, not a
   mirror; the identity and deletion rules are the load-bearing parts.

Deliberately not done: linger. The owner's standing decision (2026-11-18) is
that the user units run only while a login session exists on this host, so the
timer and tunnel starting at login is the intended behaviour, not a gap.
