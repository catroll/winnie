# Replacing Vikunja with `winnie-projects`: compatibility checklist

Status: the checklist, not the code. Nothing here is implemented; the route is
"replace", and this document is the gate that has to be signed off before any
table is changed. The owner's instruction on 2026-12-07 was "按替换路线做，但要
先给兼容清单" — the replacement path, with the checklist first.

Two related decisions are already taken and are binding here:

- The task board stays the single cross-session task list. `~/.agents/AGENTS.md`
  and the `eqr-task` skill describe how every agent reads and writes it; that
  contract must survive the move unchanged, or the contract changes first.
- `project_groups` stays as the planning layer ("保留 winnie 的版本表，只存规
  划"): a version row holds a goal, a target date and a ship state. It is not a
  second copy of any task field.

## 1. What the board actually holds

Measured from `~/Projects/Mine/WLB/tools/vikunja/data/vikunja.db` on
2026-12-07, version v2.8.0. The point of the numbers is to separate the surface
that must be migrated from the surface Vikunja offers and nobody uses.

| Thing | Rows | Note |
|---|---|---|
| Projects | 19 | 18 with an identifier, plus `Inbox` (identifier `""`, 0 tasks) |
| Tasks | 283 | 63 open, 221 done |
| Labels | 56 | 313 task-label links; every label is used |
| Comments | 5 | the "evidence" trail written by `eqr-task done --note` |
| Task index counters | 20 | per-project `H-27`, `WN-9`, ... |
| Projects with a parent | 0 | no sub-projects in use |
| Archived projects | 0 | |
| Tasks with a due date | 2 | |
| Tasks with a start/end date | 0 | |
| Repeating tasks | 0 | |
| Reminders | 0 | |
| Attachments | 0 | |
| Assignees | 0 | |
| Task relations / subtasks | 0 | |
| Time entries | 0 | |
| Saved filters, webhooks, reactions, share links | 0 | |
| Kanban buckets / project views | 57 / 76 | auto-created, 3 buckets and 4 views per project |

So the used surface is narrow: title, description, done, done_at, priority,
due_date, index, labels and comments. Everything Vikunja is famous for beyond
that — Gantt, reminders, assignees, attachments, subtasks, teams, sharing — is
configured but empty. That is what makes replacement arguable at all.

Two consequences of the numbers:

- **101 done tasks have no `done_at`.** 221 are done, 120 carry a timestamp.
  The rest came from the `todo/` import without a recorded completion date.
  Migration cannot invent one; those rows land with a null completion time.
- **280 of 283 titles carry the old id as a prefix** (`H-038 · ...`). The prefix
  is how `eqr-task show H-038` still works. It is redundant with a generated
  key and it must not be discarded without an alias table.

## 2. The contract that must survive

`eqr-task` (723 lines, `~/Projects/Mine/WLB/tools/eqr-task/`) and the
`eqr-task` agent skill are the real interface. Today they speak Vikunja's
`/api/v2`; after the move they must speak the same commands against winnie.

| Command | Behaviour that must be preserved |
|---|---|
| `projects` | Project title, identifier, open and total counts |
| `list` | `--project` (title/identifier/substring), `--open`, `--done`, `--label` (repeatable, AND), `--priority`, `--due-before`, `--search`, `--limit`, `--json` |
| `show` | Resolve `#id`, `PROJECT-index`, and the old id `H-038` |
| `add` | Title, description from `--desc`/`--desc-file`, `--priority`, `--label`, `--due`, `--note` |
| `update` | Title, description, `--due`/`--due none`, `--priority`, `--done`/`--reopen`, `--label-add`/`--label-remove`, `--note` |
| `done` | Set done, optionally attach the evidence comment |
| `note` | Append a comment |
| `search` | Substring over title and description |
| `raw` | Escape hatch: arbitrary method/path — may be dropped, it is not used in normal work |

Priority is `PRIORITY_NAMES = {5: "P0", 4: "P1", 3: "P2", 2: "P3", 1: "low", 0:
"-"}`, and the board's own convention is P0→5 … P3→2. A three-level
`low/normal/high` cannot express that, so **the winnie priority enum has to
change**, not just be mapped.

## 3. Field mapping

Only fields with a value are listed. "New" means winnie has no equivalent and
it has to be built.

| Vikunja | winnie today | Action |
|---|---|---|
| `projects.title` | `projects.name` (120) | Direct. Longest today is 18 chars. |
| `projects.description` (HTML) | `projects.summary` (2000, plain) | Convert HTML→Markdown on import. Longest is 236 chars. |
| `projects.identifier` | — | **New column**, unique per owner, uppercase, ≤8. |
| `projects.is_archived` | `projects.status` | `archived` when set; none today. |
| `projects.hex_color`, `background_*`, `position` | — | Dropped. |
| `projects.parent_project_id` | — | Dropped; no sub-projects in use. |
| `tasks.title` | `project_tasks.title` (200) | Direct. Longest is 117 chars. |
| `tasks.description` (HTML) | `project_tasks.notes` (8000) | Convert HTML→Markdown. Longest is 2385 chars. |
| `tasks.done` | `status` | `done` → `done`, else `todo`. `doing` is unused (0 tasks in the Doing bucket). |
| `tasks.done_at` | `completed_at` | Direct; null for the 101 rows that never had one. |
| `tasks.due_date` | `due_on` | Date only; Vikunja's zero time means empty. |
| `tasks.priority` 0–5 | `low\|normal\|high` | **Enum change** to `P0\|P1\|P2\|P3\|none`; 5→P0 … 2→P3. |
| `tasks.index` | — | **New column**, monotonic per project; source of the key. |
| `tasks.uid` | — | Keep on the import ledger only, for idempotent re-runs. |
| `labels` + `label_tasks` | — | **New tables** `labels`, `task_labels`. |
| `task_comments` | — | **New table** `task_comments` (author, body, created). |
| `buckets` / `project_views` | — | Not migrated. A view is a UI concern; see §4. |
| `subscriptions` (568) | — | Derived from ownership; dropped. |
| `percent_done`, `hex_color`, `cover_image_attachment_id` | — | Dropped. |

`blocked` (1) and `dropped` (4) are labels today, and the board's convention
treats them as states. They migrate as labels first; folding `dropped` into
`status = dropped` is a separate, explicit step because it changes what
`eqr-task list --open` returns.

## 4. Gaps to close, each with its acceptance test

| # | Gap | Why it blocks | Acceptance test |
|---|---|---|---|
| G1 | Priority enum `P0..P3\|none` | Three levels lose P0–P3 | The histogram of migrated priorities equals `{5:10, 4:150, 3:84, 2:39, 0:1}` |
| G2 | Labels and `--label` filter | 313 links; batch/`user`/`blocked`/`dropped` are the workflow | Every label and every link count round-trips; `--label B-backlog` returns 45 |
| G3 | Comments | `done --note` is the evidence rule | 5 comments migrate with author and timestamp; `note` appends and `show` prints |
| G4 | Task key and aliases | `eqr-task show H-038` is used daily | New key `WN-9` resolves; old `WN-004` resolves through the alias table; no two tasks share a key |
| G5 | Search over title+description | `eqr-task search` | A term that exists only in a description is found |
| G6 | Soft delete + restore | Vikunja keeps 30 days; winnie hard-deletes | Delete, then restore within the window; a restore after it is refused |
| G7 | Long-lived machine token | Owner sessions are bearer sessions that expire (30 days) and there is no API-token concept; gateway keys only authenticate `/v1` | `eqr-task` runs non-interactively from cron with a scoped token, and a revoked token gets 401 |
| G8 | Markdown rendering in the console | Notes are edited in a bare textarea today; descriptions are HTML in Vikunja | A migrated description renders as markdown via `Markdown.tsx`; `<script>alert(1)</script>` renders as text |
| G9 | Board view in the console | Vikunja's Kanban is what the owner opens in a browser | List and Board (by status) render the same tasks; task count matches the API |
| G10 | `eqr-task` re-pointed | The CLI is the agent interface | The CLI's own test suite passes against the new backend unchanged |
| G11 | Scheduled backup + restore rehearsal | After the cutover winnie is the only copy | `restore` from a real snapshot in a scratch directory reproduces the counts |

Not gaps, deliberately: Gantt, Table view, reminders, attachments, assignees,
subtasks, teams, sharing, CalDAV. All are empty today; each is a separate
request.

## 5. Data that cannot be preserved

| Item | Consequence |
|---|---|
| 101 done tasks without `done_at` | `completed_at` is null; "what did I finish that week" is answerable only for 120 of 221 |
| Bucket membership (289 rows) | `Doing` is empty for every task, so nothing is lost beyond the To-Do/Done split already implied by `done` |
| 568 subscriptions | Recreated implicitly by ownership |
| `Inbox` project | Migrates as a project with no identifier, or is skipped; decide explicitly, do not let it become a rename of identifier `""` |

## 6. Cutover procedure

1. **Freeze writes.** Stop the agents' task writes; say so in the reply and on
   the board. Nothing writes to two stores at any point — there is no sync.
2. **Snapshot.** `make backup` in `tools/vikunja` (SQLite `.backup`), plus a copy
   of `data/winnie.db`, both with a timestamped directory under `~/.cache/`.
3. **Export** to JSON read-only from a copy of the Vikunja database.
4. **Import with `--dry-run`.** Print the projected row counts and a per-project
   diff; a mismatch aborts before any write.
5. **Import and verify** against G1–G5 and the count table in §7.
6. **Re-point `eqr-task`** at the winnie API and run its test suite (G10).
7. **Keep Vikunja stopped but intact for 30 days** as the rollback. Its data
   directory is not deleted during that window.
8. **Update the contract**: `~/.agents/AGENTS.md`, the `eqr-task` skill and this
   repository's notes, on the day the CLI moves — not later.
9. **Retire** the unit and the tinyauth client only after the 30-day window.

Rollback is: restart `vikunja.service`, restore the previous `eqr-task` base
URL. Because step 1 forbids dual writes, no reconciliation is ever needed.

## 7. Acceptance gates

The replacement is done when all of these are true, checked against real
responses and recorded on the board:

| Gate | Check |
|---|---|
| Counts | 19 projects, 283 tasks, 56 labels, 313 links, 5 comments |
| Priorities | `{P0:10, P1:150, P2:84, P3:39, none:1}` |
| Open work | Per-project open counts equal the Vikunja listing (63 in total) |
| Keys | `eqr-task show H-038` and `eqr-task show WN-9` both resolve |
| CLI | The unchanged `eqr-task` test suite passes (16 cases today) |
| Rendering | Three sample descriptions byte-compare after HTML→Markdown→render |
| Injection | A stored `<script>` and a bare `<dataDir>` both render as text |
| Delete | Soft delete, restore, and refusal after the window |
| Backup | Restore rehearsal reproduces the counts in a scratch directory |

## 8. Security and cost review

**Security.**

- *Trust boundary.* The console reaches the API behind Caddy and tinyauth edge
  identity; the CLI reaches it over loopback with a bearer token. G7 must not
  invent a bypass: a token is a hashed row, revocable, with a recorded last use.
- *Stored XSS is the new risk.* Today's notes are plain text. After migration
  they are HTML converted to Markdown, and `Markdown.tsx` deliberately renders
  without `dangerouslySetInnerHTML`, drops images and restricts link schemes —
  so the renderer is safe, but the **importer must not write raw HTML into a
  field the API returns as trusted**. G8 is the test.
- *Authorization.* Every row already carries `user_id` and another owner's row is
  a 404. A token must be bound to one user; no token may read another account.
- *Input validation* stays with pydantic (`title` 200, `notes` 8000, `summary`
  2000); measured maxima are 117 and 2385, so nothing truncates.
- *Deletion* becomes soft (G6) — this closes an existing gap where the API
  destroys a task permanently.
- *Auditability* is the comment trail; it must keep author and timestamp, which
  is what `done --note` relies on.

**Cost.** No paid dependency is added; this removes one 88 MB process and
5.4 MB of separate storage. The new rows are ~1 MB in `winnie.db`. Backup adds
one small snapshot per day — a finite, bounded cost, with retention to be
capped at 30 days so it cannot grow without limit. The assistant's task skill
spends LLM tokens only when asked, under the existing usage ledger.

**Residual risk.** A cutover while agents are mid-task can lose a write unless
step 1 is enforced; the 101 missing completion timestamps are unrecoverable;
and the replacement moves the board from a project with its own release cadence
onto code this repository owns.

## 9. Effort

| Area | Estimate |
|---|---|
| Schema + Alembic migration (identifier, index, priority enum, labels, comments, aliases, soft delete, tokens) | 3–4 d |
| Service and router (labels, comments, search, keys, restore) | 5–6 d |
| Console (Tasks page with List and Board, markdown rendering) | 4–5 d |
| `eqr-task` re-pointed + tests | 3–4 d |
| Export/import script with dry run | 2–3 d |
| Rehearsal, verification, cutover, docs | 2–3 d |
| **Total** | **19–25 working days** |

That is the honest number for parity with what the owner actually uses. It is
not parity with Vikunja; it is parity with this board's contract.

## 10. What this document does not decide

- Whether `dropped` becomes a status or stays a label (§3).
- Whether `Inbox` is migrated or skipped (§5).
- Whether the console needs a Gantt or Table view.
- The date of the cutover.

Each is a one-line decision that can be recorded when it is made.
