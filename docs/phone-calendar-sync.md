# Phone calendar and contacts sync without DAVx⁵

Status: design agreed 2026-12-15; server and app implementation in progress.
The schedule bridge itself is unchanged and documented in
[schedule-calendar-sync.md](./schedule-calendar-sync.md); deployment steps are in
[calendar-deployment.md](./calendar-deployment.md).

## 1. Goal

Sync the phone's calendar and address book with the Winnie host **on demand**:
the owner opens the app, presses one button, and the phone converges with the
server. No background sync, no CalDAV client on the phone, and no second app.
DAVx⁵ is removed; Radicale stays because Ubuntu and other desktops still speak
CalDAV.

The phone remains a dumb executor:

- it uploads the current calendar rows and the contact snapshot;
- it applies the create/update/delete operations the server returns;
- it never parses iCalendar, never speaks CalDAV, never stores the CalDAV
  password, and has no account or sync adapter.

All protocol work, timezone handling, UID assignment and conflict policy stay on
the host, next to the already tested bridge.

## 2. Architecture

```text
WLB Markdown ──schedule-sync (60 s)──► Radicale /winnie/wlb/  "WLB 计划"
      ▲                                        │
      │                                 GET/PUT/DELETE (server-side)
      │                                        ▼
      │                         POST /api/v1/phone/devices/{id}/calendar-sync
      │                                        ▲  ops
      └── phone edits land here ◄──────────────┘
                                        Winnie app (button)
```

Radicale remains the hub for every client: the phone's edits are written to
Radicale by the host, and the existing bridge turns them into week-file lines.
Ubuntu keeps reading and writing the same collection, so phone and desktop see
one another exactly as before.

## 3. Calendar sync protocol

### 3.1 Request

`POST /api/v1/phone/devices/{device_id}/calendar-sync`, bearer token as for the
other phone routes.

```json
{
  "calendar": "WLB 计划",
  "since": "2026-10-20",
  "until": "2027-12-14",
  "events": [
    {
      "event_id": "42",
      "uid": "0b3f...",
      "title": "带图图去上课",
      "description": "",
      "location": "",
      "all_day": false,
      "starts_at": "2026-12-15T09:00:00+08:00",
      "ends_at": "2026-12-15T10:00:00+08:00",
      "timezone": "Asia/Shanghai",
      "recurrence": ""
    }
  ]
}
```

- `events` is the **complete** set of rows of the managed calendar inside
  `[since, until]`; an event outside the window is invisible to this sync.
- `uid` is the server's UID for that row, from the app's uid map. It is empty
  for a row the owner created on the phone since the last sync.
- All-day rows carry UTC midnight instants; `timezone` recovers the local date.
- `recurrence` is an RRULE body without the `RRULE:` prefix, or empty.
- `event_id` is the `CalendarContract.Events._ID`.

### 3.2 Response

```json
{
  "ok": true,
  "linked": 26,
  "ops": [
    {"op": "create", "uid": "9f2a...", "event": {"...": "..."}},
    {"op": "update", "event_id": "42", "uid": "0b3f...", "event": {"...": "..."}},
    {"op": "delete", "event_id": "41", "uid": "77aa..."}
  ],
  "assignments": [{"event_id": "77", "uid": "c1d2..."}],
  "conflicts": [{"uid": "0b3f...", "reason": "phone wins", "fields": ["title"]}],
  "deleted_remote": 1,
  "guards": {"deletions_skipped": 0, "window": ["2026-10-20", "2027-12-14"]},
  "errors": [],
  "message": ""
}
```

- `ok` is false when `errors` is non-empty; the app shows both and retries the
  failed rows on the next manual sync.
- `event` has the same shape as a request row minus `event_id`/`uid`.
- `create` means the resource already exists on the host; the app inserts it and
  records `event_id → uid`.
- `update` carries the **full** field set, not a patch; the app overwrites.
- `assignments` tell the app which uid a newly created phone row received.
- `conflicts` are informational; the phone's edit won and was pushed.
- Ops are applied in the order received. Applying an update or delete for a
  missing `event_id` is not an error.

### 3.3 Server algorithm

State lives in `data/phone-device-sync/state.sqlite3`, keyed by
`(device_id, uid)`: `href`, `etag`, `remote_hash`, `phone_hash`, `event_id`.
The hashes are normalized field sets; they make the three-way comparison.

1. List the collection and parse every `VEVENT` (`icalendar`), yielding
   `uid → (href, etag, fields, raw)`.
2. Match request rows to state by `uid`. A row without `uid` is matched to an
   unmapped remote event by content signature (title + start + all-day) when
   that signature is unique; otherwise it becomes a new remote event.
3. Per uid, compare the phone row and the remote event with the stored base:
   - only phone changed → write the phone fields to Radicale (conditional PUT);
   - only remote changed → return an `update` op;
   - both changed → **phone wins**: PUT to Radicale and record a conflict;
   - neither changed → refresh the ETag only.
4. A mapped phone row that disappeared inside the window is a phone deletion.
   Delete the remote resource, unless the remote changed since the base: then
   the phone's copy is restored (the deletion loses) and a conflict is recorded.
5. A remote resource that disappeared while the phone row still exists is a
   remote deletion: return a `delete` op and drop the state.
6. A new remote resource becomes a `create` op; a new phone row becomes a new
   remote resource plus an `assignment`.
7. Refresh state from what was actually written and returned.

Guards, mirroring the bridge:

- more than 10 deletions, more than 20 % of ≥10 linked events, or an empty
  request while the state holds linked events → no remote deletions; an empty
  request restores every event on the phone instead.
- a phone row with no title is skipped and reported in `message`.

### 3.4 Event fields

| Field | Notes |
|---|---|
| `title` | `SUMMARY`; required, non-empty |
| `description` | `DESCRIPTION` |
| `location` | `LOCATION` |
| `all_day` | `DTSTART;VALUE=DATE`, `DTEND` next day |
| `starts_at` / `ends_at` | ISO 8601 instants, compared as UTC |
| `timezone` | IANA id, default `Asia/Shanghai` |
| `recurrence` | `RRULE` body, passed through; never expanded here |

A phone edit patches only these properties of the existing resource, so
`X-WINNIE-DONE`, `X-WINNIE-PRIORITY`, alarms, attendees and the timezone block
survive. A new phone event is written as a minimal `VEVENT`; the bridge imports
it as a normal week-file line on its next cycle.

## 4. Contacts sync (one way, phone → host)

`POST /api/v1/phone/devices/{device_id}/contacts-sync` reads the contact
snapshot the app already uploads (`phone_contacts`) and writes vCards into the
Radicale address book `/winnie/contacts/` (`个人通讯录`).

- identity: `(device_id, external_id)` in
  `data/phone-contacts-sync/state.sqlite3`; the vCard UID is
  `winnie-phone-<sha1(device_id:external_id)[:16]>`, the href `<uid>.vcf`.
- fields: `FN`, `N` (from the display name), every `TEL`, every `EMAIL`, `ORG`,
  `BDAY` when the snapshot has a birthday, `X-WINNIE-STARRED`.
- a changed contact is PUT with its ETag, a new one with `If-None-Match: *`,
  a vanished one is DELETEd under the same guards as the calendar (10 / 20 % /
  empty snapshot skips deletions).
- desktop edits are not pushed back to the phone in v1; the phone's snapshot
  wins, which matches the existing one-way `[手机]` policy. The phone's system
  address book is never written by the app.

## 5. App responsibilities

- `Sync` action in the Account tab: "同步日程与通讯录".
- Ensure the local calendar exists: create a calendar row named `WLB 计划` with
  `ACCOUNT_TYPE_LOCAL` (no sync adapter, no account). If the provider refuses,
  report the error and leave the existing setup untouched.
- Build the request rows for the window (8 weeks back, 52 weeks forward) plus
  every row whose `event_id` is in the uid map, so an event moved out of the
  window is still reported and is not mistaken for a deletion; keep the uid map
  (`event_id → uid`, `SharedPreferences`), apply the ops, then call
  `contacts-sync` after the snapshot upload has run.
- Show the report: linked, ops applied, conflicts, guard warnings, errors. A
  failed op is reported and retried by the next manual sync; nothing is silent.
- No background sync: the action runs once, in the foreground, and ends.

## 6. Configuration

`apps/api/config.yaml`:

```yaml
phone_calendar:
  enabled: true
  calendar_name: WLB 计划
  window_back_weeks: 8
  window_forward_weeks: 52
  state_dir: ../../data/phone-device-sync
  max_deletions_per_sync: 10
  max_deletion_fraction: 0.2
phone_contacts_sync:
  enabled: true
  collection: /winnie/contacts/
  state_dir: ../../data/phone-contacts-sync
  max_deletions_per_sync: 10
  max_deletion_fraction: 0.2
```

The Radicale URL, user and password come from `schedule_sync` (same host, same
credential). The password stays in the vault and `apps/api/.env`.

## 7. Rollout

1. Deploy the server part; `make calendar-test` and the new tests pass. The API
   reads `config.yaml` at start: `systemctl --user restart winnie-api.service`
   after adding the two config sections.
2. Build and sideload the app; on the phone create the `WLB 计划` local calendar
   through the first sync, then press sync twice and check the system calendar.
3. Remove the DAVx⁵ account (which also removes its calendar rows), uninstall
   DAVx⁵, grant the app nothing new.
4. Verify the round trip: phone edit → next bridge cycle → week file; WLB edit →
   next manual sync → phone; phone-created event → week-file line.
5. Run the contacts sync once; check `个人通讯录` and Ubuntu.

Rollback: reinstall DAVx⁵, restore its account, and leave the app's sync unused;
the server side is additive and can be disabled with `enabled: false`.

## 8. Security and cost

| Boundary | Risk | Mitigation |
|---|---|---|
| App → API | Calendar/contact rows over the network | Existing TLS + bearer session; device id checked against the user |
| API → Radicale | Credential on the host only | Same loopback user; the phone never holds the CalDAV password |
| State dirs | Personal data at rest | Owner-only permissions, same as the bridge state |
| Deletions | A wiped phone deleting the calendar | Guards: count, fraction and empty-snapshot refusal |
| Cost | None | Local CPU/disk; no paid API, no background timer for the phone |

## 9. Out of scope (v1)

- background sync of the phone, and push of server changes without opening the
  app;
- server → phone contact writes (the system address book is not touched);
- recurring event expansion on the phone path (RRULE is passed through);
- DAVx⁵'s CardDAV account model (separate address-book group on the phone).
