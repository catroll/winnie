# Projects

Status: done, and this is the host's task board since 2026-12-08. The store
covers keys with older ids resolvable, labels, comments, search, a 30-day trash
and machine tokens; the console shows them; `eqr-task` drives them from a
shell. Since 2026-12-10 the console keeps a task's history (field changes
recorded by the API, merged with comments) and edits a task only on its own
page. Since 2026-12-14 a project also carries its own Markdown — a rendered
description, a requirements checklist, a progress/roadmap narrative and the
lessons that are specific to it — so one board response is enough for an agent
to see the plan and continue the unfinished work. The migration off Vikunja,
the measured data and the cutover gates are
in [projects-vikunja-migration.md](./projects-vikunja-migration.md); the old
instance is kept read-only for 30 days as the rollback.

The assistant cannot read or write projects yet; that is the next increment,
recorded in [todo.md](./todo.md).

A project is one effort the owner is tracking. Winnie can hold several. Each
project has tasks, and tasks can be gathered into groups. A software project
uses a group as a version (`0.4`, `2026.11`); a general project uses the same
group as a phase or a theme. The stored shape does not change with the kind.

This is a capability of the assistant's owner, not a team tracker. There is one
account's data, no assignees, and no second user inside a project.

## 1. Model

```text
Project
  identifier                        # H, WN, STD; unique per owner, optional
  kind: general | software          # a label, not a second schema
  status: active | paused | done | archived
  description                       # Markdown, rendered on the project page
  requirements                      # Markdown checklist: - [ ] / - [x]
  roadmap                           # Markdown plan and progress narrative
  lessons                           # Markdown, this project only
  content_updated_at                # when the four bodies last changed
  TaskGroup                         # ordered; a version when kind is software
    status: open | shipped | dropped
    target_on                       # optional calendar date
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

Names are labels, not keys. Two projects may share a name. Every row carries
the owner's user id, and a row that belongs to someone else is a 404, the same
as a missing row.

`priority` has five values because the board's own convention is P0..P3. `none`
is a task nobody ranked; it is not the least urgent one, and a console must not
render it as P3.

`number` is allocated once and never reused, including after a delete, so a key
quoted in a commit or a comment keeps naming the same task. Without an
identifier the key is `#7` and only resolves inside its project.

`kind` only changes the words in the console: a software project says
"Versions" and "Released"; a general project says "Groups" and "Finished".
Changing kind does not move or rewrite tasks.

## 2. Rules that are easy to get wrong

**Project information is four Markdown bodies, and it is not a second task
list.** `description` is the project row's own text (the list card renders it
clamped, the project page renders it whole). `requirements`, `roadmap` and
`lessons` travel with the board as `documents` and are edited through
`PATCH /projects/{id}/documents`. The convention is:

- `requirements` is a checklist: `- [ ] R1: ...` is open, `- [x] R1: ...` is
  met. The console counts the boxes; it does not infer progress from prose.
- `roadmap` is the plan and the narrative of what has shipped. The progress bar
  and the task counts come from the board's tasks and groups, never from
  parsing this text.
- `lessons` is only what this project itself taught. A lesson any project would
  repeat belongs in `~/.agents/lessons/`, not here.

`content_updated_at` moves only when one of the four bodies changes;
`updated_at` also moves on a task edit, so it cannot answer "is the plan
current?". Sending the body a document already has is a no-op, not an error;
a call that names no document is a 400.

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

A task cannot move to a group in another project. The group id has to belong to
the project in the URL.

## 3. HTTP

Mounted at `/api/v1/projects` when `projects.enabled` is true. The host database
has to be open (it is, whenever accounts or another database capability is
on). Without it the routes answer 503.

| Method | Path | Effect |
|---|---|---|
| GET | `/projects` | The account's projects. Archived are hidden unless asked for. |
| POST | `/projects` | Create. Body: `name`, optional `description`, `kind`, `identifier`. |
| GET | `/projects/{id}` | The board: project, `documents`, groups with their tasks, backlog, `trash_count`. |
| PATCH | `/projects/{id}` | Name, `description`, kind, status, `identifier` (null clears it). |
| PATCH | `/projects/{id}/documents` | `requirements`, `roadmap` or `lessons` (Markdown). A missing field is left alone; an empty body is a 400. Returns the board. |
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

Creates and mutations other than project create/update/delete return the whole
board, so the console can replace its copy without a second read. Dates are
`YYYY-MM-DD` or `""`. Timestamps are UTC with a trailing `Z`.

## 4. Console

Workspace → Projects. The list hides archived projects until "Show archived",
and each card shows the key prefix and a clamped preview of the Markdown
description. A project page edits the name, key prefix, kind and status, then
shows the project information and the backlog and each group.

Project information is four tabs: Description, Requirements, Roadmap and
Lessons. Each renders Markdown through `Markdown.tsx`, and "Edit" opens the
source beside a live preview. The card also shows a task progress bar
computed from the board (dropped tasks are excluded), and the Requirements tab
counts `- [ ]` / `- [x]` checkboxes. Nothing is editable until "Edit" is
pressed, so opening a project cannot overwrite a plan.

A task row in the list is read-only: it carries the key, status, priority, due
date, labels, group and comment count — enough to choose a task — and nothing
that changes it. Clicking the title opens the task page at
`/projects/{projectId}/tasks/{taskId}`. That page shows the description, the
facts and the history (changes and comments in one stream), and nothing on it
is editable until "Edit" is pressed; Save applies the edit and Cancel discards
it. Only there can a task be deleted.

Descriptions and comments render through `Markdown.tsx`, which never inserts
HTML, so a `<script>` in an imported description is displayed as text rather
than run.

The List/Board toggle switches between the grouped layout and three columns by
status. Both render the same tasks from the same response, so the count above
the toggle matches either view. The trash card appears only when a project has
deleted tasks and offers a restore.

Workspace → All tasks is the aggregate view: every project's tasks in one table,
filtered on the server by project, state, priority, label and free text. The
count above it is the server's total, not the number of rows rendered, and each
row links back to its project.

A project description is Markdown too, and is rendered through the same
component as a task description.

The page is for the signed-in account, not only administrators.

## 5. Out of scope

- Assignees, attachments, estimates, dependencies and subtasks.
- A separate version table. A group is the version.
- Completing tasks because their group shipped.
- Git tags, milestones from a forge, or a sync with the weekly schedule.
- The assistant. It should be able to list open work and file a task the owner
  asked for. That skill is not in this increment; the confirmation gate for a
  write belongs in the executor policy, not in a prompt.

## 6. Where it lives

`packages/winnie-projects` owns the tables, the service and the router. `apps/api`
mounts it and creates `ProjectService` when the database runtime is up.
`apps/admin` is the page. Tables: `projects`, `project_groups`, `project_tasks`,
`project_labels`, `project_task_labels`, `project_task_comments`,
`project_task_aliases`, and `auth_tokens` in `winnie_core.auth`.

A machine client authenticates with a token minted on the host:

```bash
uv run python -m winnie_api.cli.token create --name eqr-task
uv run python -m winnie_api.cli.token list
uv run python -m winnie_api.cli.token revoke <id>
```

The token is printed once and stored as a SHA-256 hash. `--scope read` produces a
credential that cannot mutate anything: the check lives in the shared auth
dependency, so a route added later cannot forget it.

`eqr-task project show WN` prints all four bodies with the task counts;
`eqr-task project update WN --requirements-file ... --roadmap-file ...`
writes them. Every body has a `-file` variant because a Markdown plan is not
worth shell-quoting.

`eqr-task project create --name "..." --identifier XX --kind software`
creates the board entry first. A repository or system that has no project gets
one here, not a requirements file in the checkout; the command refuses a
duplicate name or prefix and names the existing project to update instead.
