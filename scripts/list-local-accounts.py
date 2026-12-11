#!/usr/bin/env python3
"""List the local system accounts and the account/password pairs in the KeePassXC vault.

Linux does not store plaintext passwords anywhere: /etc/passwd has the account
name and /etc/shadow has a hash (root-only) that this script reports as
"set"/"locked" and never prints. The passwords that actually exist on this
machine live in the KeePassXC vault, so the PASSWORD column of the vault table
is the real list; it is masked unless --show-passwords is given.

Examples:
    scripts/list-local-accounts.py                  # both tables, passwords masked
    scripts/list-local-accounts.py --vault --group 开发
    scripts/list-local-accounts.py --show-passwords --out ~/accounts.tsv

Nothing leaves the machine: the script only runs `keepassxc-cli export` against
the local vault and reads local account files.
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import pwd
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

DEFAULT_DB = Path.home() / "Documents/Mine/KeePass/keepass2.kdbx"
DEFAULT_KEY = Path.home() / "Documents/Mine/KeePass/keepassxc.secret"
MASK = "********"

# Truncation widths are display cells, so CJK titles do not blow up the table.
LIMITS = {"group": 34, "title": 38, "username": 34, "url": 48}


def cell_width(text: str) -> int:
    """Terminal width of a string: East Asian wide characters take two cells."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def truncate(text: str, limit: int) -> str:
    if limit <= 0 or cell_width(text) <= limit:
        return text
    out: list[str] = []
    used = 0
    for ch in text:
        width = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + width > limit - 1:
            break
        out.append(ch)
        used += width
    return "".join(out) + "…"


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


def shadow_status() -> tuple[dict[str, str], bool]:
    """Map account name -> password state. Returns ({}, False) when not readable."""
    try:
        with open("/etc/shadow", "r", encoding="utf-8", errors="replace") as handle:
            entries = {}
            for line in handle:
                parts = line.rstrip("\n").split(":")
                if len(parts) < 2 or not parts[0]:
                    continue
                name, secret = parts[0], parts[1]
                if secret == "":
                    entries[name] = "empty (no password)"
                elif secret[0] in "!*":
                    entries[name] = "locked"
                elif secret.startswith("$"):
                    entries[name] = "set (hashed)"
                else:
                    entries[name] = "unknown"
            return entries, True
    except (PermissionError, FileNotFoundError, OSError):
        return {}, False


def system_rows(include_system: bool) -> list[list[str]]:
    entries, readable = shadow_status()
    rows = []
    for account in pwd.getpwall():
        is_human = account.pw_uid == 0 or (account.pw_uid >= 1000 and account.pw_uid != 65534)
        if not is_human and not include_system:
            continue
        if readable:
            state = entries.get(account.pw_name, "no shadow entry")
        else:
            state = "unknown (needs root)"
        rows.append([account.pw_name, str(account.pw_uid), account.pw_dir, account.pw_shell, state])
    rows.sort(key=lambda row: int(row[1]))
    return rows


def run_vault_export(db: Path, key: Path | None, password_file: Path | None) -> str:
    cli = shutil.which("keepassxc-cli")
    if cli is None:
        raise SystemExit("keepassxc-cli not found on PATH")
    if not db.is_file():
        raise SystemExit(f"vault not found: {db} (set KP_DB or --db)")
    command = [cli, "export", "-q", "-f", "csv"]
    stdin_data = None
    if password_file is not None:
        try:
            stdin_data = password_file.read_text(encoding="utf-8").strip() + "\n"
        except OSError as exc:
            raise SystemExit(f"cannot read password file {password_file}: {exc}")
        if key is not None:
            command += ["-k", str(key)]
    elif key is not None and key.is_file():
        command += ["--no-password", "-k", str(key)]
    else:
        command += ["--no-password"]
    command.append(str(db))
    result = subprocess.run(command, input=stdin_data, capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        detail = result.stderr.strip() or "no error text (a wrong credential exits 1 silently)"
        raise SystemExit(f"cannot open vault {db}: keepassxc-cli rc={result.returncode}: {detail}")
    return result.stdout


def vault_entries(db: Path, key: Path | None, password_file: Path | None) -> tuple[list[dict[str, str]], str]:
    payload = run_vault_export(db, key, password_file)
    rows = [row for row in csv.DictReader(io.StringIO(payload)) if row.get("Group")]
    root = ""
    if rows:
        root = rows[0]["Group"].split("/")[0]
    return rows, root


def group_relative(group: str, root: str) -> str:
    if root and group == root:
        return ""
    if root and group.startswith(root + "/"):
        return group[len(root) + 1 :]
    return group


def vault_rows(entries: list[dict[str, str]], root: str, group_filter: str, show_passwords: bool, full: bool) -> list[list[str]]:
    wanted = group_filter.strip("/") if group_filter else ""
    rows = []
    for entry in entries:
        relative = group_relative(entry["Group"], root)
        if wanted and not (relative == wanted or relative.startswith(wanted + "/")):
            continue
        password = entry.get("Password", "")
        if not show_passwords:
            secret = MASK if password else "-"
        else:
            secret = password
        values = {
            "group": relative or "/",
            "title": entry.get("Title", ""),
            "username": entry.get("Username", ""),
            "url": entry.get("URL", ""),
        }
        if not full:
            values = {name: truncate(value, LIMITS[name]) for name, value in values.items()}
        rows.append([values["group"], values["title"], values["username"], secret, values["url"]])
    rows.sort(key=lambda row: (row[0], row[1]))
    return rows


def write_tsv(path: Path, rows: list[list[str]]) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="", closefd=False) as handle:
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(["kind", "group", "title", "username", "password", "url"])
            writer.writerows(rows)
    finally:
        os.close(fd)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="list-local-accounts.py",
        description="List local system accounts and the accounts/passwords in the KeePassXC vault.",
        epilog="Linux stores no plaintext passwords; the vault is the only place they exist.",
    )
    parser.add_argument("--system", action="store_true", help="show only the local system accounts")
    parser.add_argument("--vault", action="store_true", help="show only the KeePassXC vault entries")
    parser.add_argument("--show-passwords", action="store_true", help="print vault passwords in clear text (masked by default)")
    parser.add_argument("--group", metavar="PREFIX", default="", help="limit vault entries to a group path, e.g. 开发 or 开发/个人开发")
    parser.add_argument("--all-system-users", action="store_true", help="include service accounts (uid < 1000) in the system table")
    parser.add_argument("--full", action="store_true", help="do not truncate long table cells")
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("KP_DB", DEFAULT_DB)), help="vault path (default: KP_DB or %(default)s)")
    parser.add_argument("--key", type=Path, default=None, help="key file (default: KP_KEY or keepassxc.secret beside the vault)")
    parser.add_argument("--password-file", type=Path, default=None, help="file holding the vault master password, if it has one (default: KP_PW_FILE)")
    parser.add_argument("--out", type=Path, default=None, help="write TSV at mode 0600 instead of printing tables")
    args = parser.parse_args()

    show_system = args.system or not (args.system or args.vault)
    show_vault = args.vault or not (args.system or args.vault)
    if args.group and not show_vault:
        parser.error("--group only applies to the vault table; add --vault or drop --system")

    key = args.key
    if key is None:
        env_key = os.environ.get("KP_KEY")
        key = Path(env_key) if env_key else (args.db.parent / "keepassxc.secret")
        if not key.is_file():
            key = DEFAULT_KEY if DEFAULT_KEY.is_file() else None

    password_file = args.password_file
    if password_file is None:
        env_pw = os.environ.get("KP_PW_FILE")
        password_file = Path(env_pw) if env_pw else None

    system_data = system_rows(args.all_system_users) if show_system else []
    entries: list[dict[str, str]] = []
    root = ""
    if show_vault:
        entries, root = vault_entries(args.db, key, password_file)
    vault_data = vault_rows(entries, root, args.group, args.show_passwords, args.full) if show_vault else []

    if args.out is not None:
        rows = [["system", row[2], "", row[0], row[4], ""] for row in system_data]
        rows += [["vault", row[0], row[1], row[2], row[3], row[4]] for row in vault_data]
        write_tsv(args.out, rows)
        print(f"wrote {len(rows)} rows to {args.out} (mode 0600)", file=sys.stderr)
        return 0

    out: list[str] = []
    if show_system:
        out.append(f"Local system accounts: {len(system_data)} (Linux stores no plaintext password, only the state below)")
        out.extend(render_table(["USER", "UID", "HOME", "SHELL", "PASSWORD STATUS"], system_data))
        if not shadow_status()[1]:
            out.append("PASSWORD STATUS is unknown because /etc/shadow is root-only; the hash itself is never printed.")
        if show_vault:
            out.append("")
    if show_vault:
        out.append(f"KeePassXC vault: {len(vault_data)} entries from {str(args.db).replace(str(Path.home()), '~')}")
        out.extend(render_table(["GROUP", "TITLE", "USERNAME", "PASSWORD", "URL"], vault_data))
    print("\n".join(out))
    sys.stdout.flush()

    if show_vault and not args.show_passwords:
        print("\nPasswords masked. Use --show-passwords to print them, or --out FILE to write TSV at mode 0600.", file=sys.stderr)
    elif show_vault and args.show_passwords and sys.stdout.isatty():
        print("Passwords printed in clear text: they are now in the terminal scrollback. Prefer --out FILE.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
