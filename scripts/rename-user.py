#!/usr/bin/env python3
"""Rename one Winnie account in place, keeping every row that references it.

All per-user tables reference ``users.id`` (a UUID), so renaming the row moves
the whole account: sessions, mail, meetings, phone data, projects, tasks and
push records follow automatically. The script is idempotent and refuses to
overwrite an existing target account.

Usage:
    scripts/rename-user.py --db data/winnie.db --from cleanup --to admin --dry-run
    scripts/rename-user.py --db data/winnie.db --from cleanup --to admin --apply
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

USER_ID_COLUMNS = {
    "auth_sessions",
    "mail_folders",
    "mail_messages",
    "meetings",
    "phone_calendar_events",
    "phone_calls",
    "phone_commands",
    "phone_contacts",
    "phone_devices",
    "phone_messages",
    "phone_signals",
    "proactive_items",
    "project_groups",
    "project_tasks",
    "projects",
    "push_notifications",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, help="path to winnie.db")
    parser.add_argument("--from", dest="old", required=True, help="current username")
    parser.add_argument("--to", dest="new", required=True, help="new username")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="report only")
    mode.add_argument("--apply", action="store_true", help="write the change")
    return parser.parse_args()


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def user_row(conn: sqlite3.Connection, username: str):
    return conn.execute(
        "SELECT id, username, role, is_active FROM users WHERE username = ?",
        (username,),
    ).fetchone()


def references(conn: sqlite3.Connection, user_id: str) -> list[tuple[str, int]]:
    counts: list[tuple[str, int]] = []
    tables = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
    ]
    for table in tables:
        if table not in USER_ID_COLUMNS:
            continue
        if "user_id" not in table_columns(conn, table):
            continue
        count = conn.execute(
            f'SELECT COUNT(*) FROM "{table}" WHERE user_id = ?', (user_id,)
        ).fetchone()[0]
        if count:
            counts.append((table, count))
    return counts


def main() -> int:
    args = parse_args()
    db = Path(args.db)
    if not db.is_file():
        print(f"error: database not found: {db}", file=sys.stderr)
        return 2

    conn = sqlite3.connect(db)
    try:
        source = user_row(conn, args.old)
        target = user_row(conn, args.new)
        if source is None:
            if target is not None:
                print(f"no-op: {args.old} is already renamed to {args.new}")
                return 0
            print(f"error: no user named {args.old!r}", file=sys.stderr)
            return 1
        if target is not None:
            print(
                f"error: target {args.new!r} already exists (id={target[0]}); "
                "refusing to merge two accounts",
                file=sys.stderr,
            )
            return 1

        counts = references(conn, source[0])
        total = sum(count for _, count in counts)
        print(f"source: {source[1]} (id={source[0]}, role={source[2]}, active={source[3]})")
        print(f"target: {args.new}")
        print(f"related rows: {total}")
        for table, count in counts:
            print(f"  {table}: {count}")
        print("what moves: the users row plus every row above (all keyed by users.id)")

        if args.dry_run:
            print("dry-run: nothing written")
            return 0

        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE users SET username = ? WHERE id = ?", (args.new, source[0]))
        conn.commit()
        print(f"renamed {args.old} -> {args.new}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
