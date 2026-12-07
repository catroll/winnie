# Projects

Status: the console and the HTTP API are implemented. The assistant cannot read
or write projects yet; that is the next increment, recorded in
[todo.md](./todo.md).

This package is also the intended home of the task board that currently runs on
Vikunja. That is a planned replacement, not a shipped one: the compatibility
checklist, the measured data and the cutover gates are in
[projects-vikunja-migration.md](./projects-vikunja-migration.md). Until that
checklist is accepted, the board of record stays Vikunja and `eqr-task`.

A project is one effort the owner is tracking. Winnie can hold several. Each
project has tasks, and tasks can be gathered into groups. A software project
uses a group as a version (`0.4`, `2026.11`); a general project uses the same
group as a phase or a theme. The stored shape does not change with the kind.

This is a capability of the assistant's owner, not a team tracker. There is one
account's data, no assignees, and no second user inside a project.

## 1. Model

```text
Project
  kind: general | software          # a label, not a second schema
  status: active | paused | done | archived
  TaskGroup                         # ordered; a version when kind is software
    status: open | shipped | dropped
    target_on                       # optional calendar date
  Task
    group_id null                   # the backlog
    status: todo | doing | done | dropped
    priority: low | normal | high
    due_on                          # optional calendar date
```

Names are labels, not keys. Two projects may share a name. Every row carries
the owner's user id, and a row that belongs to someone else is a 404, the same
as a missing row.

`kind` only changes the words in the console: a software project says
"Versions" and "Released"; a general project says "Groups" and "Finished".
Changing kind does not move or rewrite tasks.

## 2. Rules that are easy to get wrong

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

A task cannot move to a group in another project. The group id has to belong to
the project in the URL.

## 3. HTTP

Mounted at `/api/v1/projects` when `projects.enabled` is true. The host database
has to be open (it is, whenever accounts or another database capability is
on). Without it the routes answer 503.

| Method | Path | Effect |
|---|---|---|
| GET | `/projects` | The account's projects. Archived are hidden unless asked for. |
| POST | `/projects` | Create. Body: `name`, optional `summary`, `kind`. |
| GET | `/projects/{id}` | The board: project, groups with their tasks, backlog. |
| PATCH | `/projects/{id}` | Name, summary, kind, status. |
| DELETE | `/projects/{id}` | Delete the project, its groups and its tasks. |
| POST | `/projects/{id}/groups` | Append a group. |
| PATCH | `/projects/{id}/groups/{group_id}` | Name, goal, status, `target_on` (null clears it). |
| DELETE | `/projects/{id}/groups/{group_id}` | Delete the group; its tasks return to the backlog. |
| POST | `/projects/{id}/groups/reorder` | Body: `{"ids": [...]}` every group once. |
| POST | `/projects/{id}/tasks` | Append a task. `group_id` null is the backlog. |
| PATCH | `/projects/{id}/tasks/{task_id}` | Title, notes, status, priority, `due_on`, `group_id`. A null `group_id` moves it to the backlog. |
| DELETE | `/projects/{id}/tasks/{task_id}` | Delete the task. |
| POST | `/projects/{id}/tasks/reorder` | Body: `group_id` (null for the backlog) and `ids`. |

Creates and mutations other than project create/update/delete return the whole
board, so the console can replace its copy without a second read. Dates are
`YYYY-MM-DD` or `""`. Timestamps are UTC with a trailing `Z`.

## 4. Console

Workspace → Projects. The list hides archived projects until "Show archived".
A project page edits the name, summary, kind and status, then shows the backlog
and each group. Tasks move between groups with the "Move to" control. Up and
down reorder within the current bucket. The page is for the signed-in account,
not only administrators.

## 5. Out of scope

- Assignees, comments, attachments, estimates, dependencies and subtasks.
- A separate version table. A group is the version.
- Completing tasks because their group shipped.
- Git tags, milestones from a forge, or a sync with the weekly schedule.
- The assistant. It should be able to list open work and file a task the owner
  asked for. That skill is not in this increment; the confirmation gate for a
  write belongs in the executor policy, not in a prompt.

## 6. Where it lives

`packages/winnie-projects` owns the tables, the service and the router. `apps/api`
mounts it and creates `ProjectService` when the database runtime is up.
`apps/admin` is the page. Tables: `projects`, `project_groups`, `project_tasks`.
