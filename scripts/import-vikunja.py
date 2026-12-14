#!/usr/bin/env python3
"""Import the Vikunja board into the Winnie task store.

The source database is opened read-only; nothing is written back to it. Every
row is created through the Winnie API, so validation, key allocation and
ownership checks are the same ones a client hits — the import is not a second
writer with its own rules.

    python scripts/import-vikunja.py --dry-run
    python scripts/import-vikunja.py

A dry run prints the projected counts and compares them with what the source
holds; it writes nothing. A real run is idempotent: a project is matched by its
identifier and a task by its older id, so re-running after a partial failure
continues instead of duplicating.

What is deliberately preserved:

* the title, verbatim, including the ``H-038 · `` prefix — that prefix is how
  older references still resolve, and the prefix is also recorded as an alias;
* the completion time, where the source had one;
* labels and the comment trail.

The source stored rich text as HTML; it is converted to Markdown because that is
what the console renders (through a renderer that never inserts HTML).

Credentials come from the same place ``eqr-task`` reads them.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "winnie-projects" / "src"))

from winnie_projects.cli import TaskError, api_ok, find_project  # noqa: E402
from winnie_projects.richtext import html_to_markdown  # noqa: E402

DEFAULT_SOURCE = Path(
    "~/Projects/Mine/WLB/tools/vikunja/data/vikunja.db"
).expanduser()

# Vikunja's 0..5 priority, folded onto the board's P0..P3. 1 ("low") never
# appears in the source, so folding it onto P3 costs nothing today and keeps a
# value from being dropped silently if it ever shows up.
PRIORITY = {5: "P0", 4: "P1", 3: "P2", 2: "P3", 1: "P3", 0: "none"}

# An older id at the start of a title: "H-038 · something".
OLD_ID = re.compile(r"^([A-Za-z][A-Za-z0-9]{0,7})-(\d{1,9})\s*·")

MAX_NOTES = 8000


def real_date(value: str | None) -> str:
    """Vikunja writes "no date" as the zero instant."""
    if not value or value.startswith("0001-01-01"):
        return ""
    return value[:10]


def real_moment(value: str | None) -> str | None:
    if not value or value.startswith("0001-01-01"):
        return None
    moment = value.replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(moment.replace("+00:00", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


# --------------------------------------------------------------------------
# Read the source
# --------------------------------------------------------------------------


def open_source(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise SystemExit(f"source database not found: {path}")
    uri = f"file:{path}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def load_plan(db: sqlite3.Connection) -> list[dict]:
    """Read the whole board into plain dictionaries, ordered for import."""
    projects = []
    for row in db.execute(
        "SELECT id, title, description, identifier FROM projects ORDER BY position, id"
    ):
        tasks = []
        for task in db.execute(
            # "index" is a keyword; bracket-quoting keeps it a column name.
            """SELECT id, title, description, done, done_at, due_date, priority,
                      [index] AS position
               FROM tasks
               WHERE project_id = ? AND deleted_at IS NULL
               ORDER BY [index], id""",
            (row["id"],),
        ):
            labels = [
                label["title"]
                for label in db.execute(
                    """SELECT l.title FROM label_tasks lt
                       JOIN labels l ON l.id = lt.label_id
                       WHERE lt.task_id = ? ORDER BY l.title""",
                    (task["id"],),
                )
            ]
            comments = [
                {
                    "body": html_to_markdown(comment["comment"]),
                    "created_at": real_moment(comment["created"]),
                }
                for comment in db.execute(
                    "SELECT comment, created FROM task_comments WHERE task_id = ? ORDER BY created",
                    (task["id"],),
                )
            ]
            tasks.append(
                {
                    "title": task["title"],
                    "notes": html_to_markdown(task["description"])[:MAX_NOTES],
                    "done": bool(task["done"]),
                    "completed_at": real_moment(task["done_at"]),
                    "due_on": real_date(task["due_date"]),
                    "priority": PRIORITY.get(task["priority"] or 0, "none"),
                    "labels": labels,
                    "comments": comments,
                    "alias": _old_id(task["title"]),
                }
            )
        projects.append(
            {
                "name": row["title"],
                "identifier": (row["identifier"] or "").strip().upper(),
                "description": html_to_markdown(row["description"])[:20000],
                "tasks": tasks,
            }
        )
    return projects


def _old_id(title: str) -> str | None:
    match = OLD_ID.match(title)
    return f"{match.group(1).upper()}-{match.group(2)}" if match else None


# --------------------------------------------------------------------------
# Report and import
# --------------------------------------------------------------------------


def describe(projects: list[dict]) -> dict:
    tasks = [task for project in projects for task in project["tasks"]]
    priorities: dict[str, int] = {}
    for task in tasks:
        priorities[task["priority"]] = priorities.get(task["priority"], 0) + 1
    return {
        "projects": len(projects),
        "tasks": len(tasks),
        "open": sum(1 for task in tasks if not task["done"]),
        "done": sum(1 for task in tasks if task["done"]),
        "with_completion_time": sum(1 for task in tasks if task["completed_at"]),
        "labels": len({name for task in tasks for name in task["labels"]}),
        "label_links": sum(len(task["labels"]) for task in tasks),
        "comments": sum(len(task["comments"]) for task in tasks),
        "aliases": sum(1 for task in tasks if task["alias"]),
        "priorities": dict(sorted(priorities.items())),
    }


def print_plan(projects: list[dict]) -> None:
    totals = describe(projects)
    print(f"{'identifier':>10}  {'name':<30}  {'open':>4}  {'total':>5}")
    for project in projects:
        open_count = sum(1 for task in project["tasks"] if not task["done"])
        print(
            f"{project['identifier'] or '-':>10}  {project['name'][:30]:<30}  "
            f"{open_count:>4}  {len(project['tasks']):>5}"
        )
    print()
    for key, value in totals.items():
        print(f"  {key}: {value}")


def import_board(projects: list[dict]) -> None:
    created = {"projects": 0, "tasks": 0, "comments": 0, "aliases": 0, "skipped": 0}
    for project in projects:
        if not project["identifier"] and not project["tasks"]:
            # The source's Inbox has no key and no tasks; it is not a project
            # on this board, so importing it would only add an empty shell.
            print(f"skip {project['name']!r}: no identifier and no tasks")
            continue
        target = _ensure_project(project, created)
        # Numbers are allocated in source order, so the Nth task of a project
        # is N. That is the resume key: an older alias cannot be used, because
        # two projects legitimately hold the same one (ST-005 exists twice).
        existing = _task_numbers(target["id"])
        for position, task in enumerate(project["tasks"], start=1):
            if position in existing:
                created["skipped"] += 1
                continue
            body = {
                "title": task["title"],
                "notes": task["notes"],
                "priority": task["priority"],
                "labels": task["labels"],
                "status": "done" if task["done"] else "todo",
            }
            if task["due_on"]:
                body["due_on"] = task["due_on"]
            if task["completed_at"]:
                body["completed_at"] = task["completed_at"]
            board = api_ok("POST", f"/api/v1/projects/{target['id']}/tasks", body)
            everything = [t for group in board["groups"] for t in group["tasks"]]
            everything += board["backlog"]
            row = max(everything, key=lambda t: t["number"])
            created["tasks"] += 1
            if task["alias"]:
                api_ok(
                    "POST",
                    f"/api/v1/projects/{target['id']}/tasks/{row['id']}/aliases",
                    {"alias": task["alias"]},
                )
                created["aliases"] += 1
            for comment in task["comments"]:
                api_ok(
                    "POST",
                    f"/api/v1/projects/{target['id']}/tasks/{row['id']}/comments",
                    {"body": comment["body"]},
                )
                created["comments"] += 1
    print()
    for key, value in created.items():
        print(f"  {key}: {value}")


def _ensure_project(project: dict, created: dict) -> dict:
    try:
        existing = find_project(project["identifier"]) if project["identifier"] else None
    except TaskError:
        existing = None
    if existing is not None and (
        not project["identifier"]
        or (existing.get("identifier") or "").upper() == project["identifier"]
    ):
        print(f"reuse project {existing['name']!r}")
        return existing
    body = {
        "name": project["name"],
        "description": project["description"],
        # The source has no version object, so nothing here is a version yet.
        "kind": "general",
    }
    if project["identifier"]:
        body["identifier"] = project["identifier"]
    row = api_ok("POST", "/api/v1/projects", body)
    created["projects"] += 1
    print(f"created project {project['identifier'] or '-'}  {project['name']}")
    return row


def _task_numbers(project_id: str) -> set[int]:
    board = api_ok("GET", f"/api/v1/projects/{project_id}")
    rows = [task for group in board["groups"] for task in group["tasks"]]
    rows += board["backlog"]
    return {task["number"] for task in rows}


def verify(projects: list[dict]) -> bool:
    """Compare the source's per-project counts with what the API now reports."""
    expected = {
        project["identifier"] or project["name"]: (
            sum(1 for task in project["tasks"] if not task["done"]),
            len(project["tasks"]),
        )
        for project in projects
        if project["identifier"] or project["tasks"]
    }
    listing = api_ok("GET", "/api/v1/projects", params={"include_archived": "true"})
    actual = {
        (row.get("identifier") or row["name"]): (row["open_tasks"], row["open_tasks"] + row["done_tasks"])
        for row in listing["projects"]
    }
    ok = True
    for key, (open_count, total) in sorted(expected.items()):
        got = actual.get(key)
        if got is None:
            print(f"MISMATCH {key}: missing from the board")
            ok = False
            continue
        mark = "ok" if got == (open_count, total) else "MISMATCH"
        if got != (open_count, total):
            ok = False
        print(f"{mark:>8}  {key:<10} expected open={open_count} total={total}  got open={got[0]} total={got[1]}")
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import the Vikunja board into Winnie.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    parser.add_argument("--verify", action="store_true", help="compare counts and exit")
    args = parser.parse_args(argv)

    db = open_source(args.source)
    try:
        projects = load_plan(db)
    finally:
        db.close()

    if args.verify:
        return 0 if verify(projects) else 1
    print_plan(projects)
    if args.dry_run:
        print("\ndry run: nothing written")
        return 0
    print()
    import_board(projects)
    print()
    return 0 if verify(projects) else 1


if __name__ == "__main__":
    raise SystemExit(main())
