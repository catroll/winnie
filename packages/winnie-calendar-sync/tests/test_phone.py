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
        " all_day INTEGER, timezone TEXT, recurrence TEXT, deleted_at TEXT)"
    )
    connection.commit()
    connection.close()
    return path


def _insert(
    path: Path,
    *,
    title: str,
    starts: str,
    ends: str | None,
    all_day: int = 0,
    recurrence: str = "",
    device_id: str = "dev1",
) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        "INSERT INTO phone_calendar_events"
        " (device_id, calendar_name, title, description, starts_at, ends_at,"
        " all_day, timezone, recurrence)"
        " VALUES (?, 'Phone', ?, '', ?, ?, ?, 'Asia/Shanghai', ?)",
        (device_id, title, starts, ends, all_day, recurrence),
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


def test_a_recurring_phone_event_expands_the_next_two_weeks(tmp_path: Path) -> None:
    monday = date.today() - timedelta(days=date.today().weekday())
    root = tmp_path / "WLB"
    write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
    db = _database(tmp_path / "phone.db")
    old_start = date.today() - timedelta(days=60)
    _insert(
        db,
        title="带图图去知了上课",
        starts=f"{old_start} 07:50:00.000000",
        ends=None,
        recurrence="FREQ=WEEKLY;WKST=MO;BYDAY=MO,TU,WE,TH,FR",
    )

    report = sync_phone(
        db,
        root,
        names=("Phone",),
        since=date.today() - timedelta(days=1),
        until=date.today() + timedelta(days=7),
        state_path=tmp_path / "state.sqlite3",
        apply=True,
    )

    assert report.ok, report.errors
    assert len(report.created) >= 5
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*.md"))
    assert "[手机]" in text
    assert "[15:50~16:50]" in text
    assert "带图图去知了上课" in text


def test_only_the_selected_phone_is_imported(tmp_path: Path) -> None:
    monday = date.today() - timedelta(days=date.today().weekday())
    root = tmp_path / "WLB"
    write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
    db = _database(tmp_path / "phone.db")
    day = monday + timedelta(days=1)
    _insert(db, title="当前手机", starts=f"{day} 01:30:00.000000", ends=f"{day} 02:00:00.000000", device_id="devA")
    _insert(db, title="另一台手机", starts=f"{day} 01:30:00.000000", ends=f"{day} 02:00:00.000000", device_id="devB")

    report = sync_phone(
        db,
        root,
        names=("Phone",),
        since=monday - timedelta(days=1),
        until=monday + timedelta(days=7),
        state_path=tmp_path / "state.sqlite3",
        device_id="devA",
        apply=True,
    )

    assert report.ok, report.errors
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*.md"))
    assert "当前手机" in text
    assert "另一台手机" not in text


class _MirrorStub:
    def __init__(self) -> None:
        self.puts: list[tuple[str, bytes]] = []
        self.deletes: list[str] = []

    def put(self, href: str, data: bytes, **_) -> tuple[int, str]:
        self.puts.append((href, data))
        return 201, "etag"

    def delete(self, href: str, **_) -> None:
        self.deletes.append(href)


class _PimStub:
    def __init__(self) -> None:
        self.events: dict[str, dict] = {}
        self.counter = 0

    def create(self, payload: dict):
        from types import SimpleNamespace

        self.counter += 1
        event_id = f"evt_{self.counter}"
        self.events[event_id] = payload
        return SimpleNamespace(id=event_id)

    def update(self, event_id: str, payload: dict):
        from types import SimpleNamespace

        self.events[event_id] = payload
        return SimpleNamespace(id=event_id)

    def delete(self, event_id: str) -> None:
        self.events.pop(event_id, None)


def test_a_recurring_phone_event_writes_one_series_to_mirror_and_gitpim(tmp_path: Path) -> None:
    monday = date.today() - timedelta(days=date.today().weekday())
    root = tmp_path / "WLB"
    write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
    db = _database(tmp_path / "phone.db")
    old_start = date.today() - timedelta(days=60)
    _insert(
        db,
        title="带图图去知了上课",
        starts=f"{old_start} 07:50:00.000000",
        ends=None,
        recurrence="FREQ=WEEKLY;WKST=MO;BYDAY=MO,TU,WE,TH,FR",
    )
    mirror, pim = _MirrorStub(), _PimStub()
    config = dict(
        names=("Phone",),
        since=date.today() - timedelta(days=1),
        until=date.today() + timedelta(days=7),
        state_path=tmp_path / "state.sqlite3",
        apply=True,
        mirror_client=mirror,
        gitpim_client=pim,
    )

    first = sync_phone(db, root, **config)
    assert first.ok, first.errors
    assert len(mirror.puts) == 1
    assert b"RRULE:FREQ=WEEKLY" in mirror.puts[0][1]
    assert len(pim.events) == 1
    assert next(iter(pim.events.values()))["rrule"].startswith("FREQ=WEEKLY")
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*.md"))
    assert "[系列实例]" in text

    second = sync_phone(db, root, **config)
    assert second.ok, second.errors
    assert len(mirror.puts) == 2  # updated in place, not a second UID
    assert len({href for href, _ in mirror.puts}) == 1
    assert len(pim.events) == 1
