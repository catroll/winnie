"""One-way import of a phone-local calendar into the week files.

The Huawei "Phone" calendar is not a CalDAV collection, so no phone-side CalDAV
client can publish it. The Winnie Android app already uploads it to
`phone_calendar_events`; this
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

from dateutil.rrule import rrulestr
from icalendar import Calendar, Event, vRecur

from winnie_schedule import editor
from winnie_schedule.lock import tree_lock
from winnie_schedule.parser import parse_file

from .caldav import CalDAVError
from .canonical import add_minutes
from .gitpim import GitPimError
from .weeks import ensure_week

PHONE_TAG = "手机"
SERIES_TAG = "系列实例"
SERIES_META_TAG = "winnie-series"
SERIES_GITPIM_TAG = "手机系列"


@dataclass(frozen=True)
class PhoneSeries:
    series_id: str
    title: str
    note: str
    starts: datetime
    ends: datetime | None
    all_day: bool
    timezone: str
    rrule: str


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
    series_id: str = ""


def _signature(calendar: str, starts: datetime, ends: datetime | None, all_day: bool) -> str:
    raw = f"{calendar}|{starts.isoformat()}|{ends.isoformat() if ends else ''}|{all_day}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _series_id(row: sqlite3.Row) -> str:
    raw = "|".join(
        str(row[key] or "")
        for key in ("device_id", "external_id", "id", "starts_at", "recurrence")
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _series_key(series_id: str, moment: datetime) -> str:
    return hashlib.sha1(
        f"series:{series_id}:{moment.isoformat()}".encode("utf-8")
    ).hexdigest()[:20]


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
    device_id: str = "",
) -> list[PhoneEvent]:
    if not db_path.is_file() or not names:
        return []
    placeholders = ",".join("?" for _ in names)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            f"SELECT device_id, external_id, id, calendar_name, title, description,"
            f" starts_at, ends_at, all_day, timezone, recurrence"
            f" FROM phone_calendar_events"
            f" WHERE deleted_at IS NULL AND calendar_name IN ({placeholders})"
            f" AND (date(starts_at) BETWEEN ? AND ?"
            f" OR (recurrence IS NOT NULL AND recurrence != ''))"
            + (" AND device_id = ?" if device_id else ""),
            (
                *names,
                since.isoformat(),
                until.isoformat(),
                *((device_id,) if device_id else ()),
            ),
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
        title = str(row["title"] or "").strip() or "未命名日程"
        note = str(row["description"] or "").strip()
        recurrence = str(row["recurrence"] or "").strip()
        if recurrence:
            # A repeating phone event has one master row but many instances.
            # Expand the next two weeks into lines; older lines stay as
            # history and are not deleted while the series still exists.
            series_id = _series_id(row)
            rule_text = recurrence[7:] if recurrence.upper().startswith("RRULE:") else recurrence
            try:
                rule = rrulestr(rule_text, dtstart=starts)
            except ValueError:
                continue
            horizon_start = datetime.now(starts.tzinfo).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            horizon_end = horizon_start + timedelta(days=14)
            for occurrence in rule.between(horizon_start, horizon_end, inc=True):
                local = occurrence.astimezone(starts.tzinfo)
                signature = _series_key(series_id, local)
                if signature in seen:
                    continue
                seen.add(signature)
                duration = (ends - starts) if ends else timedelta(hours=1)
                finish = local + duration
                events.append(
                    PhoneEvent(
                        signature=signature,
                        uid="",
                        title=title,
                        note=note,
                        on=local.date(),
                        start=None if all_day else f"{local:%H:%M}",
                        end=None if all_day else f"{finish:%H:%M}",
                        all_day=all_day,
                        series_id=series_id,
                    )
                )
            continue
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
                title=title,
                note=note,
                on=starts.date(),
                start=start,
                end=end,
                all_day=all_day,
            )
        )
    events.sort(key=lambda item: (item.on, item.start or ""))
    return events


def load_phone_series(
    db_path: Path,
    *,
    names: tuple[str, ...],
    timezone: str = "Asia/Shanghai",
    device_id: str = "",
) -> list[PhoneSeries]:
    """One row per recurring phone event, with the original RRULE."""
    if not db_path.is_file() or not names:
        return []
    placeholders = ",".join("?" for _ in names)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            f"SELECT device_id, external_id, id, title, description, starts_at,"
            f" ends_at, all_day, timezone, recurrence"
            f" FROM phone_calendar_events"
            f" WHERE deleted_at IS NULL AND calendar_name IN ({placeholders})"
            f" AND recurrence IS NOT NULL AND recurrence != ''"
            + (" AND device_id = ?" if device_id else ""),
            (*names, *((device_id,) if device_id else ())),
        ).fetchall()
    finally:
        connection.close()
    found: list[PhoneSeries] = []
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
        rule = str(row["recurrence"] or "").strip()
        if rule.upper().startswith("RRULE:"):
            rule = rule[7:]
        found.append(
            PhoneSeries(
                series_id=_series_id(row),
                title=str(row["title"] or "").strip() or "未命名日程",
                note=str(row["description"] or "").strip(),
                starts=starts,
                ends=ends,
                all_day=bool(row["all_day"]),
                timezone=str(row["timezone"] or timezone),
                rrule=rule,
            )
        )
    return found


class PhoneState:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS links ("
            " signature TEXT PRIMARY KEY, uid TEXT NOT NULL, on_date TEXT NOT NULL,"
            " title TEXT NOT NULL, series_id TEXT NOT NULL DEFAULT '')"
        )
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS series_links ("
            " series_id TEXT PRIMARY KEY, mirror_uid TEXT NOT NULL,"
            " gitpim_id TEXT NOT NULL DEFAULT '')"
        )
        columns = {
            str(row[1])
            for row in self.connection.execute("PRAGMA table_info(links)")
        }
        if "series_id" not in columns:
            self.connection.execute(
                "ALTER TABLE links ADD COLUMN series_id TEXT NOT NULL DEFAULT ''"
            )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def rows(self) -> dict[str, sqlite3.Row]:
        return {
            str(row["signature"]): row
            for row in self.connection.execute("SELECT * FROM links")
        }

    def save(
        self, signature: str, uid: str, on: date, title: str, series_id: str = ""
    ) -> None:
        self.connection.execute(
            "INSERT INTO links (signature, uid, on_date, title, series_id)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(signature) DO UPDATE SET uid = excluded.uid,"
            " on_date = excluded.on_date, title = excluded.title,"
            " series_id = excluded.series_id",
            (signature, uid, on.isoformat(), title, series_id),
        )
        self.connection.commit()

    def delete(self, signature: str) -> None:
        self.connection.execute("DELETE FROM links WHERE signature = ?", (signature,))
        self.connection.commit()

    def series_rows(self) -> dict[str, sqlite3.Row]:
        return {
            str(row["series_id"]): row
            for row in self.connection.execute("SELECT * FROM series_links")
        }

    def save_series(
        self, series_id: str, mirror_uid: str, gitpim_id: str = ""
    ) -> None:
        self.connection.execute(
            "INSERT INTO series_links (series_id, mirror_uid, gitpim_id)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(series_id) DO UPDATE SET mirror_uid = excluded.mirror_uid,"
            " gitpim_id = excluded.gitpim_id",
            (series_id, mirror_uid, gitpim_id),
        )
        self.connection.commit()

    def delete_series(self, series_id: str) -> None:
        self.connection.execute(
            "DELETE FROM series_links WHERE series_id = ?", (series_id,)
        )
        self.connection.commit()


@dataclass
class PhoneReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    series: list[str] = field(default_factory=list)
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
            "series": self.series,
            "skipped": self.skipped,
            "errors": self.errors,
            "actions": self.actions,
            "ok": self.ok,
        }


def _series_ics(series: PhoneSeries) -> tuple[str, bytes]:
    uid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"phone-series:{series.series_id}"))
    calendar = Calendar()
    calendar.add("prodid", "-//Winnie//Phone Mirror//EN")
    calendar.add("version", "2.0")
    event = Event()
    event.add("uid", uid)
    event.add("summary", series.title)
    if series.all_day:
        event.add("dtstart", series.starts.date())
        event.add("dtend", series.starts.date() + timedelta(days=1))
    else:
        event.add("dtstart", series.starts)
        event.add("dtend", series.ends or series.starts + timedelta(hours=1))
    try:
        event.add("rrule", vRecur.from_ical(series.rrule))
    except ValueError:
        return "", b""
    event.add("x-winnie-series", "TRUE")
    calendar.add_component(event)
    return uid, calendar.to_ical()


def _series_payload(series: PhoneSeries, *, calendar: str) -> dict:
    if series.all_day:
        start = series.starts.date().isoformat()
        end = (series.starts.date() + timedelta(days=1)).isoformat()
    else:
        start = series.starts.isoformat()
        end = (series.ends or series.starts + timedelta(hours=1)).isoformat()
    return {
        "title": series.title,
        "calendar": calendar,
        "all_day": series.all_day,
        "start": start,
        "end": end,
        "timezone": series.timezone,
        "rrule": series.rrule,
        "tags": [SERIES_META_TAG, SERIES_GITPIM_TAG],
        "body": series.note,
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
    device_id: str = "",
    approve_deletions: bool = False,
    apply: bool = False,
    max_deletions: int = 3,
    max_fraction: float = 0.2,
    mirror_client=None,
    mirror_collection: str = "/winnie/phone/",
    gitpim_client=None,
    gitpim_calendar: str = "work",
) -> PhoneReport:
    report = PhoneReport()
    events = load_phone_events(
        db_path,
        names=names,
        since=since,
        until=until,
        timezone=timezone,
        device_id=device_id,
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
                            tags=(
                                (PHONE_TAG, SERIES_TAG)
                                if event.series_id
                                else (PHONE_TAG,)
                            ),
                            uid=uid,
                        )
                        if event.note and result.event is not None:
                            editor.set_event_note(result.week, result.event.id, event.note)
                        state.save(
                            event.signature, uid, event.on, event.title, event.series_id
                        )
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
                        tags_add=(
                            (PHONE_TAG, SERIES_TAG)
                            if event.series_id
                            else (PHONE_TAG,)
                        ),
                        uid=uid,
                    )
                    state.save(
                        event.signature, uid, event.on, event.title, event.series_id
                    )
                report.updated.append(uid)

            series_list = load_phone_series(
                db_path,
                names=names,
                timezone=timezone,
                device_id=device_id,
            )
            previous_series = state.series_rows()
            current_series = {series.series_id for series in series_list}
            for series in series_list:
                uid, data = _series_ics(series)
                if not uid:
                    continue
                report.series.append(series.series_id)
                if apply and mirror_client is not None:
                    href = f"{mirror_collection.rstrip('/')}/{uid}.ics"
                    try:
                        mirror_client.put(href, data)
                    except CalDAVError as exc:
                        report.errors.append(f"series {series.series_id}: {exc}")
                row = previous_series.get(series.series_id)
                gitpim_id = (
                    str(row["gitpim_id"])
                    if row is not None and row["gitpim_id"]
                    else ""
                )
                if apply and gitpim_client is not None:
                    payload = _series_payload(series, calendar=gitpim_calendar)
                    try:
                        if gitpim_id:
                            updated = gitpim_client.update(gitpim_id, payload)
                            gitpim_id = updated.id
                        else:
                            created = gitpim_client.create(payload)
                            gitpim_id = created.id
                    except GitPimError as exc:
                        report.errors.append(f"series {series.series_id}: {exc}")
                if apply:
                    state.save_series(series.series_id, uid, gitpim_id)
            for series_id, row in previous_series.items():
                if series_id in current_series:
                    continue
                if apply and mirror_client is not None:
                    href = (
                        f"{mirror_collection.rstrip('/')}/"
                        f"{row['mirror_uid']}.ics"
                    )
                    try:
                        mirror_client.delete(href)
                    except CalDAVError as exc:
                        report.errors.append(f"series {series_id}: {exc}")
                if apply and gitpim_client is not None and row["gitpim_id"]:
                    try:
                        gitpim_client.delete(str(row["gitpim_id"]))
                    except GitPimError as exc:
                        report.errors.append(f"series {series_id}: {exc}")
                if apply:
                    state.delete_series(series_id)
            stale = [
                signature
                for signature in previous
                if signature not in current
                and not (
                    "series_id" in previous[signature].keys()
                    and previous[signature]["series_id"] in current_series
                )
            ]
            guarded = (
                bool(stale)
                and not approve_deletions
                and (
                    not events
                    or len(stale) > max_deletions
                    or (
                        len(previous) >= 10
                        and len(stale) / len(previous) > max_fraction
                    )
                )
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
