"""The small state database and the local audit files.

``links`` remembers the payload both sides last agreed on, which is what makes
a three-way comparison possible. It is not authoritative content: deleting it
turns the next run into a first-time pairing, not into data loss.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from .canonical import Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
    uid TEXT PRIMARY KEY,
    href TEXT NOT NULL,
    etag TEXT NOT NULL DEFAULT '',
    base TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class State:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory).expanduser()
        self.directory.mkdir(parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        self.path = self.directory / "state.sqlite3"
        self._db = sqlite3.connect(self.path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        self._db.commit()
        self._owner_only()

    def close(self) -> None:
        self._db.close()
        self._owner_only()

    def _owner_only(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            path = Path(f"{self.path}{suffix}")
            if path.exists():
                os.chmod(path, 0o600)

    def __enter__(self) -> "State":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ links

    def links(self) -> dict[str, dict[str, str]]:
        rows = self._db.execute("SELECT uid, href, etag, base, updated_at FROM links").fetchall()
        return {
            uid: {"href": href, "etag": etag, "base": base, "updated_at": updated_at}
            for uid, href, etag, base, updated_at in rows
        }

    def save(self, uid: str, *, href: str, etag: str, base: Item) -> None:
        self._db.execute(
            "INSERT INTO links(uid, href, etag, base, updated_at) VALUES(?, ?, ?, ?, ?) "
            "ON CONFLICT(uid) DO UPDATE SET href=excluded.href, etag=excluded.etag, "
            "base=excluded.base, updated_at=excluded.updated_at",
            (uid, href, etag, json.dumps(base.to_dict(), ensure_ascii=False, sort_keys=True), _now()),
        )
        self._db.commit()

    def delete(self, uid: str) -> None:
        self._db.execute("DELETE FROM links WHERE uid=?", (uid,))
        self._db.commit()

    # ------------------------------------------------------------------- meta

    def set_meta(self, key: str, value: object) -> None:
        self._db.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        self._db.commit()

    def get_meta(self, key: str) -> object | None:
        row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            return None

    # ------------------------------------------------------------------- audit

    def conflict(self, *, uid: str, field: str, base: object, local: object, remote: object, winner: str) -> None:
        directory = self.directory / "conflicts"
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        path = directory / f"{date.today():%Y-%m-%d}.jsonl"
        record = {
            "at": _now(),
            "uid": uid,
            "field": field,
            "base": base,
            "markdown": local,
            "calendar": remote,
            "winner": winner,
        }
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        os.chmod(path, 0o600)

    def trash(self, *, uid: str, lines: tuple[str, ...] | list[str]) -> Path:
        directory = self.directory / "trash" / f"{date.today():%Y-%m-%d}"
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        path = directory / f"{uid}.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
        return path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
