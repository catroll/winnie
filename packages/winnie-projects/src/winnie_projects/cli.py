"""``eqr-task``: command line access to the owner's task board.

The board is the single place where work is tracked on this host, and every
agent session drives it through this client. The commands and flags are the
contract; the transport underneath changed when the board moved out of the
separate server, and nothing a caller types should have to change with it.

The client is deliberately stdlib-only: it must run from a shell that has no
project virtualenv, and a broken dependency must not be able to stop an agent
from recording what it did.

    eqr-task list --open --project H
    eqr-task show H-038
    eqr-task add --project WN --title "..." --priority P2 --label B-backlog
    eqr-task done WN-9 --note "2026-12-08: tested, 625 passed"
    eqr-task project create --name "New system" --identifier NW --kind software
    eqr-task project show WN
    eqr-task project update WN --requirements-file /tmp/wn-requirements.md
    eqr-task lesson list --project WN
    eqr-task lesson add --project WN --slug 20261215-example --title "..." --body-file /tmp/lesson.md
    eqr-task memo list WN
    eqr-task memo add WN --title "..." --body-file /tmp/memo.md

Credentials: ``WINNIE_TASK_TOKEN`` if set, else the file named by
``WINNIE_TASK_TOKEN_FILE``, else ``~/.config/winnie/eqr-task.token``. The base
URL comes from ``WINNIE_TASK_URL`` and defaults to the loopback API.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_TOKEN_FILE = Path("~/.config/winnie/eqr-task.token")

PRIORITIES = {"P0", "P1", "P2", "P3", "NONE"}
# The two Markdown documents a project carries beside its description. The
# description lives on the project row because the list card renders it; these
# are edited through the documents endpoint.
PROJECT_DOCUMENTS = ("requirements", "roadmap")


class TaskError(Exception):
    """A user-facing failure; printed without a traceback."""


# --------------------------------------------------------------------------
# Transport
# --------------------------------------------------------------------------


def base_url() -> str:
    return os.environ.get("WINNIE_TASK_URL", DEFAULT_BASE_URL).rstrip("/")


def read_token() -> str:
    token = os.environ.get("WINNIE_TASK_TOKEN", "").strip()
    if token:
        return token
    raw_path = os.environ.get("WINNIE_TASK_TOKEN_FILE")
    path = Path(raw_path).expanduser() if raw_path else DEFAULT_TOKEN_FILE.expanduser()
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise TaskError(
            f"no token: set WINNIE_TASK_TOKEN or create {path}"
        ) from exc
    if not token:
        raise TaskError(f"token file is empty: {path}")
    return token


def call(method: str, path: str, body: dict | None = None, params: dict | None = None):
    """One request. Returns (status, decoded payload)."""
    url = base_url() + path
    if params:
        cleaned = {key: value for key, value in params.items() if value is not None}
        if cleaned:
            url += "?" + urllib.parse.urlencode(cleaned, doseq=True)
    data = None
    headers = {"Authorization": f"Bearer {read_token()}", "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method.upper())
    for key, value in headers.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read()
            return response.status, json.loads(payload) if payload else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            detail = json.loads(raw).get("detail")
        except (ValueError, AttributeError):
            detail = raw.decode("utf-8", "replace")
        return exc.code, {"detail": detail}
    except urllib.error.URLError as exc:
        raise TaskError(f"cannot reach {url}: {exc.reason}") from exc


def api_ok(method: str, path: str, body: dict | None = None, params: dict | None = None):
    status, payload = call(method, path, body, params)
    if status >= 400:
        detail = (payload or {}).get("detail") or f"HTTP {status}"
        raise TaskError(str(detail))
    return payload


def quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


# --------------------------------------------------------------------------
# Lookups
# --------------------------------------------------------------------------


def projects() -> list[dict]:
    return api_ok("GET", "/api/v1/projects", params={"include_archived": "true"})["projects"]


def find_project(ref: str) -> dict:
    """Resolve by identifier first, then name, then a unique substring."""
    wanted = ref.strip().lower()
    rows = projects()
    for project in rows:
        if (project.get("identifier") or "").lower() == wanted:
            return project
    for project in rows:
        if project["name"].lower() == wanted:
            return project
    liked = [row for row in rows if wanted in row["name"].lower()]
    if len(liked) == 1:
        return liked[0]
    if not liked:
        listing = ", ".join(f"{r['name']} [{r.get('identifier') or '-'}]" for r in rows)
        raise TaskError(f"no project matches {ref!r}; known: {listing}")
    raise TaskError("project name is ambiguous: " + ", ".join(r["name"] for r in liked))


def resolve(ref: str) -> dict:
    """A task by key, older id or UUID. The server knows every form."""
    return api_ok("GET", f"/api/v1/tasks/{quote(ref)}")


def project_board(project_id: str) -> dict:
    return api_ok("GET", f"/api/v1/projects/{project_id}")


def find_memo(project_id: str, ref: str) -> dict:
    """Resolve a memo by UUID, unique id prefix, exact title or title substring."""
    rows = api_ok("GET", f"/api/v1/projects/{project_id}/memos")
    wanted = ref.strip()
    if not wanted:
        raise TaskError("memo reference is empty")
    wanted_id = wanted.lower()
    for row in rows:
        if row["id"].lower() == wanted_id:
            return row
    if len(wanted_id) >= 4:
        by_prefix = [row for row in rows if row["id"].lower().startswith(wanted_id)]
        if len(by_prefix) == 1:
            return by_prefix[0]
    by_title = [
        row for row in rows if row["title"].strip().casefold() == wanted.casefold()
    ]
    if len(by_title) == 1:
        return by_title[0]
    liked = [
        row for row in rows if wanted.casefold() in row["title"].strip().casefold()
    ]
    if len(liked) == 1:
        return liked[0]
    if not liked:
        known = "; ".join(short_memo(row) for row in rows) or "none"
        raise TaskError(f"no memo matches {ref!r}; known: {known}")
    raise TaskError("memo title is ambiguous: " + ", ".join(r["title"] for r in liked))


def find_lesson(project_id: str, ref: str) -> dict:
    """Resolve a lesson by UUID, id prefix, slug (with or without .md) or title."""
    rows = api_ok("GET", f"/api/v1/projects/{project_id}/lessons")
    wanted = ref.strip()
    if not wanted:
        raise TaskError("lesson reference is empty")
    wanted_id = wanted.lower()
    for row in rows:
        if row["id"].lower() == wanted_id:
            return row
    if len(wanted_id) >= 4:
        by_prefix = [row for row in rows if row["id"].lower().startswith(wanted_id)]
        if len(by_prefix) == 1:
            return by_prefix[0]
    wanted_slug = wanted[:-3] if wanted.lower().endswith(".md") else wanted
    by_slug = [
        row for row in rows if row["slug"].casefold() == wanted_slug.casefold()
    ]
    if len(by_slug) == 1:
        return by_slug[0]
    by_slug_prefix = [
        row
        for row in rows
        if row["slug"].casefold().startswith(wanted_slug.casefold())
    ]
    if len(by_slug_prefix) == 1:
        return by_slug_prefix[0]
    by_title = [
        row for row in rows if row["title"].strip().casefold() == wanted.casefold()
    ]
    if len(by_title) == 1:
        return by_title[0]
    liked = [
        row for row in rows if wanted.casefold() in row["title"].strip().casefold()
    ]
    if len(liked) == 1:
        return liked[0]
    if not liked:
        known = "; ".join(short_lesson(row) for row in rows) or "none"
        raise TaskError(f"no lesson matches {ref!r}; known: {known}")
    raise TaskError(
        "lesson title is ambiguous: " + ", ".join(r["slug"] for r in liked)
    )


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------


def priority_value(value: str | None) -> str | None:
    if value is None:
        return None
    key = value.strip().upper()
    if key not in PRIORITIES:
        raise TaskError("priority must be P0, P1, P2, P3 or none")
    return "none" if key == "NONE" else key


def short_task(task: dict) -> str:
    parts = [task["key"]]
    if task.get("priority") and task["priority"] != "none":
        parts.append(f"[{task['priority']}]")
    title = task["title"]
    if task.get("status") == "done":
        title = f"[x] {title}"
    due = task.get("due_on") or ""
    if due and task.get("status") != "done":
        title += f"  (due {due})"
    parts.append(title)
    labels = [label["name"] for label in task.get("labels") or []]
    if labels:
        parts.append("+" + " +".join(labels))
    if task.get("status") == "dropped":
        parts.append("(dropped)")
    if task.get("comment_count"):
        parts.append(f"({task['comment_count']} comments)")
    return "  ".join(parts)


def print_task(task: dict) -> None:
    print(short_task(task))


def short_memo(memo: dict) -> str:
    return (
        f"{memo['id'][:8]}  {memo['title']}  "
        f"(updated {memo.get('updated_at') or '-'})"
    )


def short_lesson(lesson: dict) -> str:
    return (
        f"{lesson['slug']}.md  {lesson['title']}  "
        f"(updated {lesson.get('updated_at') or '-'})"
    )


def document_text(
    value: str | None, path: str | None, label: str
) -> str | None:
    """The explicit value, or the file's contents. ``None`` means "leave it"."""
    if path:
        try:
            return Path(path).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            raise TaskError(f"cannot read {label} from {path}: {exc}") from exc
    return value


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def cmd_projects(args: argparse.Namespace) -> int:
    rows = projects()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in sorted(rows, key=lambda r: (r.get("identifier") or "zz", r["name"])):
        identifier = row.get("identifier") or "-"
        print(
            f"{identifier:>5}  {row['name']:<28} "
            f"open {row['open_tasks']:>3}  total {row['open_tasks'] + row['done_tasks']:>3}"
        )
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    params: dict = {"status": "all"}
    if args.project:
        params["project"] = find_project(args.project)["id"]
    if args.open:
        params["status"] = "open"
    if args.done:
        params["status"] = "done"
    if args.label:
        params["label"] = args.label
    if args.priority:
        params["priority"] = priority_value(args.priority)
    if args.due_before:
        params["due_before"] = args.due_before
    if args.search:
        params["search"] = args.search
    if args.limit:
        params["limit"] = args.limit
    page = api_ok("GET", "/api/v1/tasks", params=params)
    if args.json:
        print(json.dumps(page["tasks"], ensure_ascii=False, indent=2))
        return 0
    for task in page["tasks"]:
        print_task(task)
    if not page["tasks"]:
        print("no tasks", file=sys.stderr)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    task = resolve(args.ref)
    if args.json:
        print(json.dumps(task, ensure_ascii=False, indent=2))
        return 0
    print(f"{task['key']}  {task['title']}")
    print(f"status: {task['status']}   priority: {task['priority']}")
    if task.get("due_on"):
        print(f"due: {task['due_on']}")
    labels = [label["name"] for label in task.get("labels") or []]
    if labels:
        print("labels: " + ", ".join(labels))
    if task.get("completed_at"):
        print(f"completed: {task['completed_at']}")
    if task.get("notes"):
        print()
        print(task["notes"])
    # One timeline: a change and a comment are both evidence, and reading them
    # apart loses which came first. The console shows the same list.
    for entry in task.get("activity") or _legacy_comments(task):
        print()
        print(f"--- {entry['created_at']}")
        if entry["kind"] == "comment":
            print(entry.get("body") or "")
        else:
            print(describe_event(entry))
    return 0


def describe_event(entry: dict) -> str:
    """Word one change for a terminal. The console translates its own copy."""
    kind = entry["kind"]
    before = entry.get("from_value") or ""
    after = entry.get("to_value") or ""
    if kind == "created":
        return "created"
    if kind == "title":
        return f"title: {before} -> {after}"
    if kind == "notes":
        return "updated the description"
    if kind == "due":
        if not after:
            return "cleared the due date"
        return f"due: {before or 'none'} -> {after}"
    if kind == "group":
        return f"group: {before or 'backlog'} -> {after or 'backlog'}"
    if kind == "labels":
        return f"labels: {before or 'none'} -> {after or 'none'}"
    if kind in {"status", "priority"}:
        return f"{kind}: {before} -> {after}"
    return kind.replace("_", " ")


def _legacy_comments(task: dict) -> list[dict]:
    """The timeline before the API returned ``activity``: comments only."""
    return [
        {"kind": "comment", "created_at": comment["created_at"], "body": comment["body"]}
        for comment in task.get("comments") or []
    ]


def cmd_add(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    if args.desc_file:
        args.desc = Path(args.desc_file).read_text(encoding="utf-8")
    body: dict = {"title": args.title, "notes": args.desc or ""}
    if args.due:
        body["due_on"] = args.due
    priority = priority_value(args.priority)
    if priority:
        body["priority"] = priority
    if args.label:
        body["labels"] = args.label
    board = api_ok("POST", f"/api/v1/projects/{project['id']}/tasks", body)
    everything = [t for group in board["groups"] for t in group["tasks"]] + board["backlog"]
    task = max(everything, key=lambda t: t["number"])
    if args.note:
        api_ok(
            "POST",
            f"/api/v1/projects/{project['id']}/tasks/{task['id']}/comments",
            {"body": args.note},
        )
        task = resolve(task["key"])
    if args.json:
        print(json.dumps(task, ensure_ascii=False, indent=2))
    else:
        print(f"created {task['key']}  {task['title']}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    task = resolve(args.ref)
    patch: dict = {}
    if args.title:
        patch["title"] = args.title
    if args.desc is not None:
        patch["notes"] = args.desc
    if args.due is not None:
        if args.due.lower() == "none":
            patch["due_on"] = None
        else:
            patch["due_on"] = args.due
    if args.priority is not None:
        patch["priority"] = priority_value(args.priority)
    if args.done:
        patch["status"] = "done"
    if args.reopen:
        patch["status"] = "todo"
    labels = [label["name"] for label in task.get("labels") or []]
    changed_labels = list(labels)
    for name in args.label_remove or []:
        match = next(
            (label for label in changed_labels if label.lower() == name.lower()), None
        )
        if match is None:
            raise TaskError(f"task has no label {name!r}")
        changed_labels.remove(match)
    for name in args.label_add or []:
        if not any(label.lower() == name.lower() for label in changed_labels):
            changed_labels.append(name)
    if changed_labels != labels:
        patch["labels"] = changed_labels
    if not patch and not args.note:
        raise TaskError(
            "nothing to update; pass --title/--desc/--due/--priority/--done/--reopen/--label-*"
        )
    if patch:
        api_ok(
            "PATCH",
            f"/api/v1/projects/{task['project_id']}/tasks/{task['id']}",
            patch,
        )
    if args.note:
        api_ok(
            "POST",
            f"/api/v1/projects/{task['project_id']}/tasks/{task['id']}/comments",
            {"body": args.note},
        )
    updated = resolve(task["key"])
    if args.json:
        print(json.dumps(updated, ensure_ascii=False, indent=2))
    else:
        print(f"updated {updated['key']}  status={updated['status']}")
    return 0


def cmd_done(args: argparse.Namespace) -> int:
    task = resolve(args.ref)
    if task.get("status") != "done":
        api_ok(
            "PATCH",
            f"/api/v1/projects/{task['project_id']}/tasks/{task['id']}",
            {"status": "done"},
        )
    if args.note:
        api_ok(
            "POST",
            f"/api/v1/projects/{task['project_id']}/tasks/{task['id']}/comments",
            {"body": args.note},
        )
    print(f"done {task['key']}  {task['title']}")
    return 0


def cmd_note(args: argparse.Namespace) -> int:
    task = resolve(args.ref)
    api_ok(
        "POST",
        f"/api/v1/projects/{task['project_id']}/tasks/{task['id']}/comments",
        {"body": args.text},
    )
    print(f"comment added to {task['key']}")
    return 0


def cmd_project_show(args: argparse.Namespace) -> int:
    board = project_board(find_project(args.ref)["id"])
    if args.json:
        print(json.dumps(board, ensure_ascii=False, indent=2))
        return 0
    project = board["project"]
    # Match the console's progress bar: a dropped task is not planned work, so
    # it is neither done nor part of the denominator.
    tasks = [
        task
        for group in board["groups"]
        for task in group["tasks"]
        if task["status"] != "dropped"
    ]
    tasks += [task for task in board["backlog"] if task["status"] != "dropped"]
    done = sum(1 for task in tasks if task["status"] == "done")
    print(
        f"{project['identifier'] or '-':>5}  {project['name']}  "
        f"[{project['kind']}, {project['status']}]"
    )
    print(f"tasks: {done}/{len(tasks)} done")
    if project.get("content_updated_at"):
        print(f"information updated: {project['content_updated_at']}")
    documents = board.get("documents") or {}
    for heading, body in (
        ("Description", project.get("description") or ""),
        ("Requirements", documents.get("requirements") or ""),
        ("Roadmap", documents.get("roadmap") or ""),
    ):
        print()
        print(f"## {heading}")
        print()
        print(body or f"(no {heading.lower()} yet)")
    lessons = board.get("lessons") or []
    print()
    print("## Lessons")
    print()
    if lessons:
        for lesson in lessons:
            print(short_lesson(lesson))
    else:
        print("(no project lessons yet)")
    memos = board.get("memos") or []
    print()
    print("## Memos")
    print()
    if memos:
        for memo in memos:
            print(short_memo(memo))
    else:
        print("(no memos yet)")
    return 0


def cmd_project_create(args: argparse.Namespace) -> int:
    """Create the project a repo/system needs before its work can be recorded.

    The board is the only home for requirements and status, so a missing
    project is created there rather than writing the plan into the checkout.
    Refuse a duplicate name or prefix: two entries for one effort split the
    record, and `project update` already edits an existing one.
    """
    wanted_name = args.name.strip()
    if not wanted_name:
        raise TaskError("name is required")
    wanted_identifier = (args.identifier or "").strip().upper()
    for row in projects():
        if wanted_identifier and (row.get("identifier") or "").upper() == wanted_identifier:
            raise TaskError(
                f"identifier {wanted_identifier} already belongs to {row['name']!r}; "
                f"use eqr-task project update {wanted_identifier}"
            )
        if row["name"].strip().casefold() == wanted_name.casefold():
            existing_ref = row.get("identifier") or row["name"]
            raise TaskError(
                f"project {row['name']!r} already exists; "
                f"use eqr-task project update {existing_ref}"
            )
    body: dict = {"name": wanted_name, "kind": args.kind}
    if wanted_identifier:
        body["identifier"] = wanted_identifier
    description = document_text(
        args.description, args.description_file, "description"
    )
    if description is not None:
        body["description"] = description
    created = api_ok("POST", "/api/v1/projects", body)
    documents: dict = {}
    for field in PROJECT_DOCUMENTS:
        value = document_text(
            getattr(args, field), getattr(args, f"{field}_file"), field
        )
        if value is not None:
            documents[field] = value
    if documents:
        api_ok(
            "PATCH",
            f"/api/v1/projects/{created['id']}/documents",
            documents,
        )
    print(
        f"created {created['identifier'] or '-'}  {created['name']}  "
        f"({', '.join(sorted(documents)) or 'no documents'})"
    )
    return 0


def cmd_project_update(args: argparse.Namespace) -> int:
    project = find_project(args.ref)
    patch: dict = {}
    documents: dict = {}
    description = document_text(
        args.description, args.description_file, "description"
    )
    if description is not None:
        patch["description"] = description
    for field in PROJECT_DOCUMENTS:
        value = document_text(
            getattr(args, field), getattr(args, f"{field}_file"), field
        )
        if value is not None:
            documents[field] = value
    if args.status:
        patch["status"] = args.status
    if args.kind:
        patch["kind"] = args.kind
    if not patch and not documents:
        raise TaskError(
            "nothing to update; pass --description/--requirements/--roadmap "
            "(or a -file variant), --status or --kind"
        )
    if patch:
        api_ok("PATCH", f"/api/v1/projects/{project['id']}", patch)
    if documents:
        api_ok(
            "PATCH",
            f"/api/v1/projects/{project['id']}/documents",
            documents,
        )
    board = project_board(project["id"])
    updated = board["project"]
    changed = ", ".join(sorted(set(patch) | set(documents)))
    print(
        f"updated {updated['identifier'] or '-'}  {updated['name']}  ({changed})"
    )
    return 0


def cmd_lesson_list(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    rows = api_ok("GET", f"/api/v1/projects/{project['id']}/lessons")
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in rows:
        print(short_lesson(row))
    if not rows:
        print("no lessons", file=sys.stderr)
    return 0


def cmd_lesson_show(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    row = find_lesson(project["id"], args.ref)
    lesson = api_ok(
        "GET", f"/api/v1/projects/{project['id']}/lessons/{row['id']}"
    )
    if args.json:
        print(json.dumps(lesson, ensure_ascii=False, indent=2))
        return 0
    print(f"{lesson['slug']}.md  {lesson['title']}")
    print(f"updated: {lesson['updated_at']}")
    print()
    print(lesson["body"] or "(empty lesson)")
    return 0


def cmd_lesson_add(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    body = document_text(args.body, args.body_file, "body")
    lesson = api_ok(
        "POST",
        f"/api/v1/projects/{project['id']}/lessons",
        {"slug": args.slug, "title": args.title, "body": body or ""},
    )
    print(f"created lesson {lesson['slug']}.md  {lesson['title']}")
    return 0


def cmd_lesson_update(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    row = find_lesson(project["id"], args.ref)
    patch: dict = {}
    if args.title is not None:
        patch["title"] = args.title
    body = document_text(args.body, args.body_file, "body")
    if body is not None:
        patch["body"] = body
    if not patch:
        raise TaskError("nothing to update; pass --title/--body/--body-file")
    lesson = api_ok(
        "PATCH",
        f"/api/v1/projects/{project['id']}/lessons/{row['id']}",
        patch,
    )
    print(f"updated lesson {lesson['slug']}.md  {lesson['title']}")
    return 0


def cmd_lesson_delete(args: argparse.Namespace) -> int:
    if not args.yes:
        raise TaskError("pass --yes to delete a lesson; lessons have no trash")
    project = find_project(args.project)
    row = find_lesson(project["id"], args.ref)
    api_ok(
        "DELETE", f"/api/v1/projects/{project['id']}/lessons/{row['id']}"
    )
    print(f"deleted lesson {row['slug']}.md  {row['title']}")
    return 0


def cmd_memo_list(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    rows = api_ok("GET", f"/api/v1/projects/{project['id']}/memos")
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for row in rows:
        print(short_memo(row))
    if not rows:
        print("no memos", file=sys.stderr)
    return 0


def cmd_memo_show(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    row = find_memo(project["id"], args.ref)
    memo = api_ok(
        "GET", f"/api/v1/projects/{project['id']}/memos/{row['id']}"
    )
    if args.json:
        print(json.dumps(memo, ensure_ascii=False, indent=2))
        return 0
    print(f"{memo['title']}  [{project['identifier'] or '-'} memo {memo['id'][:8]}]")
    print(f"updated: {memo['updated_at']}")
    print()
    print(memo["body"] or "(empty memo)")
    return 0


def cmd_memo_add(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    body = document_text(args.body, args.body_file, "body")
    memo = api_ok(
        "POST",
        f"/api/v1/projects/{project['id']}/memos",
        {"title": args.title, "body": body or ""},
    )
    print(f"created memo {memo['id'][:8]}  {memo['title']}")
    return 0


def cmd_memo_update(args: argparse.Namespace) -> int:
    project = find_project(args.project)
    row = find_memo(project["id"], args.ref)
    patch: dict = {}
    if args.title is not None:
        patch["title"] = args.title
    body = document_text(args.body, args.body_file, "body")
    if body is not None:
        patch["body"] = body
    if not patch:
        raise TaskError("nothing to update; pass --title/--body/--body-file")
    memo = api_ok(
        "PATCH",
        f"/api/v1/projects/{project['id']}/memos/{row['id']}",
        patch,
    )
    print(f"updated memo {memo['id'][:8]}  {memo['title']}")
    return 0


def cmd_memo_delete(args: argparse.Namespace) -> int:
    if not args.yes:
        raise TaskError("pass --yes to delete a memo; memos have no trash")
    project = find_project(args.project)
    row = find_memo(project["id"], args.ref)
    api_ok(
        "DELETE", f"/api/v1/projects/{project['id']}/memos/{row['id']}"
    )
    print(f"deleted memo {row['id'][:8]}  {row['title']}")
    return 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eqr-task", description="Manage the task board.")
    sub = parser.add_subparsers(dest="command", required=True)

    projects_cmd = sub.add_parser("projects", help="list projects with open/total counts")
    projects_cmd.add_argument("--json", action="store_true")
    projects_cmd.set_defaults(func=cmd_projects)

    list_cmd = sub.add_parser("list", help="list tasks")
    list_cmd.add_argument("--project", help="project title, identifier or substring")
    list_cmd.add_argument("--open", action="store_true", help="only unfinished tasks")
    list_cmd.add_argument("--done", action="store_true", help="only finished tasks")
    list_cmd.add_argument(
        "--label", action="append", default=[], help="label title (repeatable)"
    )
    list_cmd.add_argument("--priority", help="P0..P3")
    list_cmd.add_argument("--due-before", help="YYYY-MM-DD")
    list_cmd.add_argument("--search", help="substring of title or notes")
    list_cmd.add_argument("--limit", type=int)
    list_cmd.add_argument("--json", action="store_true")
    list_cmd.set_defaults(func=cmd_list)

    show_cmd = sub.add_parser("show", help="show one task")
    show_cmd.add_argument("ref", help="key, older id like H-038, or UUID")
    show_cmd.add_argument("--json", action="store_true")
    show_cmd.set_defaults(func=cmd_show)

    add_cmd = sub.add_parser("add", help="create a task")
    add_cmd.add_argument("--project", required=True, help="project title or identifier")
    add_cmd.add_argument("--title", required=True)
    add_cmd.add_argument("--desc", help="description (Markdown)")
    add_cmd.add_argument("--desc-file", help="read the description from a file")
    add_cmd.add_argument("--priority", help="P0..P3")
    add_cmd.add_argument("--label", action="append", default=[])
    add_cmd.add_argument("--due", help="YYYY-MM-DD")
    add_cmd.add_argument("--note", help="first comment to attach")
    add_cmd.add_argument("--json", action="store_true")
    add_cmd.set_defaults(func=cmd_add)

    update_cmd = sub.add_parser("update", help="change fields, labels or attach a comment")
    update_cmd.add_argument("ref")
    update_cmd.add_argument("--title")
    update_cmd.add_argument("--desc")
    update_cmd.add_argument("--due", help="YYYY-MM-DD or 'none'")
    update_cmd.add_argument("--priority")
    update_cmd.add_argument("--done", action="store_true")
    update_cmd.add_argument("--reopen", action="store_true")
    update_cmd.add_argument("--label-add", action="append", default=[])
    update_cmd.add_argument("--label-remove", action="append", default=[])
    update_cmd.add_argument("--note")
    update_cmd.add_argument("--json", action="store_true")
    update_cmd.set_defaults(func=cmd_update)

    done_cmd = sub.add_parser("done", help="mark a task done")
    done_cmd.add_argument("ref")
    done_cmd.add_argument("--note", help="evidence comment to attach")
    done_cmd.set_defaults(func=cmd_done)

    note_cmd = sub.add_parser("note", help="append a comment")
    note_cmd.add_argument("ref")
    note_cmd.add_argument("text")
    note_cmd.set_defaults(func=cmd_note)

    project_cmd = sub.add_parser(
        "project", help="read or update a project's description and documents"
    )
    project_sub = project_cmd.add_subparsers(dest="project_command", required=True)

    project_create = project_sub.add_parser(
        "create", help="create a project and optionally write its information"
    )
    project_create.add_argument("--name", required=True, help="project name")
    project_create.add_argument(
        "--identifier",
        help="short uppercase key prefix (H, WN); task keys use it",
    )
    project_create.add_argument(
        "--kind",
        choices=["general", "software"],
        default="general",
        help="software shows groups as versions",
    )
    for field in ("description",) + PROJECT_DOCUMENTS:
        project_create.add_argument(
            f"--{field}", help=f"{field} Markdown"
        )
        project_create.add_argument(
            f"--{field}-file",
            dest=f"{field}_file",
            help=f"read the {field} from this file",
        )
    project_create.set_defaults(func=cmd_project_create)

    project_show = project_sub.add_parser(
        "show",
        help="print the bodies, lesson list, memo list and task counts",
    )
    project_show.add_argument("ref", help="project identifier, name or substring")
    project_show.add_argument("--json", action="store_true")
    project_show.set_defaults(func=cmd_project_show)

    project_update = project_sub.add_parser(
        "update", help="replace project information (Markdown)"
    )
    project_update.add_argument("ref", help="project identifier, name or substring")
    for field in ("description",) + PROJECT_DOCUMENTS:
        project_update.add_argument(
            f"--{field}", help=f"new {field} Markdown; empty string clears it"
        )
        project_update.add_argument(
            f"--{field}-file",
            dest=f"{field}_file",
            help=f"read the {field} from this file",
        )
    project_update.add_argument("--status", help="active, paused, done or archived")
    project_update.add_argument("--kind", help="general or software")
    project_update.set_defaults(func=cmd_project_update)

    lesson_cmd = sub.add_parser(
        "lesson", help="list, read, add, edit or delete a project's lesson files"
    )
    lesson_sub = lesson_cmd.add_subparsers(dest="lesson_command", required=True)

    lesson_list = lesson_sub.add_parser("list", help="list a project's lessons")
    lesson_list.add_argument("--project", required=True, help="project title or identifier")
    lesson_list.add_argument("--json", action="store_true")
    lesson_list.set_defaults(func=cmd_lesson_list)

    lesson_show = lesson_sub.add_parser("show", help="print one lesson file")
    lesson_show.add_argument("--project", required=True, help="project title or identifier")
    lesson_show.add_argument("ref", help="lesson id, id prefix, slug or title")
    lesson_show.add_argument("--json", action="store_true")
    lesson_show.set_defaults(func=cmd_lesson_show)

    lesson_add = lesson_sub.add_parser("add", help="add a lesson file")
    lesson_add.add_argument("--project", required=True, help="project title or identifier")
    lesson_add.add_argument(
        "--slug", required=True, help="file stem, e.g. 20261215-example"
    )
    lesson_add.add_argument("--title", required=True)
    lesson_add.add_argument("--body", help="Markdown body")
    lesson_add.add_argument("--body-file", help="read the body from this file")
    lesson_add.set_defaults(func=cmd_lesson_add)

    lesson_update = lesson_sub.add_parser("update", help="edit a lesson's title or body")
    lesson_update.add_argument("--project", required=True, help="project title or identifier")
    lesson_update.add_argument("ref", help="lesson id, id prefix, slug or title")
    lesson_update.add_argument("--title")
    lesson_update.add_argument("--body", help="Markdown body")
    lesson_update.add_argument("--body-file", help="read the body from this file")
    lesson_update.set_defaults(func=cmd_lesson_update)

    lesson_delete = lesson_sub.add_parser("delete", help="delete a lesson file")
    lesson_delete.add_argument("--project", required=True, help="project title or identifier")
    lesson_delete.add_argument("ref", help="lesson id, id prefix, slug or title")
    lesson_delete.add_argument(
        "--yes", action="store_true", help="required: lessons have no trash"
    )
    lesson_delete.set_defaults(func=cmd_lesson_delete)

    memo_cmd = sub.add_parser(
        "memo", help="list, read, add, edit or delete a project's memo documents"
    )
    memo_sub = memo_cmd.add_subparsers(dest="memo_command", required=True)

    memo_list = memo_sub.add_parser("list", help="list a project's memos")
    memo_list.add_argument("--project", required=True, help="project title or identifier")
    memo_list.add_argument("--json", action="store_true")
    memo_list.set_defaults(func=cmd_memo_list)

    memo_show = memo_sub.add_parser("show", help="print one memo's body")
    memo_show.add_argument("--project", required=True, help="project title or identifier")
    memo_show.add_argument("ref", help="memo id, unique id prefix, title or substring")
    memo_show.add_argument("--json", action="store_true")
    memo_show.set_defaults(func=cmd_memo_show)

    memo_add = memo_sub.add_parser("add", help="add a memo document")
    memo_add.add_argument("--project", required=True, help="project title or identifier")
    memo_add.add_argument("--title", required=True)
    memo_add.add_argument("--body", help="Markdown body")
    memo_add.add_argument("--body-file", help="read the body from this file")
    memo_add.set_defaults(func=cmd_memo_add)

    memo_update = memo_sub.add_parser("update", help="edit a memo's title or body")
    memo_update.add_argument("--project", required=True, help="project title or identifier")
    memo_update.add_argument("ref", help="memo id, unique id prefix, title or substring")
    memo_update.add_argument("--title")
    memo_update.add_argument("--body", help="Markdown body")
    memo_update.add_argument("--body-file", help="read the body from this file")
    memo_update.set_defaults(func=cmd_memo_update)

    memo_delete = memo_sub.add_parser("delete", help="delete a memo document")
    memo_delete.add_argument("--project", required=True, help="project title or identifier")
    memo_delete.add_argument("ref", help="memo id, unique id prefix, title or substring")
    memo_delete.add_argument(
        "--yes", action="store_true", help="required: memos have no trash"
    )
    memo_delete.set_defaults(func=cmd_memo_delete)

    search_cmd = sub.add_parser("search", help="search titles and notes")
    search_cmd.add_argument("query")
    search_cmd.add_argument("--limit", type=int)
    search_cmd.add_argument("--json", action="store_true")
    search_cmd.set_defaults(func=cmd_list, project=None, open=False, done=False,
                            label=[], priority=None, due_before=None, search=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "search":
        args.search = args.query
    try:
        return args.func(args)
    except TaskError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
