# Activating the calendar clients

Status: prepared 2026-12-13, **phone and Ubuntu connected and verified the same
day** (see section 10). Keep this as the reinstall and reference checklist.
The design, field ownership and guards are in
[schedule-calendar-sync.md](./schedule-calendar-sync.md); redeploy from
[calendar-deployment.md](./calendar-deployment.md). This file is only what to
do and what to observe.

> 2026-12-15: the phone client described below (DAVx⁵) was replaced by the
> Winnie app's on-demand sync ([phone-calendar-sync.md](./phone-calendar-sync.md)).
> The DAVx⁵ sections stay as the incident record; the deployment steps for a new
> phone are in [calendar-deployment.md](./calendar-deployment.md) §5.

## 1. Where it stands (2026-12-13)

| Check | Result |
|---|---|
| Bridge timer | `winnie-schedule-sync.timer`, every 60 s, `ok: true` |
| Paired items | **0** (`scripts/schedule-sync.py --status`) |
| Live resources in `winnie/wlb` | **0** (only `.Radicale.cache/history`) |
| `[日程]` items in `work/2026` | **0** (one prose mention only) |
| Phone DAVx⁵ | never connected; no DAVx⁵ request in 7 days of Radicale logs |
| Ubuntu GOA/Evolution | account exists, Evolution 3.56.2 polls every 30 min (207) |
| GitPIM | separate store, 0 events, no CalDAV/ICS |

Nothing is broken: the pipe is running, but no item is selected by `[日程]`
and the phone has no account. The fix is the fixture in section 4 plus the
device steps below.

## 2. Preconditions

- [ ] `winnie` password from the KeePassXC vault (the
      `WINNIE_CALDAV_PASSWORD` copy in `apps/api/.env` is a runtime cache).
- [ ] Public base `https://www.markjour.com/winnie-dav/` (neutral path; the
      old `/winnie-cal/` is an alias).
- [ ] Two temporary `[日程]` items, so one can be deleted while another stays
      alive (the deletion guard holds a deletion that would empty the
      calendar).

## 3. Phone: DAVx⁵

- [ ] Install DAVx⁵ 4.5.x (F-Droid or Play).
- [ ] Add account → *Login with URL and user name*: URL
      `https://www.markjour.com/winnie-dav/`, user `winnie`, password.
- [ ] Select `WLB 计划`. Select `个人通讯录` only if contact sync is wanted;
      the bridge never touches contacts.
- [ ] Account settings → sync interval **15 minutes**.
- [ ] Android battery: Settings → Apps → DAVx⁵ → Battery → *Unrestricted*.
      On Huawei also Settings → Battery → App launch → DAVx⁵ → *Manage
      manually* with all three switches on. Do the same for the Winnie app;
      its push service dies with the process otherwise.
- [ ] Verify the system calendar app lists `WLB 计划`.

## 4. Ubuntu: GOA / Evolution

The account already exists, so edit it instead of adding a second one.

- [ ] Settings → Online Accounts → the `winnie@www.markjour.com` account.
- [ ] Change the URL to `https://www.markjour.com/winnie-dav/` and turn
      **Files** off; keep Calendar and Contacts on.
- [ ] If the provider is not offered, add a CalDAV calendar in Evolution
      directly; GNOME Calendar shows it through EDS.
- [ ] Evolution calendar properties → refresh every **5 minutes** (the default
      30 minutes is fine for production, slow for acceptance).

## 5. Fixture

The bridge selects only day items carrying `[日程]`, inside the sync window
(back 8 weeks, forward 52). Run:

```bash
WS=~/Projects/Mine/winnie/packages/winnie-schedule
sc() { PYTHONPATH="$WS/src" python3 -m winnie_schedule --root ~/Projects/Mine/WLB "$@"; }
sc add 2026-12-14 "日历验收 A（临时）" --time 15:00~15:30 --tag 日程
sc add 2026-12-14 "日历验收 B（临时）" --time 16:00~16:30 --tag 日程
```

Within one bridge cycle each line gets a trailing
`<!-- winnie:uid=... -->` and one `PUT` appears in the journal:

```bash
apps/api/.venv/bin/python scripts/schedule-sync.py --status   # linked: 2
journalctl --user -u winnie-schedule-sync -n 5 --no-pager      # pushed: 2
```

## 6. Acceptance

Do each row in both directions; record the observed latency (bridge cycle
60 s plus the client interval).

| # | Act | Expected |
|---|---|---|
| 1 | Phone creates `手机→WLB 测试`, taps *Sync now* | a `[日程]` line with a UID comment appears in the week file |
| 2 | Phone retitles it | `sc show 2026-12-14` shows the new title |
| 3 | Phone deletes A (B still present) | A's line removed, block in `data/schedule-sync/trash/<date>/` |
| 4 | `sc update ... --time 17:00~17:30` on B | phone and Ubuntu events move |
| 5 | `sc delete ... B` | the remote resource disappears on both clients |
| 6 | Ubuntu creates an event | a new line with `[日程]` and a UID appears |

If a client creates an event that belongs to the phone's personal calendar,
select the `WLB 计划` calendar explicitly; the bridge only accepts events in
its own collection.

## 7. Failure handling

| Symptom | Check | Action |
|---|---|---|
| `401` | password from the vault | rotate the htpasswd and `.env`, rerun `make calendar-install` |
| DAVx⁵ shows `404` | collection path | `make calendar-install`; confirm `/winnie-dav/winnie/wlb/` |
| No `PUT` after a phone edit | Radicale journal, DAVx⁵ last sync | *Sync now*; check the account is not paused |
| Line added but no event | item lacks `[日程]` or is outside the window | retag or move the date |
| Deletion held | guard counted it | keep one event alive, or run the bridge with `--approve-deletions` after inspecting |

## 8. Cleanup

```bash
sc delete --week 2026-12-14 --match "日历验收"
apps/api/.venv/bin/python scripts/schedule-sync.py --status   # linked: 0
```

Deleting both lines at once is allowed (2 ≤ 3 and fewer than 10 paired
items); the calendar is not empty when the cycle starts, so the guard does
not fire.

## 9. Evidence to record

On completion, put these on the owning task: `linked` count, one bridge log
line with `pushed`/`pulled`, the Radicale user agent line for DAVx⁵ and
Evolution, the measured create/edit/delete latency, and any conflict file
under `data/schedule-sync/conflicts/`.

## 10. Known issues and adb diagnostics (2026-12-13)

This is the incident record: what failed, why, and how it was found. It is the
part worth reading before the next phone setup.

### 10.1 The phone calendar has no `WLB 计划`

**Symptom.** DAVx⁵ had an account and its account page listed `WLB 计划`, but
the system calendar app showed no such calendar, and the bridge stayed at
`linked: 0`. Radicale saw DAVx⁵ discovery (`PROPFIND /winnie/`) but never a
request for `/winnie/wlb/`.

**Cause.** Two conditions, both required, and both independent of the account
existing:

1. DAVx⁵ creates the Android calendar row during its **calendar sync**, not
   when the account is added. The system calendar app lists rows in
   `CalendarContract`, so until that sync runs the collection exists on the
   server but not on the phone. The collection toggle also has to be on; a
   collection left unchecked at account creation never syncs.
2. The sync cannot insert that row without `WRITE_CALENDAR`. The owner reports
   the calendar and contacts permissions were switched off before this
   session; granting them after the account already existed removed the
   blocker, and the first manual sync then created the calendar.

The account looked healthy throughout because discovery only needs the network
and the credentials. Check the permission state before blaming the network:

```bash
$ADB shell dumpsys package com.cozyla.davx | grep -A12 'runtime permissions'
```

Expected: `READ_CALENDAR`, `WRITE_CALENDAR`, `READ_CONTACTS` and
`WRITE_CONTACTS` all `granted=true`. `POST_NOTIFICATIONS` is still `false` on
this phone, which only hides DAVx⁵'s own sync-error notifications; it does not
affect calendar sync. Both DAVx⁵ and the Winnie app are already on the Doze
allowlist (`dumpsys deviceidle whitelist`), so battery policy was not the
cause here.

**Fix.** Check the collection toggle in the account page, then tap
**Synchronize now**. Verify the row:

```bash
ADB=~/Projects/Mine/winnie/.android-sdk/platform-tools/adb
$ADB shell 'content query --uri content://com.android.calendar/calendars \
  --projection _id:account_name:account_type:calendar_displayName:visible:sync_events'
```

Expected: one row with `account_name=winnie`, `account_type=bitfire.at.davdroid`,
`calendar_displayName=WLB 计划`, `visible=1`, `sync_events=1`. Then check the
calendar app's *show calendars* list; the DAVx⁵ group should now contain it.

### 10.2 Edits fail with `412 precondition failed`

**Symptom.** Adding a phone event reached the WLB file, but changing its time
in the schedule never reached the calendar. Every bridge cycle ended with
`PUT ...: precondition failed`.

**Cause.** The CalDAV client kept the quoted ETag from the HTTP header
(`"17eb..."`) and then formatted `If-Match` again as `f'"{etag}"'`, sending a
double-quoted value (`""17eb...""`). Radicale compares the wire form exactly,
so every update (and delete) of an existing resource returned 412. The fake
CalDAV server in the tests hid it by calling `.strip('"')` before comparing.

**Fix (commit with the ETag normalization).**

- `Response.etag` now strips the surrounding quotes, so every internal value is
  bare.
- `put`/`delete` wrap the value exactly once with `_quoted()`.
- The fake server in `packages/winnie-calendar-sync/tests/conftest.py` now
  compares `If-Match` with the exact quoted wire form, so the regression
  cannot pass again.

After the fix the same cycle pushed the changed time and DAVx⁵ pulled it.

### 10.3 adb recipe used for the diagnosis

The phone was attached over USB with USB debugging; `adb` is not on `PATH`,
use the SDK copy:

```bash
ADB=~/Projects/Mine/winnie/.android-sdk/platform-tools/adb

$ADB devices -l
$ADB shell pm list packages | grep -i dav          # com.cozyla.davx here
$ADB shell dumpsys account | grep -i davdroid      # account exists
$ADB shell 'content query --uri content://com.android.calendar/events \
  --projection _id:calendar_id:title:dtstart --where "calendar_id=4"'
```

Creating a test event from the shell has two traps: a space in the title
splits the argument unless the whole command is passed as one quoted string,
and the projection is colon-separated, not comma-separated:

```bash
$ADB shell 'content insert --uri content://com.android.calendar/events \
  --bind calendar_id:i:4 --bind "title:s:手机→WLB 测试" \
  --bind dtstart:l:1797231600000 --bind dtend:l:1797233400000 \
  --bind eventTimezone:s:Asia/Shanghai --bind allDay:i:0'
```

After the event is synced, `_sync_id` holds the `.ics` resource name and
`dirty` returns to 0; that is the quickest proof DAVx⁵ uploaded it:

```bash
$ADB shell 'content query --uri content://com.android.calendar/events \
  --projection _id:title:dirty:_sync_id --where "calendar_id=4"'
$ADB logcat -c && $ADB logcat -d | grep davx5      # after tapping Synchronize now
```

The FAB is the only reliable trigger from adb: `adb shell input tap 566 2151`
on the account page. DAVx⁵ exposes no sync broadcast.

### 10.4 Acceptance result (2026-12-13)

| Direction | Test | Result |
|---|---|---|
| Phone → WLB | CalendarContract event `手机→WLB 测试` 12/14 15:00 | line imported with `[日程]` and UID; then time changed |
| WLB → Calendar | `sc update ... --time 16:00~16:30` | ICS changed; DAVx⁵ pulled; phone row `dtstart` moved to 16:00 |
| WLB → delete | removed both test lines | bridge `deleted: 2`; collection 0 resources; phone rows gone |
| Ubuntu → WLB | Evolution event `hello` 12/13 | line imported with `[日程]` and UID |
| `[重点]` → calendar | 12/26 marked plan mirrored | all-day event with two alarms; phone reminders `minutes=240` (T-1 20:00) and `minutes=-540` (T-0 09:00) |

Test items were removed afterwards; `linked: 0` and the WLB tree is clean.
The `hello` event came from Evolution, so the Ubuntu write path is real, not
only a read.

### 10.6 The calendar alarm fired at the wrong hour

**Symptom.** The mirrored 12/26 plan had alarms at 20:00 the day before and
09:00 on the day in the ICS, but the phone stored `minutes=720` (12:00) and
`minutes=-60` (01:00).

**Cause.** The bridge wrote absolute UTC triggers
(`TRIGGER;VALUE=DATE-TIME:20261225T120000Z`). DAVx⁵ reduces an alarm to
minutes from the event start and read that UTC clock as a local wall-clock
time, so 12:00Z became 12:00 local and 01:00Z became 01:00 local.

**Fix.** Emit durations instead: `TRIGGER:-PT4H` and `TRIGGER:PT9H` for an
all-day item, computed from its `DTSTART`. The phone now stores `minutes=240`
and `minutes=-540`, which the calendar app shows as 20:00 and 09:00. The
existing resource had to be deleted and recreated (the canonical fields did
not change, so no normal push would have rebuilt it).

### 10.7 Historical `![重点]` lines gained UID comments

**Symptom.** After the priority mirror landed, 2025 week files and a 12/13
work line were modified with `<!-- winnie:uid=... -->`; those items are done
and years outside the sync window.

**Cause.** The local scan selected by tag or badge over the whole tree, while
the window check only existed for remote imports. The `![重点]` badge appears
on old lines that were never calendar items.

**Fix.** A priority-only item is now considered only inside the sync window,
and a ticked priority item without a UID is skipped entirely. The unintended
UID comments were reverted. `[日程]` items keep their previous whole-tree
behaviour.

### 10.5 Phone setup details that mattered

- The DAVx⁵ package on this phone is `com.cozyla.davx` (account type still
  `bitfire.at.davdroid`), not `at.bitfire.davdroid`; look for the account type,
  not the package name.
- Grant `READ_CALENDAR`/`WRITE_CALENDAR` and `READ_CONTACTS`/`WRITE_CONTACTS`
  **before** adding the account. A missing write permission is invisible in
  the DAVx⁵ collection list and only surfaces as a missing CalendarContract
  row. `POST_NOTIFICATIONS` can stay off if its own error notices are not
  wanted.
- The account URL used the legacy alias
  `https://www.markjour.com/winnie-cal/`; it works, but the neutral
  `/winnie-dav/` is the one to use on a reinstall.
- A phone-created event carries a `Come From :com.android.shell` category when
  inserted over adb; it is test noise and was removed with the test line.
- The system calendar can hide an empty calendar. A missing calendar in the
  app is not proof the account failed; check `CalendarContract` first.

### 10.8 DAVx⁵ loops on the spare handset (TAS-AL00, 2026-12-15)

**Symptom.** On the second handset the account is created, both collections are
discovered and listed, and not one event ever syncs. Instead every collection
refresh inserts **another** `WLB 计划` row into
`CalendarContract.Calendars`; the count grew to 8 across a reboot, and
`/winnie/wlb/` never saw a calendar-query — Radicale only logged repeated
`PROPFIND /` and `PROPFIND /winnie/` discovery. Both builds do this:

| Build | Package | Rows created per pass | `_sync_id` on the rows |
|---|---|---|---|
| F-Droid 4.5.22-ose | `at.bitfire.davdroid` | 2, then one per sync | `3` |
| AppGallery 1.0.0.2025070219 | `com.cozyla.davx` | 2, then one per sync | `NULL` |

The AppGallery build is the one that **works** on NAM-AL00 against the same
server and account, so the constraint is this handset, not the build.

**What was ruled out, in order.** `READ/WRITE_CALENDAR` and
`READ/WRITE_CONTACTS` were granted before the account was added; the base URL and
password were verified against `/winnie/` with a `PROPFIND` (207, both
collections listed); data saver was disabled for the app's uid
(`cmd netpolicy add restrict-background-whitelist <uid>`) and the package was
Doze-whitelisted (`cmd deviceidle whitelist +<package>`); a clean `pm clear` +
fresh account creation behaved the same; deleting the duplicate rows and
syncing again re-created them; a reboot did not stop it. The AppGallery build
was the second attempt, with the same outcome.

**Reading.** The duplicate rows are created during collection refresh and the
calendar sync itself never starts, so DAVx⁵'s collection↔local-calendar mapping
does not hold on this ROM — not credentials, permissions, network or Radicale.
A handset-level provider difference is the remaining explanation; there is no
known client-side fix.

**State left behind.** Everything DAVx⁵ created was removed: the account, the
local calendars and every `WLB 计划` row, with both collection toggles left off
first so the loop stopped. The phone is back to its four original calendars
(Phone, Birthday, QQ, WeCom); the AppGallery app stays installed but has no
account. The F-Droid APK is cached at
`.tmp/apk/at.bitfire.davdroid_405220004.apk` (sha256 verified against the
F-Droid index).

**Remaining options.** Another client that does not use the sync-adapter
calendar rows (ICSx⁵ against the read-only collection export — `GET
/winnie/wlb/` returns the whole collection as `text/calendar` with Basic auth),
or accepting that this handset shows no work schedule.

## 11. Editing rules across the five stores

A change is propagated only when the item looks like a calendar entry to the
bridge; everything else is ignored by design.

### What has to be true

| Condition | Detail |
|---|---|
| Day item | A line under `### MM/DD`; `## 工作事项` never syncs |
| Active item | Not the `xxx` template placeholder; not done unless it already has a UID (a completed one-off is history) |
| Routine | `[每天]`/`[周X]` without `[日程]` or `![重点]` stays a routine and does not become a calendar event |
| Week file | Created as a minimal skeleton when an imported event has no week file |
| UID | The invisible `<!-- winnie:uid=... -->` comment is assigned on the first pass. Do not edit, copy or delete it |
| Window | Both bridges: 8 weeks back to 52 weeks forward |
| GitPIM calendar | Only `work`; events in `personal`/`family` are ignored, and an untagged `work` event is adopted as a new line |

### Who owns which field

| Field | Winner |
|---|---|
| title, note, tags, `[x]`, `![重点]` | Markdown |
| date, start, end, all-day flag | the calendar (CalDAV) or GitPIM |

A same-field conflict is logged under `data/schedule-sync/conflicts/`; the
Markdown value wins for text and the calendar value for time. A GitPIM edit is
applied only while the WLB line still equals the last agreed base; if both
changed, the local line wins and the next export pushes it.

### Latency

| Store | Path | Normal delay |
|---|---|---|
| Phone / Ubuntu | WLB → Radicale (60 s timer, main + mirror) → client sync | ≤ 1 min + the client interval (DAVx⁵ 15 min, Evolution 30 min by default) |
| GitPIM | WLB → `winnie-pim-sync.timer` (5 min) | ≤ 5 min |
| Winnie console | reads and writes the same Markdown | immediate |

### Deletions, and where they stop

- Deleting a **WLB line** deletes the CalDAV event and the GitPIM event after
  the guard.
- Deleting a **phone/Ubuntu event** removes the WLB line after copying it to
  `data/schedule-sync/trash/`.
- Phone-local timestamps are UTC in `phone_calendar_events`; `phone_sync`
  converts them to the row timezone. A time that is exactly 8 hours early means
  an importer from before 2026-12-14 is running.
- Editing a phone-local time replaces its line. If the old line survives, the
  phone deletion guard was inverted; it was fixed on 2026-12-14. A stale batch
  above the guard needs one `--approve-deletions` pass.
- Deleting in **GitPIM** is currently not imported: the WLB line stays and the
  export half deliberately does not recreate the event. This is the remaining
  gap, not a mode to rely on.
- The guard holds the whole batch when it would delete more than 3 events, more
  than 20% of ten or more paired items, or anything when the collection is
  empty. `--approve-deletions` is explicit.

### Phone-local calendar (the mirror)

The Huawei "我的日历" (`Phone` calendar) is not a CalDAV collection, so DAVx⁵
cannot publish it. The Winnie app already uploads it to
`phone_calendar_events`; the five-minute sync imports the window into WLB
lines tagged `[手机]`, and a second bridge cycle publishes those to
`/winnie/phone/` (`手机镜像`).

| Client | Collections | Result |
|---|---|---|
| Phone DAVx⁵ | `WLB 计划` only | the original local event; no second copy |
| Ubuntu | `WLB 计划` + `手机镜像` | both, one copy each |
| GitPIM | all active lines | one event |
| another phone | both collections | one copy (no local original) |

The import is one-way: the phone snapshot is the source, so editing a
`[手机]` line in WLB or the mirror is overwritten on the next snapshot. Do not
use the mirror as an editing surface. The collection is created by
`scripts/calendar-service.sh install`; Ubuntu/GOA usually discovers it with
the account, otherwise add the calendar explicitly.

### Practical rules

- Create phone/Ubuntu events in the `WLB 计划` collection only; `手机镜像` is
  a read-only projection of the phone-local calendar, not a place to edit.
- Do not copy a line that carries a UID comment: the duplicate is reported and
  skipped. Use `sc add` or the calendar again instead.
- A `[重点]` plan gets two OS alarms (T-1 20:00, T-0 09:00). Ticking it removes
  only those alarms; removing the badge removes the mirrored event.
- Changing a GitPIM event's **date** is held, not applied; change the date in
  WLB or on the phone instead.
- The timers run only while the owner has a login session (`Linger=no`), which
  is the accepted design on this host.
