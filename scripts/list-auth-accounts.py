#!/usr/bin/env python3
"""List the accounts of the two auth systems on this host: tinyauth and Winnie.

tinyauth keeps its accounts in a users file (bcrypt hashes, optional TOTP
seed); Winnie keeps them in the SQLite database behind the API. Neither stores
a recoverable password, so the tables say whether a password and a second
factor are set and never print the hash or the seed.

Read-only: the users file is only read, and SQLite is opened with mode=ro.

Examples:
    scripts/list-auth-accounts.py
    scripts/list-auth-accounts.py --tinyauth-users /etc/tinyauth/users.txt
    scripts/list-auth-accounts.py --winnie-db data/winnie.db
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TINYAUTH_USERS = Path("/etc/tinyauth/users.txt")
DEFAULT_WINNIE_DB = REPO_ROOT / "data" / "winnie.db"


def cell_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - cell_width(text))


def render_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    widths = [cell_width(h) for h in headers]
    for row in rows:
        for i, value in enumerate(row):
            widths[i] = max(widths[i], cell_width(value))
    lines = ["  ".join(pad(h, widths[i]) for i, h in enumerate(headers)).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))).rstrip())
    for row in rows:
        lines.append("  ".join(pad(v, widths[i]) for i, v in enumerate(row)).rstrip())
    return lines


def tinyauth_rows(path: Path) -> tuple[list[list[str]], str | None]:
    """Parse `user:bcrypt-hash[:totp-seed]` lines. Returns (rows, error)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [], f"not found: {path} (set --tinyauth-users or TINYAUTH_USERS_FILE)"
    except PermissionError:
        hint = " (root:catroll 0640; the catroll group can read it)" if path == DEFAULT_TINYAUTH_USERS else ""
        return [], f"permission denied: {path}{hint}"
    except OSError as exc:
        return [], f"cannot read {path}: {exc}"

    rows = []
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split(":")
        if len(fields) < 2 or not fields[0]:
            return [], f"{path}:{number}: expected user:hash[:totp], got {len(fields)} field(s)"
        name, secret = fields[0], fields[1]
        totp = fields[2] if len(fields) > 2 else ""
        if not secret:
            password = "-"
        elif secret.startswith("$2"):
            password = "bcrypt"
        else:
            password = "set (not bcrypt)"
        rows.append([name, password, "yes" if totp else "-"])
    rows.sort(key=lambda row: row[0].lower())
    return rows, None


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open the database read-only so a listing call cannot create or mutate it."""
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def winnie_rows(path: Path) -> tuple[list[list[str]], str | None]:
    if not path.is_file():
        return [], f"not found: {path} (set --winnie-db or WINNIE_DB)"
    try:
        connection = open_readonly(path)
    except sqlite3.Error as exc:
        return [], f"cannot open {path}: {exc}"
    try:
        sessions = {
            row[0]: (row[1], row[2])
            for row in connection.execute(
                "SELECT user_id, COUNT(*), MAX(expires_at) FROM auth_sessions GROUP BY user_id"
            )
        }
        tokens = {
            row[0]: row[1]
            for row in connection.execute(
                "SELECT user_id, COUNT(*) FROM auth_tokens GROUP BY user_id"
            )
        }
        rows = []
        for user_id, username, display_name, is_active, role, created_at in connection.execute(
            "SELECT id, username, display_name, is_active, role, created_at FROM users ORDER BY username"
        ):
            count, latest = sessions.get(user_id, (0, None))
            rows.append(
                [
                    username,
                    display_name or "-",
                    "yes" if is_active else "no",
                    role,
                    str(created_at)[:10],
                    str(count),
                    str(latest)[:16] if latest else "-",
                    str(tokens.get(user_id, 0)),
                ]
            )
        return rows, None
    except sqlite3.Error as exc:
        return [], f"cannot read {path}: {exc}"
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="list-auth-accounts.py",
        description="List the tinyauth accounts and the Winnie accounts on this host.",
    )
    parser.add_argument(
        "--tinyauth-users",
        type=Path,
        default=Path(os.environ.get("TINYAUTH_USERS_FILE", DEFAULT_TINYAUTH_USERS)),
        help="tinyauth users file (default: TINYAUTH_USERS_FILE or %(default)s)",
    )
    parser.add_argument(
        "--winnie-db",
        type=Path,
        default=Path(os.environ.get("WINNIE_DB", DEFAULT_WINNIE_DB)),
        help="Winnie SQLite database (default: WINNIE_DB or %(default)s)",
    )
    args = parser.parse_args()

    failures = 0
    tinyauth, error = tinyauth_rows(args.tinyauth_users)
    if error:
        print(f"tinyauth accounts: {error}", file=sys.stderr)
        failures += 1
    else:
        print(f"tinyauth accounts ({args.tinyauth_users}): {len(tinyauth)}")
        print("\n".join(render_table(["USERNAME", "PASSWORD", "TOTP"], tinyauth)))
        print()

    winnie, error = winnie_rows(args.winnie_db)
    if error:
        print(f"Winnie accounts: {error}", file=sys.stderr)
        failures += 1
    else:
        print(f"Winnie accounts ({args.winnie_db}): {len(winnie)}")
        print(
            "\n".join(
                render_table(
                    [
                        "USERNAME",
                        "DISPLAY",
                        "ACTIVE",
                        "ROLE",
                        "CREATED",
                        "SESSIONS",
                        "LAST SESSION EXPIRES",
                        "TOKENS",
                    ],
                    winnie,
                )
            )
        )

    print(
        "\nPasswords are stored as bcrypt hashes in both systems; "
        "a recoverable password does not exist.",
        file=sys.stderr,
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
