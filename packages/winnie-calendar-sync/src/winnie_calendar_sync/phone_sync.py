"""One-way import of a phone-local calendar into the week files.

The Huawei "Phone" calendar is not a CalDAV collection, so DAVx5 cannot publish
it. The Winnie Android app already uploads it to `phone_calendar_events`; this
module reads that snapshot and writes `[手机]` lines. The snapshot stores
timed values in UTC (the all-day date is already a date); the importer converts
them to the row timezone before writing the week file. Those lines are excluded
from `WLB 计划` and published to the separate `手机镜像` collection instead, so
the phone keeps one copy while Ubuntu and GitPIM see it.
"""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from winnie_schedule import editor
from winnie_schedule.lock import tree_lock
from winnie_schedule.parser import parse_file

from .canonical import add_minutes
from .weeks import ensure_week

PHONE_TAG = "手机"


@dataclass(frozen=True)
class PhoneEvent:
    signature: str
    uid: str
    title: str
    note: str
    on: date
    start: str | None
    end: str | None
    all_day: bool


def _signature(calendar: str, starts: datetime, ends: datetime | None, all_day: bool) -> str:
    raw = f"{calendar}|{starts.isoformat()}|{ends.isoformat() if ends else ''}|{all_day}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _local(value: datetime, zone_name: str, default_zone: str) -> datetime:
    """The phone snapshot stores UTC; the week file needs local wall time."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt_timezone.utc)
    try:
        zone = ZoneInfo(zone_name or default_zone)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo(default_zone)
    return value.astimezone(zone)


def load_phone_events(
    db_path: Path,
    *,
    names: tuple[str, ...],
    since: date,
    until: date,
    timezone: str = "Asia/Shanghai",
) -> list[PhoneEvent]:
    if not db_path.is_file() or not names:
        return []
    placeholders = ",".join("?" for _ in names)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            f"SELECT calendar_name, title, description, starts_at, ends_at, all_day, timezone"
            f" FROM phone_calendar_events"
            f" WHERE deleted_at IS NULL AND calendar_name IN ({placeholders})"
            f" AND date(starts_at) BETWEEN ? AND ?",
            (*names, since.isoformat(), until.isoformat()),
        ).fetchall()
    finally:
        connection.close()
    seen: set[str] = set()
    events: list[PhoneEvent] = []
    for row in rows:
        try:
            starts = _local(
                datetime.fromisoformat(str(row["starts_at"])),
                str(row["timezone"] or ""),
                timezone,
            )
            ends = (
                _local(
                    datetime.fromisoformat(str(row["ends_at"])),
                    str(row["timezone"] or ""),
                    timezone,
                )
                if row["ends_at"]
                else None
            )
        except ValueError:
            continue
        all_day = bool(row["all_day"])
        signature = _signature(str(row["calendar_name"]), starts, ends, all_day)
        if signature in seen:
            continue
        seen.add(signature)
        start = None if all_day else f"{starts:%H:%M}"
        end = None if all_day else (f"{ends:%H:%M}" if ends else None)
        events.append(
            PhoneEvent(
                signature=signature,
                uid="",
                title=str(row["title"] or "").strip() or "未命名日程",
                note=str(row["description"] or "").strip(),
                on=starts.date(),
                start=start,
                end=end,
                all_day=all_day,
            )
        )
    events.sort(key=lambda item: (item.on, item.start or ""))
    return events


class PhoneState:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS links ("
            " signature TEXT PRIMARY KEY, uid TEXT NOT NULL, on_date TEXT NOT NULL,"
            " title TEXT NOT NULL)"
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def rows(self) -> dict[str, sqlite3.Row]:
        return {
            str(row["signature"]): row
            for row in self.connection.execute("SELECT * FROM links")
        }

    def save(self, signature: str, uid: str, on: date, title: str) -> None:
        self.connection.execute(
            "INSERT INTO links (signature, uid, on_date, title) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(signature) DO UPDATE SET uid = excluded.uid,"
            " on_date = excluded.on_date, title = excluded.title",
            (signature, uid, on.isoformat(), title),
        )
        self.connection.commit()

    def delete(self, signature: str) -> None:
        self.connection.execute("DELETE FROM links WHERE signature = ?", (signature,))
        self.connection.commit()


@dataclass
class PhoneReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "created": self.created,
            "updated": self.updated,
            "deleted": self.deleted,
            "held": self.held,
            "skipped": self.skipped,
            "errors": self.errors,
            "actions": self.actions,
            "ok": self.ok,
        }


def _find(week, uid: str):
    for event in week.all_events():
        if event.uid == uid:
            return event
    return None


def sync_phone(
    db_path: Path,
    root: Path,
    *,
    names: tuple[str, ...] = ("Phone",),
    since: date,
    until: date,
    state_path: Path,
    timezone: str = "Asia/Shanghai",
    apply: bool = False,
    max_deletions: int = 3,
    max_fraction: float = 0.2,
) -> PhoneReport:
    report = PhoneReport()
    events = load_phone_events(
        db_path, names=names, since=since, until=until, timezone=timezone
    )
    with tree_lock(root):
        state = PhoneState(state_path)
        try:
            previous = state.rows()
            current = {event.signature for event in events}
            for event in events:
                row = previous.get(event.signature)
                if row is None:
                    uid = str(uuid.uuid4())
                    event = PhoneEvent(**{**event.__dict__, "uid": uid})
                    report.actions.append(
                        {"action": "phone-create", "uid": uid, "summary": event.title}
                    )
                    if apply:
                        week = parse_file(ensure_week(root, event.on))
                        result = editor.add_event(
                            week,
                            text=event.title,
                            day=event.on,
                            start=event.start or "",
                            end=event.end,
                            tags=(PHONE_TAG,),
                            uid=uid,
                        )
                        if event.note and result.event is not None:
                            editor.set_event_note(result.week, result.event.id, event.note)
                        state.save(event.signature, uid, event.on, event.title)
                    report.created.append(uid)
                    continue
                uid = str(row["uid"])
                on = date.fromisoformat(str(row["on_date"]))
                week_path = ensure_week(root, on)
                week = parse_file(week_path)
                target = _find(week, uid)
                if target is None:
                    report.errors.append(f"{uid}: the week line disappeared")
                    continue
                end = event.end or (
                    add_minutes(event.start, 30) if event.start else None
                )
                changed = (
                    target.text != event.title
                    or (target.start or None) != event.start
                    or (target.end or None) != end
                    or target.note != event.note
                )
                if not changed:
                    continue
                report.actions.append(
                    {"action": "phone-update", "uid": uid, "summary": event.title}
                )
                if apply:
                    editor.update_event(
                        week,
                        target.id,
                        text=event.title,
                        start=event.start or "",
                        end=end,
                        note_replace=event.note,
                        tags_add=(PHONE_TAG,),
                        uid=uid,
                    )
                    state.save(event.signature, uid, event.on, event.title)
                report.updated.append(uid)

            stale = [signature for signature in previous if signature not in current]
            guarded = bool(stale) and (
                not events
                or len(stale) > max_deletions
                or (len(previous) >= 10 and len(stale) / len(previous) > max_fraction)
            )
            if guarded and stale:
                report.held = stale
                report.errors.append(
                    f"deletion guard: {len(stale)} of {len(previous)} phone events; "
                    "nothing was deleted"
                )
            else:
                for signature in stale:
                    row = previous[signature]
                    uid = str(row["uid"])
                    on = date.fromisoformat(str(row["on_date"]))
                    week = parse_file(ensure_week(root, on))
                    target = _find(week, uid)
                    report.actions.append(
                        {"action": "phone-delete", "uid": uid, "summary": row["title"]}
                    )
                    if apply and target is not None:
                        editor.delete_event(week, target.id)
                        state.delete(signature)
                    report.deleted.append(uid)
        finally:
            state.close()
    return report


__all__ = [
    "PHONE_TAG",
    "PhoneEvent",
    "PhoneReport",
    "PhoneState",
    "load_phone_events",
    "sync_phone",
]
