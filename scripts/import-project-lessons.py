#!/usr/bin/env python3
"""Restore the full project-lesson files from the `.agents` history.

The board used to keep each project's lessons as one Markdown body of one-line
triggers. The migration to `project_lessons` created one row per trigger and
kept the trigger as a placeholder body. The full text of the 82 lessons that
were moved out of `~/.agents/lessons` is still in that repository's history, so
this script reads each file from the chosen revision and writes it back to the
matching row.

It is idempotent: run it again after editing a lesson file in history, or after
a migration, and it rewrites the same rows. A row whose slug has no file in the
history is left alone (its trigger stays as the body) and reported.

    WINNIE_CONFIG=... python3 scripts/import-project-lessons.py
    python3 scripts/import-project-lessons.py --dry-run
    python3 scripts/import-project-lessons.py --project WN --revision aa23fb9

The token is read from WINNIE_TASK_TOKEN, WINNIE_TASK_TOKEN_FILE, or
~/.config/winnie/eqr-task.token; it is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_TOKEN_FILE = Path("~/.config/winnie/eqr-task.token")
DEFAULT_AGENTS_ROOT = Path("~/.agents")
DEFAULT_REVISION = "aa23fb9"


def token() -> str:
    value = os.environ.get("WINNIE_TASK_TOKEN", "").strip()
    if value:
        return value
    raw = os.environ.get("WINNIE_TASK_TOKEN_FILE")
    path = Path(raw).expanduser() if raw else DEFAULT_TOKEN_FILE.expanduser()
    try:
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise SystemExit(f"no token: set WINNIE_TASK_TOKEN or create {path}") from exc
    if not value:
        raise SystemExit(f"token file is empty: {path}")
    return value


def api(method: str, base: str, auth: str, path: str, body: dict | None = None):
    data = None
    headers = {"Authorization": f"Bearer {auth}", "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, method=method)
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
        raise SystemExit(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc


def lesson_file(agents_root: Path, revision: str, slug: str) -> str | None:
    """The file at ``<revision>:lessons/<slug>.md``, or None if absent."""
    path = f"{revision}:lessons/{slug}.md"
    result = subprocess.run(
        ["git", "-C", str(agents_root), "show", path],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout


def title_of(body: str, fallback: str) -> str:
    for line in body.splitlines():
        text = line.strip()
        if text.startswith("# "):
            return text[2:].strip()[:200] or fallback
    for line in body.splitlines():
        text = line.strip()
        if text:
            return text[:200]
    return fallback


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agents-root", default=str(DEFAULT_AGENTS_ROOT))
    parser.add_argument("--revision", default=DEFAULT_REVISION)
    parser.add_argument("--base-url", default=os.environ.get("WINNIE_TASK_URL", DEFAULT_BASE_URL))
    parser.add_argument("--project", help="one project identifier/name/substring")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/")
    auth = token()
    agents_root = Path(args.agents_root).expanduser()
    if not (agents_root / ".git").exists():
        raise SystemExit(f"not a git repository: {agents_root}")

    status, listing = api(
        "GET", base, auth, "/api/v1/projects?include_archived=true"
    )
    projects = listing["projects"]
    if args.project:
        wanted = args.project.casefold()
        projects = [
            row
            for row in projects
            if wanted
            in {
                (row.get("identifier") or "").casefold(),
                row["name"].casefold(),
            }
            or wanted in row["name"].casefold()
        ]
        if not projects:
            raise SystemExit(f"no project matches {args.project!r}")

    updated = missing = unchanged = 0
    for project in projects:
        _, rows = api(
            "GET", base, auth, f"/api/v1/projects/{project['id']}/lessons"
        )
        for row in rows:
            body = lesson_file(agents_root, args.revision, row["slug"])
            if body is None:
                missing += 1
                print(f"missing {row['slug']}.md  ({project['name']})")
                continue
            title = title_of(body, row["title"])
            if args.dry_run:
                print(f"would update {row['slug']}.md  {title}")
                updated += 1
                continue
            _, changed = api(
                "PATCH",
                base,
                auth,
                f"/api/v1/projects/{project['id']}/lessons/{row['id']}",
                {"title": title, "body": body},
            )
            if changed and changed.get("body") == body.strip():
                updated += 1
                print(f"updated {row['slug']}.md  {title}")
            else:
                unchanged += 1
                print(f"no change {row['slug']}.md")

    print(
        f"\n{updated} updated, {missing} without a source file, "
        f"{unchanged} unchanged"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
