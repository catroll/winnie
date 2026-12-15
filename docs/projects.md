# Projects

Status: the host's task board since 2026-12-08. A project holds tasks, ordered
groups (a software project shows a group as a version), labels, comments and a
merged history; each project also carries three Markdown bodies — description,
requirements and roadmap — plus two document lists: project lessons (one file
per lesson, like `~/.agents/lessons`) and memos for context that cannot live in
the repository. One board response plus a chosen memo is enough for a new agent
to understand the effort and continue it. The console and `eqr-task` read and
write the same API. The Vikunja migration, its measured data and the cutover
gates are in
[projects-vikunja-migration.md](./projects-vikunja-migration.md); the old
instance stays read-only for 30 days as the rollback.

This is a capability of the assistant's owner, not a team tracker: one account's
data, no assignees, no second user inside a project.

## 1. What a project is

A project is one effort, one per repository or system. It has:

- an identity: name, optional key prefix (`H`, `WN`, `STD`), kind and status;
- three Markdown bodies: description, requirements, roadmap;
- project lessons as one file per lesson (`20261215-<slug>.md`);
- a list of memo documents (working memory outside the repository);
- ordered groups (versions or phases), tasks, labels, comments and history;
- a trash for deleted tasks.

The stored shape does not change with `kind`; the word "version" instead of
"group" is the only difference in the console.

```text
Project
  name                              # a label: two projects may share it
  identifier                        # H, WN, STD; unique per owner, optional
  kind: general | software          # a label, not a second schema
  status: active | paused | done | archived
  description                       # Markdown, rendered on the list card + page
  requirements                      # Markdown checklist: - [ ] / - [x]
  roadmap                           # Markdown plan and progress narrative
  content_updated_at                # when any of the three bodies changed
  ProjectLesson                     # one file per lesson, sorted by file name
    slug                            # file stem; displayed as <slug>.md
    title                           # the H1, or the first line
    body                            # full Markdown file
  ProjectMemo                       # many documents, newest update first
    title                           # what the memo is about
    body                            # Markdown working memory outside the repo
  TaskGroup                         # ordered; a version when kind is software
    status: open | shipped | dropped
    target_on                       # optional calendar date
    shipped_at                      # set when status becomes shipped
  Task
    group_id null                   # the backlog
    number                          # per project, never reused; forms the key
    key                             # H-27, or #7 without an identifier
    status: todo | doing | done | dropped
    priority: P0 | P1 | P2 | P3 | none
    due_on                          # optional calendar date
    labels[]                        # names, created on first use
    deleted_at null                 # non-null is the trash
    comments[]                      # append-only evidence
    events[]                        # recorded changes, shown beside comments
  TaskAlias                         # H-038 -> a task, for ids quoted earlier
```

Every row carries the owner's user id. A row that belongs to someone else is a
404, the same as a missing row.

`priority` has five values because the board's own convention is P0..P3. `none`
is a task nobody ranked; it is not the least urgent one, and a console must not
render it as P3.

`number` is allocated once and never reused, including after a delete, so a key
quoted in a commit or a comment keeps naming the same task. Without an identifier
the key is `#7` and only resolves inside its project.

`kind` only changes the words in the console: a software project says "Versions"
and "Released"; a general project says "Groups" and "Finished". Changing kind
does not move or rewrite tasks.

## 2. Project information (three bodies + lessons + memos)

`description` lives on the project row because the project list needs it for the
card. The other two travel with the board as `documents` and are edited through
`PATCH /projects/{id}/documents`.

| Body | Purpose | Convention |
|---|---|---|
| `description` | What the project is for and what it is not | Markdown; rendered whole on the project page, clamped on the list card |
| `requirements` | The requirement checklist | `- [ ] R1: …` open, `- [x] R1: …` met; keep the id stable so a task can quote it |
| `roadmap` | The plan, phases, versions and what has shipped | Narrative Markdown; task progress is computed from the board, never parsed from it |

`content_updated_at` moves only when one of the three bodies changes. `updated_at`
also moves on any task edit, so it cannot answer "is the plan current?".

Update semantics:

- A field present in the request replaces the whole body; it never appends.
- A missing field is left alone; an empty string clears it.
- An explicit `null` is treated as absent, not as a clear.
- Sending the body a document already has is a no-op, not an error.
- A request that names no document is a 400.
- Each body is capped at 50,000 characters; `description` at 20,000.

Lessons are files, not a body: one lesson per file, a stable file stem
(`YYYYMMDD-<slug>`), a title and the full Markdown text. The shape mirrors
`~/.agents/lessons`; the difference is scope, not format. `GET
/projects/{id}` returns the lesson summaries sorted by file name; the body is
read one at a time with `GET /projects/{id}/lessons/{lesson_id}`. A lesson
about one project lives here; a lesson any project would repeat stays in
`~/.agents/lessons/` with its `INDEX.md` line.

Memos are a document list, not a body: a project can hold several, each
with its own title, body and timestamps. `GET /projects/{id}` returns them as
summaries (`id`, `title`, `created_at`, `updated_at`) newest update first; the
body is read one at a time with `GET /projects/{id}/memos/{memo_id}`. They are
created, edited and deleted independently, so one long memo never bloats the
board response.

**A memo is the one document an agent may grow on its own.** It holds context
that does not belong in the project repository: machine-local paths, external
links, open questions, the shape of an investigation, what was tried. It is
memory, not a second requirements list: a requirement goes in `requirements`, a
plan in `roadmap`, a durable lesson in the lesson list. The global rule still
applies — no secrets, tokens, passwords or private keys in any memo, lesson or
body.

The console renders every body through `Markdown.tsx`, which never inserts HTML,
so a raw tag is shown as text rather than executed. A bare `<placeholder>` should
still be written in backticks so a reader can tell it from a tag.

## 3. Rules that are easy to get wrong

**Deleting a group returns its tasks to the backlog**, in the order they had
inside the group. The group was a plan. The tasks are the work. They are
appended after whatever is already ungrouped.

**Shipping a group does not complete its tasks.** `shipped_at` is recorded, and
any task that is still open stays open, inside that group, so the owner can see
what missed the version and move it. Reopening a shipped group clears
`shipped_at`; a later ship is a new instant.

**Marking a task done records `completed_at`.** Any other status clears it.
`dropped` is not done.

**Archived projects leave the default list.** `GET /projects?include_archived=true`
or `?status=archived` brings them back. The direct link still opens one.
Deleting a project deletes its groups and tasks.

**A reorder must name every id in that bucket once.** A partial list is a 400,
so a stale console cannot quietly drop a task by saving an old order.

**Deleting a task moves it to the trash, not out of the database.** The board
hides it and `GET /projects/{id}/trash` lists it for 30 days. A restore inside
that window puts it back where it was; a restore after it is a 400, and the row
is purged on request. This is a recovery path, not a second copy: nothing else
reads a deleted row.

**Labels are created on first use.** Sending `labels: ["user", "blocked"]` with a
task attaches both, creating whichever did not exist. An update replaces the
whole set, so `[]` clears it. Names are compared ignoring case, and one task
cannot carry two forms of the same name.

**An older id still resolves.** `project_task_aliases` maps `H-038` to a task, so
a key quoted before the number was allocated keeps working. Two projects may hold
the same old id; the prefix in the reference picks the project.

**Every change to a task is recorded.** `project_task_events` stores the field
(`status`, `priority`, `due`, `group`, `title`, `notes`, `labels`, `created`,
`deleted`, `restored`) and the value before and after, as displayed. The event
stores the field and the two values, never a rendered sentence: the console
words it with `tr()`, `eqr-task` words it in English. Send the values a task
already has and no event is written, so a repeated save leaves the history
alone. Existing tasks start with no history — their past edits were never
recorded, and backfilling them would invent facts.

**The detail response merges the two trails.** `activity` is comments and events
in time order, with `kind: "comment"` for one and the event kind for the other.
`comments` and `events` stay separate for a caller that wants one kind only.
`eqr-task show` prints the merged list.

**A task cannot move to a group in another project.** The group id has to belong
to the project in the URL.

**The list count and the progress bar differ on purpose.** A project list's
`open_tasks` is every task that is not done, dropped included: dropped work is
still unresolved. The project page's progress bar excludes `dropped` from both
the numerator and the denominator, because it is no longer planned work.

## 4. Workflows

**Start a project.** The console creates one from the Projects page; an agent
uses `eqr-task project create`. One project per repository or system. The CLI
refuses a duplicate name or prefix and names the existing project to update. The
API itself enforces only prefix uniqueness, so the console can still create two
projects with the same name — a name is a label, not a key.

**Plan.** Put the checklist in `requirements`, the phases in `roadmap`, and
either a group (general) or a version group (software) for each phase that tasks
belong to. Groups are optional: the backlog is a first-class place.

**Work.** A task starts as `todo`; `doing` communicates active work; `done`
records completion. Priority is P0..P3 or `none`. Due dates are calendar dates.
Labels are free text, created on first use. Comments carry progress and evidence;
the event stream records field changes automatically.

**Finish.** Mark the task done and attach the evidence as a comment
(`eqr-task done KEY --note "date, command/file, observed result"`). If the change
moved a requirement, the roadmap or a lesson, update the project body in the same
turn; working context that cannot live in the repository goes into a memo. A done
task beside a stale roadmap is not done.

When the work taught something specific to this project, add it as a lesson file
with `eqr-task lesson add`; a lesson any project would repeat goes to
`~/.agents/lessons/` instead.

**Hand off.** A new agent reads `eqr-task project show <project>` for the three
bodies, the lesson list, the memo list and the task counts, then `eqr-task list
--open --project <project>` for the work. A lesson or memo body is read with its
`show` command when the title looks relevant. That is the intended handoff; no
conversation context is required.

**Pause or archive.** `status` is only a label; archiving hides the project from
the default list and leaves the board intact. Delete only when the effort is
gone; delete cascades.

**Recover.** Deleting a task moves it to the trash for 30 days. A restore inside
the window puts it back in its bucket; after the window it is refused.

## 5. HTTP

Mounted at `/api/v1/projects` when `projects.enabled` is true. The host database
has to be open (it is, whenever accounts or another database capability is on).
Without it the routes answer 503. Every route is scoped to the authenticated
account: a missing row and another account's row are both 404, validation
failures are 400.

| Method | Path | Effect |
|---|---|---|
| GET | `/projects` | The account's projects. Archived are hidden unless `include_archived=true` or `status=archived`. |
| POST | `/projects` | Create. Body: `name`, optional `description`, `kind`, `identifier`. |
| GET | `/projects/{id}` | The board: `project`, `documents`, `lessons` and `memos` (summaries), groups with their tasks, backlog, `trash_count`. |
| PATCH | `/projects/{id}` | Name, `description`, kind, status, `identifier` (null clears it). |
| PATCH | `/projects/{id}/documents` | `requirements` or `roadmap` (Markdown). A missing field is left alone; an empty body is a 400. Returns the board. |
| GET | `/projects/{id}/lessons` | The lesson summaries, sorted by file name. |
| POST | `/projects/{id}/lessons` | Create a lesson file. Body: `slug` (file stem), `title`, optional `body`. |
| GET | `/projects/{id}/lessons/{lesson_id}` | One lesson with its full Markdown body. |
| PATCH | `/projects/{id}/lessons/{lesson_id}` | `title` or `body`; the slug is immutable. |
| DELETE | `/projects/{id}/lessons/{lesson_id}` | Delete the lesson file. There is no trash for lessons. |
| GET | `/projects/{id}/memos` | The memo summaries, newest update first. |
| POST | `/projects/{id}/memos` | Create a memo. Body: `title`, optional `body`. |
| GET | `/projects/{id}/memos/{memo_id}` | One memo with its Markdown body. |
| PATCH | `/projects/{id}/memos/{memo_id}` | `title` or `body`; a missing field is left alone. |
| DELETE | `/projects/{id}/memos/{memo_id}` | Delete the memo. There is no trash for memos. |
| DELETE | `/projects/{id}` | Delete the project, its groups and its tasks. |
| POST | `/projects/{id}/groups` | Append a group. |
| PATCH | `/projects/{id}/groups/{group_id}` | Name, goal, status, `target_on` (null clears it). |
| DELETE | `/projects/{id}/groups/{group_id}` | Delete the group; its tasks return to the backlog. |
| POST | `/projects/{id}/groups/reorder` | Body: `{"ids": [...]}` every group once. |
| POST | `/projects/{id}/tasks` | Append a task. `group_id` null is the backlog. |
| GET | `/projects/{id}/tasks/{task_id}` | One task with its comments, its events and the merged `activity`. |
| PATCH | `/projects/{id}/tasks/{task_id}` | Title, notes, status, priority, `due_on`, `group_id`, `labels`. A null `group_id` moves it to the backlog. |
| DELETE | `/projects/{id}/tasks/{task_id}` | Move the task to the trash. |
| POST | `/projects/{id}/tasks/{task_id}/restore` | Put a trashed task back. |
| GET | `/projects/{id}/trash` | Trashed tasks and the retention window. |
| POST | `/projects/{id}/trash/purge` | Delete trashed tasks past the window. |
| GET | `/projects/{id}/tasks/{task_id}/comments` | The evidence trail. |
| POST | `/projects/{id}/tasks/{task_id}/comments` | Append a comment. |
| POST | `/projects/{id}/tasks/reorder` | Body: `group_id` (null for the backlog) and `ids`. |
| GET | `/tasks` | Filter across projects: `project`, `status` (`open`/`done`/`all`), `label` (repeatable, AND), `priority`, `due_before`, `search`, `limit`. Each row carries `project_name` and `project_identifier`, so the slice is readable without a second lookup. |
| GET | `/tasks/{ref}` | One task by UUID, key (`H-27`) or older alias (`H-038`), with the same trail. |
| GET | `/labels` | The owner's label vocabulary. |
| POST | `/labels` | Create a label. |
| PATCH | `/labels/{label_id}` | Rename or recolour. |
| DELETE | `/labels/{label_id}` | Delete a label and its links. |

Project, group, task and document mutations return the whole board, so the
console can replace its copy without a second read; label, comment, lesson and
memo calls return their own row. Dates are `YYYY-MM-DD` or `""`. Timestamps are
UTC with a trailing `Z`.

A machine token may be read-only. The scope check lives once, in the shared auth
dependency, so a route added later cannot forget it. A read-only token is
rejected with 403 on any method outside GET/HEAD/OPTIONS.

## 6. CLI: `eqr-task`

`eqr-task` is the shell client (`~/.local/bin/eqr-task`, source in
`packages/winnie-projects/src/winnie_projects/cli.py`, installed by
`make eqr-task-install`). It talks to the loopback API with a machine token, so
no browser or login is involved. Every read command accepts `--json`.

| Command | What it does |
|---|---|
| `eqr-task projects` | One line per project with open/total task counts. `--json` for the full list. |
| `eqr-task project create --name … [--identifier X] [--kind …] [--<body>-file …]` | Create a project and optionally write its three bodies. Refuses a duplicate name or prefix. |
| `eqr-task project show <ref>` | The three bodies, the lesson list, the memo list, task counts and `content_updated_at`. `--json` for the board. |
| `eqr-task project update <ref> [--<body>…] [--status …] [--kind …]` | Replace one or more bodies; omit a body to leave it. |
| `eqr-task lesson list --project X` | The project's lesson files, sorted by file name. |
| `eqr-task lesson show --project X <ref>` | One lesson with its full Markdown body. |
| `eqr-task lesson add --project X --slug … --title … [--body …\|--body-file …]` | Add a lesson file. |
| `eqr-task lesson update --project X <ref> [--title …] [--body …\|--body-file …]` | Edit a lesson; the slug is fixed. |
| `eqr-task lesson delete --project X <ref> --yes` | Delete a lesson file. `--yes` is required: lessons have no trash. |
| `eqr-task memo list --project X` | The project's memo documents, newest update first. |
| `eqr-task memo show --project X <ref>` | One memo with its Markdown body. |
| `eqr-task memo add --project X --title … [--body …\|--body-file …]` | Add a memo document. |
| `eqr-task memo update --project X <ref> [--title …] [--body …\|--body-file …]` | Edit a memo. |
| `eqr-task memo delete --project X <ref> --yes` | Delete a memo. `--yes` is required: memos have no trash. |
| `eqr-task list [--project X] [--open\|--done] [--label L]… [--priority P] [--due-before D] [--search Q] [--limit N]` | The aggregate task list. No `--project` means every project. |
| `eqr-task show <ref>` | One task: facts, description, comments and changes in one timeline. |
| `eqr-task add --project X --title … [--desc …] [--desc-file …] [--priority P] [--label L]… [--due D] [--note …]` | Create a task; `--note` attaches the first comment. |
| `eqr-task update <ref> [--title …] [--desc …] [--due D\|none] [--priority P] [--done\|--reopen] [--label-add L] [--label-remove L] [--note …]` | Change fields, labels, or attach a comment. |
| `eqr-task done <ref> [--note …]` | Mark done and attach evidence. |
| `eqr-task note <ref> "…"` | Append a comment. |
| `eqr-task search "…"` | Title/description substring search across projects. |

A project reference is matched by identifier first, then exact name, then a
unique substring; an ambiguous substring is refused with the candidates. A task
reference is a key (`H-27`), an older id (`H-038`) or a UUID; the server resolves
all three. A memo reference is a UUID, a unique id prefix (four characters or
more), an exact title or a unique title substring. A lesson reference also
accepts the file stem (`20261215-example`) or its name with `.md`, and a unique
stem prefix.

Every project body has a literal flag and a `-file` variant (`--requirements` /
`--requirements-file`, and so on); the file form is safer for Markdown with
backticks. A body flag **replaces** the whole body. An empty string clears it
(`--roadmap ""`); omit the flag to leave it. A memo has the same `--body` /
`--body-file` pair; a memo update replaces the whole body, and `--title` without
`--body` leaves the body alone. A lesson has the same pair and fixes its file
stem at creation.

Credentials: `WINNIE_TASK_TOKEN` if set, else the file named by
`WINNIE_TASK_TOKEN_FILE`, else `~/.config/winnie/eqr-task.token` (0600, a `wnt_`
machine token). The base URL comes from `WINNIE_TASK_URL` and defaults to
`http://127.0.0.1:8000`. Never put the token on a command line or in a note.

## 7. Console

Workspace → Projects. The list hides archived projects until "Show archived",
and each card shows the key prefix, kind, status, a clamped preview of the
Markdown description, and open/doing/group counts. "Add a project" creates one.

A project page:

- edits the name, key prefix, kind and status; Delete removes the project;
- shows the project information card: three tabs (Description, Requirements,
  Roadmap), each rendered as Markdown, with "Edit" opening the
  source beside a live preview; a task progress bar (dropped excluded) and a
  requirements checkbox count;
- shows a lessons card: a list of lesson files (`<slug>.md` + title), a title
  expands the full Markdown in place, and "New lesson", "Edit" and "Delete"
  work from the same list; the file stem is chosen at creation and fixed after;
- shows a memo card: a list of memo documents with title and last update; a
  title expands its Markdown in place, and "New memo", "Edit" and "Delete"
  work from the same list — no separate memo page;
- toggles between the grouped List and the three-column status Board;
- shows the backlog and each group/version with its status and target date;
- shows a Trash card only when the project has deleted tasks, with Restore.

A task row in the list is read-only: it carries the key, status, priority, due
date, labels, group and comment count — enough to choose a task — and nothing
that changes it. Clicking the title opens the task page at
`/projects/{projectId}/tasks/{taskId}`. That page shows the description, the
facts and the history (changes and comments in one stream), and nothing is
editable until "Edit" is pressed; Save applies the edit and Cancel discards it.
Only there can a task be deleted.

Workspace → All tasks is the aggregate view: every project's tasks in one table,
filtered on the server by project, state, priority, label and free text. The
count above it is the server's total, not the number of rows rendered, and each
row links back to its project.

Markdown is rendered through `Markdown.tsx`, which never inserts HTML, so a
`<script>` in an imported description is displayed as text rather than run.
Images are not loaded; link targets are limited to http(s), mailto and relative
URLs.

## 8. Agent contract

The board is the only home for project requirements and execution status. The
chat and the session list own nothing.

- Before planning, read `eqr-task list --open` (narrowed by project/priority/
  label) and `eqr-task project show <project>`.
- If the board has no project for the repository or system, create it first:
  `eqr-task project create --name … --identifier … --kind …`. Never park the
  requirements in a README, a `TODO.md` or the chat "until the project exists".
- Update the task and the project bodies in the same turn as the work: a task
  starts, finishes, blocks or changes scope. The task carries the evidence; the
  requirements/roadmap carry the plan.
- Memos are documents an agent may add on its own initiative: working memory
  that cannot live in the repo. Use `eqr-task memo list/show/add/update`; they
  are not requirements, a plan or a lessons file, and they never hold secrets.
- Project lessons are files too: one lesson per file, `YYYYMMDD-<slug>`, added
  with `eqr-task lesson add`. A lesson any project would repeat goes to
  `~/.agents/lessons/` with its `INDEX.md` line, not into the project.
- Write board content in Chinese; keep code, commands, paths, identifiers,
  product names, dates, numbers and log strings verbatim. Code and docs in this
  repository stay in English.

The operational guide for agents is the `eqr-task` skill in `~/.agents`; this
document is the design and full reference behind it.

## 9. Out of scope

- Assignees, attachments, estimates, dependencies and subtasks.
- A separate version table. A group is the version.
- Completing tasks because their group shipped.
- Git tags, milestones from a forge, or a sync with the weekly schedule.
- A second task list, a second project store or a second memory store.
- Assistant writes. The assistant can list projects and tasks and read one;
  a gated write belongs in the executor policy, not in a prompt.

## 10. Where it lives

`packages/winnie-projects` owns the tables, the service and the router. `apps/api`
mounts it and creates `ProjectService` when the database runtime is up.
`apps/admin` is the page. Tables: `projects`, `project_groups`, `project_tasks`,
`project_labels`, `project_task_labels`, `project_task_comments`,
`project_task_aliases`, `project_task_events`, `project_memos`, and
`project_lessons`, and `auth_tokens` in `winnie_core.auth`.

The project-information columns were added by `966f4b1b0fd6` (`description`,
`requirements`, `roadmap`, `lessons`, `content_updated_at`). `b7962f922ae7`
briefly added a single `projects.memo` column; `506267c2022f` moved its content
into `project_memos` and dropped the column, because memos are a list of
documents. `3388a4ebf90d` moved the single `projects.lessons` body into
`project_lessons`, one row per bullet; the full text of the 82 files moved out
of `~/.agents/lessons` was restored from that repository's history with
`scripts/import-project-lessons.py`. `alembic check` must stay clean;
`uv run alembic upgrade head` is the upgrade path.

A machine client authenticates with a token minted on the host:

```bash
uv run python -m winnie_api.cli.token create --name eqr-task
uv run python -m winnie_api.cli.token list
uv run python -m winnie_api.cli.token revoke <id>
```

The token is printed once and stored as a SHA-256 hash. `--scope read` produces a
credential that cannot mutate anything.
