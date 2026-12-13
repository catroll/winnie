"""One-way import of the phone-local calendar snapshot."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

from winnie_calendar_sync.phone_sync import sync_phone

from .conftest import write_week


def _database(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE phone_calendar_events ("
        " id TEXT, device_id TEXT, external_id TEXT, calendar_name TEXT,"
        " title TEXT, description TEXT, starts_at TEXT, ends_at TEXT,"
        " all_day INTEGER, timezone TEXT, deleted_at TEXT)"
    )
    connection.commit()
    connection.close()
    return path


def _insert(path: Path, *, title: str, starts: str, ends: str, all_day: int = 0) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO phone_calendar_events"
        " (calendar_name, title, description, starts_at, ends_at, all_day, timezone)"
        " VALUES ('Phone', ?, '', ?, ?, ?, 'Asia/Shanghai')",
        (title, starts, ends, all_day),
    )
    connection.commit()
    connection.close()


def test_phone_events_become_tagged_lines_and_follow_edits(tmp_path: Path) -> None:
    monday = date.today() - timedelta(days=date.today().weekday())
    root = tmp_path / "WLB"
    write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
    db = _database(tmp_path / "phone.db")
    day = monday + timedelta(days=2)
    _insert(
        db,
        title="东院带琪琪看牙齿",
        starts=f"{day} 01:30:00.000000",
        ends=f"{day} 02:00:00.000000",
    )
    _insert(
        db,
        title="留下的事件",
        starts=f"{day + timedelta(days=1)} 01:30:00.000000",
        ends=f"{day + timedelta(days=1)} 02:00:00.000000",
    )
    config = dict(
        names=("Phone",),
        since=monday - timedelta(days=1),
        until=monday + timedelta(days=7),
        state_path=tmp_path / "state.sqlite3",
        apply=True,
    )

    report = sync_phone(db, root, **config)
    assert report.ok, report.errors
    assert len(report.created) == 2
    path = next((root / "work").rglob("*.md"))
    text = path.read_text(encoding="utf-8")
    assert "[手机]" in text and "东院带琪琪看牙齿" in text
    assert "[09:30~10:00]" in text  # 01:30 UTC -> 09:30 Asia/Shanghai

    again = sync_phone(db, root, **config)
    assert again.created == [] and again.updated == []

    connection = sqlite3.connect(db)
    connection.execute(
        "UPDATE phone_calendar_events SET title = '改名后'"
        " WHERE title = '东院带琪琪看牙齿'"
    )
    connection.commit()
    connection.close()
    changed = sync_phone(db, root, **config)
    assert changed.updated
    assert "改名后" in path.read_text(encoding="utf-8")

    connection = sqlite3.connect(db)
    connection.execute("DELETE FROM phone_calendar_events WHERE title = '改名后'")
    connection.commit()
    connection.close()
    removed = sync_phone(db, root, **config)
    assert removed.deleted
    assert "改名后" not in path.read_text(encoding="utf-8")
    assert "留下的事件" in path.read_text(encoding="utf-8")
