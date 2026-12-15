# Five-way calendar sync: deployment runbook

Status: current as of 2026-12-15. Use this to rebuild the calendar sync on a
new host, add a phone, add a computer, or rotate a credential. The design is in
[schedule-calendar-sync.md](./schedule-calendar-sync.md); GitPIM-specific
merging is in [gitpim-sync.md](./gitpim-sync.md); incident notes and the
client acceptance table are in [calendar-activation.md](./calendar-activation.md).

## 1. What is deployed

```text
WLB Markdown (source of truth)
  │  schedule-sync (every 60 s, main + mirror)
  ├── Radicale /winnie/wlb/   "WLB 计划"  ── Winnie app, on demand (phone)
  │                                      └─ GOA/Evolution Ubuntu (both)
  ├── Radicale /winnie/phone/ "手机镜像 · NAM-AL00"  ── Ubuntu / other computers (read-only)
  │        ▲ phone-local snapshot (phone_calendar_events, [手机] lines)
  └── GitPIM personal/work/family (every 5 min, two-way via HTTP API)

phone local "我的日历" ── Winnie app snapshot ──► WLB [手机] lines ──► mirror
```

| Endpoint | Sees | Does not see |
|---|---|---|
| WLB / Winnie console | the Markdown tree | — |
| Phone (Winnie app) | `WLB 计划`, synced when the owner presses the button | the mirror; DAVx⁵ is not installed |
| Ubuntu GOA | `WLB 计划` + `手机镜像` | — |
| Another computer | both collections (recommended) | — |
| GitPIM | all active day items, all three calendars | `手机镜像` as a separate thing; the same lines are exported to `work`/tagged calendar |

The phone keeps exactly one copy of each event: events created on the phone stay
in its `Phone` calendar (and reach the host as `[手机]` lines through the
snapshot), everything else arrives in `WLB 计划` on the next manual sync. The
app never reads the mirror, so the source phone cannot show a second copy of its
own local events.

The mirror is a projection of **one** phone, fixed by `WINNIE_PHONE_DEVICE`, so
its display name carries that phone's model: `手机镜像 · NAM-AL00` (the path
stays `/winnie/phone/`). Never leave it as the bare `手机镜像` once more than
one handset exists — a reader cannot tell whose events it holds. Giving each
phone its own collection is WN-26; until then a second handset's local calendar
must not be imported.

## 2. Component inventory

| Component | Artifact / command | State |
|---|---|---|
| Radicale 3.9.2 | `winnie-radicale.service`, loopback `127.0.0.1:5232` | `~/.local/state/winnie/radicale` |
| Public relay | `winnie-cal-tunnel.service` to `woodyhosted01`, nginx `/winnie-dav/` | remote account `winnie-cal` |
| Relay watch | `winnie-cal-relay-watch.timer` (5 min) | `~/.local/state/winnie/calendar-relay-watch.state` |
| Main bridge | `winnie-schedule-sync.timer` (60 s), `scripts/schedule-sync.py` | `data/schedule-sync/state.sqlite3` |
| Mirror bridge | same timer/process, collection `/winnie/phone/` | `data/phone-calendar-sync/state.sqlite3` |
| Phone import | part of `winnie-pim-sync.timer`, `scripts/pim-sync.py` | `data/phone-sync/state.sqlite3` |
| Phone calendar/contacts sync | `POST /api/v1/phone/devices/{id}/calendar-sync` and `contacts-sync`, on demand | `data/phone-device-sync`, `data/phone-contacts-sync` |
| GitPIM bridge | `winnie-pim-sync.timer` (5 min), same script | `data/pim-sync/state.sqlite3` |
| GitPIM server | `gitpim.service`, loopback `127.0.0.1:8795` | `~/.local/share/gitpim` |
| Phone app | Winnie Android app, `phone_calendar_events` upload | `data/winnie.db` |
| Vault | KeePassXC entries `主机/eqr/winnie-caldav`, `主机/eqr/gitpim-api` | vault is authoritative |

Host paths: repository `~/Projects/Mine/winnie`, schedule tree
`~/Projects/Mine/WLB`, user units `~/.config/systemd/user`.

## 3. Prerequisites

- A Linux host with a systemd **user** session; the units intentionally run only
  while the owner has a login session (`Linger=no` is the accepted decision on
  this host; do not enable linger for this).
- Python 3.11+ and the API venv at `apps/api/.venv`; `make api`/`make start`
  documents the API setup.
- The WLB checkout at `~/Projects/Mine/WLB` with week files.
- Radicale, `htpasswd`, `curl`, `ssh`, `git`, `sqlite3`.
- The remote relay host (`woodyhosted01`) with nginx and an SSH account that can
  bind `127.0.0.1:15232`; see `scripts/calendar-relay.sh`.
- A GitPIM server (same host by default) and an API key.
- The Winnie Android app for the phone snapshot (optional if no phone-local
  import is wanted).
- KeePassXC vault access through `~/.agents/skills/keepass/scripts/kp`.

## 4. Fresh deployment

### 4.1 Checkout and API

```bash
cd ~/Projects/Mine/winnie
make api            # or: cd apps/api && uv sync --all-extras
make calendar-test  # 142 schedule + sync tests must pass before wiring
```

### 4.2 Secrets (vault first)

The CalDAV password and the GitPIM key live in KeePassXC. Runtime copies are
caches only:

| Secret | Vault entry | Runtime copy |
|---|---|---|
| Radicale `winnie` password | `主机/eqr/winnie-caldav` | `apps/api/.env` `WINNIE_CALDAV_PASSWORD` |
| GitPIM API key | `主机/eqr/gitpim-api` | `~/.config/winnie/pim-sync.env` |

Create/replace the runtime caches from the vault (never paste a value into a
tracked file):

```bash
umask 077; mkdir -p ~/.config/winnie
printf 'GITPIM_URL=http://127.0.0.1:8795\nGITPIM_API_KEY=%s\n' \
  "$(kp get '主机/eqr/gitpim-api')" > ~/.config/winnie/pim-sync.env
chmod 600 ~/.config/winnie/pim-sync.env
```

`apps/api/.env` is created by the host setup; `calendar-service.sh install`
writes/repairs `WINNIE_CALDAV_PASSWORD` there when it generates a new password.

### 4.3 Radicale, collections, tunnel

```bash
make calendar-install     # Radicale, user units, timer, collections
make calendar-relay ARGS=provision   # only on a new relay host
make calendar-status
make calendar-check
```

`calendar-service.sh install` now creates, in this order:

- `/winnie/` (principal home)
- `/winnie/wlb/` → display name `WLB 计划`
- `/winnie/contacts/` → `个人通讯录` (CardDAV)
- `/winnie/phone/` → `手机镜像 · NAM-AL00`

If the remote relay already exists, `provision` is optional; `ARGS=check` is the
safe command. The tunnel unit is `winnie-cal-tunnel.service`; the public path is
`https://www.markjour.com/winnie-dav/` (the old `/winnie-cal/` remains an
alias).

### 4.4 Bridge settings

`apps/api/config.yaml`:

```yaml
schedule:
  enabled: true
  root: ~/Projects/Mine/WLB
schedule_sync:
  enabled: true
  url: http://127.0.0.1:5232
  collection: /winnie/wlb/
  mirror_enabled: true
  mirror_collection: /winnie/phone/
  mirror_scope_tag: 手机
  mirror_state_dir: ../../data/phone-calendar-sync
  scope_tag: 日程
  window_back_weeks: 8
  window_forward_weeks: 52
  state_dir: ../../data/schedule-sync
```

The password is read from `WINNIE_CALDAV_PASSWORD`; the API and the bridge
script both load `apps/api/.env`.

Selection rules (both bridges):

- only day items under `### MM/DD`;
- only **active** items: the `xxx` template placeholder, a routine without
  `[日程]`/`![重点]`, and a completed one-off without a UID are skipped;
- window 8 weeks back, 52 forward;
- `[手机]` is excluded from `WLB 计划` and included only in the mirror;
- a missing week file is created by `ensure_week`.

### 4.5 GitPIM and the five-minute timer

```bash
# GitPIM server (one host)
cd ~/Projects/Mine/GitPIM
make service-install   # user unit on 127.0.0.1:8795
make caddy-install     # public entry, if wanted

# API key: the CLI prints the prefix on the label line and the full key on
# the next line; take the LAST line.
bin/gitpim --system-dir ~/.local/share/gitpim apikey create \
  --user catroll --name winnie-pim-sync
# store it in KeePass: 主机/eqr/gitpim-api, then rebuild pim-sync.env (4.2)

cd ~/Projects/Mine/winnie
scripts/pim-sync-service.sh install
scripts/pim-sync-service.sh check
```

The timer runs `scripts/pim-sync.py --apply --import` every five minutes. It
imports the phone snapshot first, then exports WLB to GitPIM, then applies
GitPIM edits. Without `--apply` the script is read-only.

Manual verification:

```bash
apps/api/.venv/bin/python scripts/pim-sync.py            # window/local/remote + in sync
apps/api/.venv/bin/python scripts/pim-sync.py --apply --dry-run
apps/api/.venv/bin/python scripts/schedule-sync.py --status
```

### 4.6 Phone snapshot (only for the local calendar)

- Install the Winnie Android app, grant Calendar/Contacts read permissions,
  and let it sync once. The snapshot lands in `data/winnie.db`
  (`phone_calendar_events`).
- The importer reads the `Phone` calendar by default; `--phone-calendar`
  changes the name. `WLB 计划` is never imported (it is the bridge's own
  output).
- Pin the source phone explicitly: `WINNIE_PHONE_DEVICE=<device id>` in
  `~/.config/winnie/pim-sync.env` (or `--phone-device`). With two active
  phones, "most recently seen" flips as either one syncs and the importer
  alternates between their calendars; that is exactly how a duplicate
  `带图图去上课`/`带图图去知了上课` pair appeared. The value is not a secret;
  find it in `phone_devices` (`select id, name, last_seen_at`).
- A recurring phone event is expanded into the **next two weeks** as one
  `[手机] [系列实例]` line per occurrence. Those lines are WLB-only: the
  mirror excludes `系列实例` and GitPIM skips it. The series itself is written
  **once** as an RRULE event to `手机镜像` and GitPIM, so Ubuntu/GitPIM show
  one recurring entry, not two weeks of instances.
- The mirror is **one-way**. Editing or creating an event in `手机镜像` on
  Ubuntu does not create a WLB line; the edit is overwritten and a remote-only
  event is ignored. This is what prevents the duplicate `给妈妈打电话` line:
  Evolution wrote one into the mirror, and the old bridge imported it.
- The display name names the source phone (`手机镜像 · NAM-AL00`, set with a
  `PROPPATCH` on the collection; the bridge never renames an existing
  collection). A second handset's local calendar is **not** imported until
  WN-26 gives it a collection of its own.
- The import is one-way: the phone snapshot wins. The resulting WLB lines are
  tagged `[手机]` and only go to `手机镜像`.

### 4.7 Start and verify

```bash
systemctl --user enable --now winnie-radicale.service winnie-cal-tunnel.service
systemctl --user enable --now winnie-schedule-sync.timer winnie-cal-relay-watch.timer
systemctl --user enable --now winnie-pim-sync.timer
systemctl --user list-timers --no-pager | grep winnie
```

Expected first run (empty WLB): `main linked 0`, `mirror linked 0`, GitPIM
`in sync`. With active items, the main collection grows first, the mirror only
after the first `[手机]` import.

## 5. Add a phone

The phone no longer runs a CalDAV client. The Winnie app syncs on demand as
described in [phone-calendar-sync.md](./phone-calendar-sync.md): the button
posts the local `WLB 计划` rows, the host diffs them against Radicale, writes
the phone's edits back and returns the operations the app applies. DAVx⁵ is not
installed; the CalDAV password never reaches the phone.

1. Install the Winnie app and grant the Calendar and Contacts scopes. The app
   needs `READ_CALENDAR`/`WRITE_CALENDAR` for its own calendar rows; contacts
   stay read-only.
2. Open Account → *Calendar & contacts sync* → *Sync now*. The first sync
   creates the local `WLB 计划` calendar (`ACCOUNT_TYPE_LOCAL`). If the provider
   refuses, create a local calendar named `WLB 计划` in the system calendar app
   and sync again — the app reports which of the two happened.
3. Press sync twice: the first pass records the phone state and returns
   `create` ops; the second should return `ops: 0` with `linked: N`.
4. Verify the row:
   `adb shell content query --uri content://com.android.calendar/calendars`
   shows `calendar_displayName=WLB 计划` under a local account type.
5. Create an event in `WLB 计划` on the phone and press sync; within ≤2 min it
   is a week-file line and in GitPIM. Edit it in WLB and press sync; the phone
   shows the new title. Delete it and press sync; it disappears from both.
6. Contacts: the same button uploads the contact snapshot, then posts
   `contacts-sync`, which writes vCards into `个人通讯录`. Check Evolution on
   Ubuntu.

Remove the DAVx⁵ account (and uninstall the app) **before** the first app sync:
removing the account also removes its calendar rows, while the app's own rows
are independent.

## 6. Add a computer

Any CalDAV client works. Ubuntu/GNOME:

1. Settings → Online Accounts → *Calendar, Contacts and Files*; URL
   `https://www.markjour.com/winnie-dav/`, user `winnie`, vault password.
2. Turn **Files** off; leave Calendar and Contacts on.
3. GOA/Evolution enumerates the calendar home and normally adds **both**
   `WLB 计划` and `手机镜像` automatically. If not, add a CalDAV calendar with
   `https://www.markjour.com/winnie-dav/winnie/phone/` for the mirror.
4. Check that editing happens in `WLB 计划`; `手机镜像` is a projection of the
   phone snapshot and will be overwritten.

On another Linux/desktop CalDAV client, add the account URL and select both
collections; no server change is needed.

## 7. Daily operation

| Check | Command |
|---|---|
| Units and relay | `make calendar-status` |
| Unit drift | `make calendar-check`, `scripts/pim-sync-service.sh check` |
| Bridge counts | `apps/api/.venv/bin/python scripts/schedule-sync.py --status` (main + mirror) |
| GitPIM | `apps/api/.venv/bin/python scripts/pim-sync.py` |
| Logs | `journalctl --user -u winnie-schedule-sync -n 20`, `-u winnie-pim-sync`, `-u winnie-radicale` |
| Phone rows | `adb shell content query ... calendars/events` (see §10) |
| Phone sync | Account → *Calendar & contacts sync* in the app; the report shows linked/ops/conflicts |

Latency: WLB → CalDAV ≤ 1 min + the client interval (Evolution 30 min);
phone ↔ Radicale only when the button is pressed (seconds); WLB → GitPIM
≤ 5 min; phone snapshot → WLB ≤ 5 min.

## 8. Backup and restore

```bash
make calendar-backup         # Radicale + all four state dirs
make calendar-backup-check   # scratch restore and event round trip
```

The archive now includes `schedule-sync`, `phone-calendar-sync`, `pim-sync`
and `phone-sync`. Losing a state dir is recoverable: the bridge re-pairs, the
mirror republishes, and GitPIM rebases on the remote event; a lost Radicale
store needs the archive, not the database snapshot.

## 9. Rotate the CalDAV password

One step at a time:

1. Update the KeePass entry `主机/eqr/winnie-caldav`.
2. Update `WINNIE_CALDAV_PASSWORD` in `apps/api/.env`.
3. Run `make calendar-install` (regenerates the htpasswd from `.env`).
4. No phone step: the app authenticates to the Winnie API, not to Radicale.
   Re-authenticate the GOA account on each computer.
5. Verify `make calendar-status` and a create/delete round trip.

GitPIM uses a separate `gpk_` key: update `主机/eqr/gitpim-api`, rebuild
`pim-sync.env`, then `systemctl --user restart winnie-pim-sync.timer`.

## 10. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Sync button says no local calendar | The provider refused a third-party calendar row; create a local calendar named `WLB 计划` in the system calendar app and sync again |
| Sync reports `ops` every time but nothing changes | The app is writing into another row with the same name; check the calendar id in `adb shell content query --uri content://com.android.calendar/calendars` |
| DAVx⁵ still installed | Two clients write the same collection; remove the DAVx⁵ account and uninstall it |
| Contacts missing after sync | The snapshot upload must run before `contacts-sync`; check `phone_contacts` rows and the address book `/winnie/contacts/` |
| Every update returns `412` | The ETag was quoted twice; fixed in `caldav.py` (2026-12-13). Update the checkout |
| Alarms fire at the wrong hour | Absolute UTC triggers were misread by the old client; the bridge writes relative `-PT4H`/`PT9H` triggers, and the sync never rewrites them |
| Same event twice on a phone | The DAVx⁵ account is still present; remove it and press sync |
| Two WLB lines for one event | One is the phone snapshot, the other came from a client writing into `手机镜像`; the mirror is one-way now, so delete the extra line and its mirror event |
| Phone-local time is 8 hours early | `phone_calendar_events` stores UTC; the importer converts to the row timezone. Update the checkout after 2026-12-14 |
| Editing a phone-local time left the old line | The phone deletion guard was inverted; fixed 2026-12-14. Re-run the importer; a stale batch above the guard needs one `--approve-deletions` |
| Ubuntu has no `手机镜像` | GOA refresh; otherwise add the CalDAV calendar URL from §6 |
| GitPIM `401` | The API key was taken from the "prefix" line; use the last line, rebuild the env |
| GitPIM duplicates | A date move is held on import; change the date in WLB/CalDAV. Check `data/pim-sync` state |
| Historical `[重点]` lines get UID comments | The window/UID guard is missing; update the checkout |
| Missing week file | `ensure_week` creates a minimal skeleton; the WLB weekly generator can fill the rest |
| Deletion held | Guard: >3 deletions, >20% of ≥10, or an empty collection. Inspect, then `--approve-deletions` |
| Timers stopped | No login session (`Linger=no` is intentional); log in and they resume |
| Public relay 502 | `make calendar-status`, `systemctl --user status winnie-cal-tunnel`; the relay watch alerts on an outage |

## 11. Acceptance checklist

- [ ] `make calendar-status` is healthy; units match git.
- [ ] `schedule-sync.py --status` shows main and mirror reachable.
- [ ] `pim-sync.py` says `in sync` for the window.
- [ ] Phone: the app's `WLB 计划` calendar exists, one copy of each event, and a
      manual sync reports `ops: 0` when nothing changed.
- [ ] Phone: an edit made on the phone reaches the week file after sync + the
      bridge cycle; an edit made in WLB reaches the phone after one sync.
- [ ] Contacts: `个人通讯录` holds the phone's contacts after one sync, and a
      second sync changes nothing.
- [ ] Ubuntu: both collections visible; `手机镜像` is not edited.
- [ ] Create/edit/delete one event in each direction; verify no duplicates
      (`title + dtstart`).
- [ ] Tick a `[重点]` plan: alarms disappear, event remains as a record.
- [ ] Backup and restore rehearsal pass.

## 12. Known limits

- `[手机]` is a one-way mirror; edits in WLB/Ubuntu are overwritten by the next
  phone snapshot.
- GitPIM deletions are not imported: the WLB line remains, and the export half
  does not resurrect the event. Date moves in GitPIM are held.
- Only active day items sync; `## 工作事项` has no date and is not a calendar
  event. Routines without `[日程]`/`![重点]` stay out; done one-off tasks are
  history.
- Window is 8 weeks back / 52 forward; older phone-local events remain
  phone-only.
- Untagged GitPIM events are adopted (max 10/cycle) and tagged
  `gitpim-<calendar>`; the default export calendar for an untagged line is
  `work`.
- The phone-local importer reads the snapshot the Winnie app uploads; if the
  app is not running, the snapshot is stale (the bridge says nothing new, not
  that the phone is empty).
- Recurring phone events are expanded for two weeks only; later occurrences
  appear as the window rolls forward. A series that ends produces no new
  lines, and its old lines are kept as history.
- The phone sync is manual: without pressing the button, phone and host diverge
  until the next press. There is no background sync and no push.
- Contacts are one way (phone wins). A contact created or edited on Ubuntu is
  not written back into the phone's system address book in v1.
- A wipe of the app's calendar or the host's memory state cannot delete the
  owner's events: the deletion guards hold the change and restore the phone.

## 13. Security and cost review

| Boundary | Risk | Mitigation |
|---|---|---|
| Internet → nginx → tunnel → Radicale | Unauthenticated calendar/contact access | TLS, Basic auth, 64-hex password, `owner_only`, loopback-only Radicale, restricted tunnel key |
| GitPIM API key | Full account scope | Vault entry, 0600 env, loopback calls, no public write endpoint |
| Phone snapshot | Personal calendar data in `data/winnie.db` | Local disk, 0600-ish host permissions, no third party |
| Backup | Calendar/contact data at rest | Archive under `~/.cache/winnie-backup`; vault password not inside |
| Availability | Timers require a login session | Accepted host decision; relay watch alerts on public outage |

Costs are local CPU/disk only: Radicale idle ~40 MB, bridge ~1 s per cycle,
GitPIM loopback; no paid API or metered service. The five-minute cycles are
bounded by the event count, not by a vendor quota.

## 14. File map

| Path | Purpose |
|---|---|
| `packages/winnie-calendar-sync/src/winnie_calendar_sync/caldav.py` | CalDAV client, ETag handling |
| `.../engine.py` | reconciliation, UID, selection, tag routing |
| `.../ics.py` | VEVENT/VALARM builder |
| `.../weeks.py` | minimal week skeleton |
| `.../gitpim.py` | GitPIM HTTP client and read-only comparison |
| `.../pim_sync.py` | GitPIM export/import and state |
| `.../phone_sync.py` | phone-local snapshot import |
| `.../phone_calendar.py` | on-demand phone calendar diff: ops, guards, state |
| `.../contacts.py` | phone contact snapshot to vCards |
| `apps/api/src/winnie_api/phone_calendar.py` | the two sync endpoints |
| `docs/phone-calendar-sync.md` | the phone sync contract |
| `scripts/schedule-sync.py` | main + mirror cycles |
| `scripts/pim-sync.py` | phone import + GitPIM cycles |
| `scripts/calendar-service.sh` | Radicale, collections, units, tunnel |
| `scripts/pim-sync-service.sh` | GitPIM/phone timer units |
| `deploy/systemd/winnie-*` | tracked unit templates |
| `apps/api/config.yaml` | schedule and sync settings |
