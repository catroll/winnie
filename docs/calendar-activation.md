# Activating the calendar clients

Status: prepared 2026-12-13; the owner's device steps are pending. This is the
operational checklist that turns the running WLB-to-Radicale bridge into a
real three-way sync. The design, field ownership and guards are in
[schedule-calendar-sync.md](./schedule-calendar-sync.md); this file is only
what to do and what to observe.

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
(back 8 weeks, forward 16 weeks). Run:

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
