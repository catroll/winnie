# GitPIM two-way sync (design)

Status: **two-way, running every five minutes (2026-12-13).** The owner chose
two-way sync, not the read-only mirror. `scripts/pim-sync.py --apply --import`
exports WLB -> GitPIM and imports GitPIM -> WLB; without `--apply` it stays
read-only. `winnie-pim-sync.timer` runs the pair every 5 minutes. Deletion
import and the conflict log are still open. The client activation checklist is
[calendar-activation.md](./calendar-activation.md); the Radicale hub is
[schedule-calendar-sync.md](./schedule-calendar-sync.md); the redeploy runbook
is [calendar-deployment.md](./calendar-deployment.md).

## 1. Decision and shape

GitPIM is a second writable calendar store, not a viewer. A WLB item marked
`[日程]` must appear in GitPIM, and an event created in GitPIM must become a
WLB line. The WLB Markdown stays the canonical planning record; GitPIM is a
peer that can edit the same fields.

```text
WLB Markdown ([日程])
   ├── winnie-calendar-sync → Radicale → Winnie app (on demand) / Evolution
   └── winnie-pim-sync     → GitPIM HTTP API → web / CLI / TUI / MCP
```

Both sinks share the same WLB UID. Two independent reconcilers that can each
import a new event would create the line twice, so the rule is: **one owner
per import direction**. The Radicale bridge keeps owning the collection it
already owns; the GitPIM bridge imports only events it has never seen and
that are absent from the Radicale state, or the two are folded into one
reconciler with two sinks (preferred, larger refactor).

## 2. What the GitPIM API provides

Verified in the running instance (`127.0.0.1:8795`, public
`https://gitpim.eqr.hosts.d3v.cn/`):

| Need | Endpoint | Limit |
|---|---|---|
| List a window | `GET /api/v1/events?from&to` | no `updated_since`, no cursor |
| Create | `POST /api/v1/events` | `CreateEvent` accepts `tags`; **no `extra`** |
| Update | `PUT /api/v1/events/{id}` | full-resource update |
| Delete | `DELETE /api/v1/events/{id}` | no tombstone |
| Calendars | `personal` / `work` / `family` | fixed names |
| Identity | server ULID `evt_...` | not client-supplied |
| Auth | `Authorization: Bearer gpk_...` | key in KeePass, loopback only |

Consequences:

- **Priority is visible.** A `[重点]` line exports with a `【重点】` title prefix and a visible `重点` tag (plus the internal `winnie-priority`); import strips the prefix and restores the badge.
- **Series are one event.** A recurring phone event is written to GitPIM once
  with `rrule` and `winnie-series`/`手机系列` tags; the two-week `[系列实例]`
  WLB expansions are skipped, and the import ignores any event carrying
  `rrule` or `winnie-series`.
- **Phone-local lines are included.** `[手机]` items from the phone snapshot are exported like any other active day item; they are not in `WLB 计划` (the mirror collection owns them), but GitPIM sees one copy.
- **All three calendars are in scope.** `personal`, `work` and `family` are imported; each line gets a `gitpim-<calendar>` tag and export returns it to that calendar (default `work` for untagged lines).
- **Identity has to ride in `tags`.** The bridge writes
  `winnie-uid:<uid>` on create and re-sends the complete tag list on every
  update, because a `PUT` replaces the resource.
- **Change detection is polling plus hashing.** There is no modified time in
  the API; the bridge hashes the fields it cares about and compares with the
  last agreed payload.
- **Deletion is absence from a complete window listing.** A failed or partial
  listing must change nothing (fail-closed). An event moved outside the window
  looks deleted, so the window is part of the sync contract and stays fixed
  (back 8 weeks, forward 52, the same as the Radicale bridge).
- **No ICS/CalDAV.** The phone and Ubuntu keep using Radicale; GitPIM cannot
  serve them without a new Go feature, which is why the hub stays Radicale.

## 3. State

`data/pim-sync/state.sqlite3` (gitignored), one row per WLB UID:

| Field | Meaning |
|---|---|
| `uid` | the WLB UID, also the `winnie-uid:` tag |
| `event_id` | GitPIM ULID |
| `base` | last agreed canonical payload (hash plus fields) |
| `seen_at` | last time the event was present in a complete listing |

Recovery without state: query the tag `winnie-uid:<uid>`; if exactly one
event carries it, adopt it. Two matches is a reported conflict, not a guess.

### Credentials (2026-12-13)

| Item | Value |
|---|---|
| API key | KeePassXC entry `主机/eqr/gitpim-api` (the authoritative copy) |
| Runtime cache | `~/.config/winnie/pim-sync.env` (0600; a rotation updates the vault first) |
| Endpoint | `http://127.0.0.1:8795` (loopback; public URL is for the browser) |

Rebuild the cache from the vault after a rotation:

```bash
umask 077; mkdir -p ~/.config/winnie
printf 'GITPIM_URL=http://127.0.0.1:8795\nGITPIM_API_KEY=%s\n' \
  "$(~/.agents/skills/keepass/scripts/kp get '主机/eqr/gitpim-api')" \
  > ~/.config/winnie/pim-sync.env
```

Creating a key with `gitpim apikey create` prints two lines: the label with a
short `prefix gpk_...`, then the full key on the next line. Take the last line;
a regex over the whole output can capture the short prefix and every request
then returns `401` while looking correct.

## 3.1 Observation (implemented)

```bash
python scripts/pim-sync.py              # human summary
python scripts/pim-sync.py --json       # machine-readable
python scripts/pim-sync.py --days-back 14 --days-forward 30
```

It selects the `[日程]` and `![重点]` day items in the window, fetches the same
window from GitPIM, keys both sides by `winnie-uid:<uid>`, and prints
`create` / `import` / `update` / `untagged` / `unpaired`. A line without a UID
is reported, never given one; the week files stay untouched.

First run (2026-12-13, window 2026-10-18 .. 2027-04-04): 1 local, 0 remote,
`would_create` the 2026-12-26 plan. After `--apply` the same window reports
1 local, 1 remote, **in sync**; a second cycle is a no-op. The timer's first
run at 23:20 took 1.1 s and reported zero changes.

## 4. Reconciliation

Implemented in `pim_sync.py`:

| Direction | Rule |
|---|---|
| WLB -> GitPIM create | no remote event and no state row |
| WLB -> GitPIM update | local differs from the state base (local wins) |
| WLB -> GitPIM skip | only the remote changed; the import half owns it |
| WLB -> GitPIM skip | state has an id but the event is gone: **never resurrect a GitPIM deletion** |
| state loss | rebase on the remote event instead of overwriting it |
| GitPIM -> WLB adopt | an untagged event in the mapped calendar becomes a `[日程]` line, capped at 10/cycle |
| GitPIM -> WLB edit | applied only when the local line still equals the state base |
| GitPIM -> WLB date move | held; the bridge never splices a line into another week file |
| delete guard | >3 events, >20% of ten or more, or an empty selection: nothing is deleted |

The original sketch below is kept for the parts not yet built: conflict logging,
deletion import, and the automatic timer.

Every 5 minutes, inside the shared `work/` flock:

1. Scan WLB `[日程]` items in the window; assign a UID when missing.
2. `GET /api/v1/events?from=<back>&to=<forward>`; keep only the mapped
   calendar (default `work`) and, for deletion detection, the complete set.
3. Build both maps keyed by UID and compare each pair three ways:
   `base` (last agreed), Markdown, GitPIM.
4. Apply the field-ownership table; on a same-field conflict the owner is
   Markdown for text and GitPIM for time, matching the Radicale bridge.
   The losing value goes to `data/pim-sync/conflicts/<date>.jsonl`.
5. New Markdown item → `POST` with the `winnie-uid:` tag; new GitPIM event
   without a tag → adopt it (new UID, add the tag, append the WLB line).
6. Deletion: a previously seen event missing from a **complete** listing
   removes the WLB line after copying it to `trash/`; a removed WLB line
   deletes the GitPIM event. The same guard as Radicale: at most 3 per cycle,
   at most 20% when at least 10 paired items, and nothing when the other side
   is empty. `--approve-deletions` is explicit.
7. Write the new agreed payload to state in the same cycle, before the next
   poll, so the bridge's own write cannot be mistaken for an external edit.

The last rule is what prevents a write loop: a cycle whose two sides both
equal `base` is a no-op, whatever changed them.

### Operations

```bash
scripts/pim-sync-service.sh install   # units + enable the timer
scripts/pim-sync-service.sh check     # installed units vs deploy/systemd
scripts/pim-sync-service.sh status
systemctl --user list-timers winnie-pim-sync.timer
journalctl --user -u winnie-pim-sync -n 20
```

The timer runs every five minutes; one cycle is ~1 s. State is
`data/pim-sync/state.sqlite3` (gitignored). The key is read from
`~/.config/winnie/pim-sync.env`, which is the runtime cache of the vault entry.

## 5. Open questions

1. **Calendar mapping.** All WLB items go to GitPIM `work`, or a tag-based
   mapping (`[家庭]` → `family`)? Default `work`.
2. **Untagged GitPIM events.** Adopt them (they are the owner's own events)
   or ignore them until tagged? Recommend adopt, with a log line.
3. **One reconciler or two.** Two loops are cheaper to land; one loop with
   two sinks is safer against duplicate imports. The design recommends the
   one-loop refactor when the Radicale engine is next touched.

## 6. Phases

| Phase | Work | Estimate |
|---|---|---|
| 6.1 | Observation mode: poll, diff, print; no writes | **Done 2026-12-13** |
| 6.2 | Import GitPIM → WLB (create/update, tag identity) | **Done 2026-12-13** (date moves held) |
| 6.3 | Export WLB → GitPIM (create/update/delete) | **Done 2026-12-13** (delete guard, no resurrection) |
| 6.4 | Conflicts, guards, loop and failure tests | Partial: guard, local-wins, remote-only-skip, state-loss rebase, no-resurrection; conflict log and deletion import open |
| 6.5 | Real-event acceptance and evidence | Done 2026-12-13: timer installed, first run no-op; deletion import open |

## 7. Risks

- **Duplicate lines** if two reconcilers both import; the ownership rule in
  section 1 is a hard requirement, not a preference.
- **Lost tags** if an update omits the full list; the tag is the only identity
  GitPIM exposes.
- **False deletions** on a failed listing; every write path is skipped when
  the listing is not complete.
- **Two writers on one WLB line** (Radicale and GitPIM in the same cycle);
  the shared `tree_lock` and per-UID state are the mitigation.
- **Out-of-window moves** look like a delete plus a create; accepted, with the
  trash copy as recovery.
- **Security**: a `gpk_` key has account scope. Keep it in KeePass, wire it
  through a 0600 env file, call loopback only, and never expose GitPIM's write
  API beyond the existing public entry.

## 8. Acceptance

One WLB line and one GitPIM event must converge to the same title, time and
note in both directions; a delete on either side removes the other after one
cycle; a conflict produces a `conflicts/` line and no silent loss; deleting
the whole store is blocked by the guard.
