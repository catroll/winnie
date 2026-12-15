"""On-demand sync between one phone calendar and the Radicale collection.

The phone is not a CalDAV client: the app posts its local rows and applies the
create/update/delete operations returned here. This module is the client the
phone used to run: it reads ``WLB 计划`` from Radicale, compares it with the
phone's rows and the last agreed state, writes the phone's edits back, and
returns what the phone should change.

The contract is in ``docs/phone-calendar-sync.md``. Two rules shape the code:

- the collection is the hub, so a phone edit becomes a Radicale write and the
  existing bridge turns it into a week-file line;
- a manual sync must be safe: an emptied calendar, a lost state file or a
  provider that returns nothing must never delete the owner's events.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from icalendar import Calendar, Event, vRecur

from .caldav import CalDAVClient, CalDAVConflict, CalDAVError, CalDAVNotFound

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    device_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    event_id TEXT NOT NULL DEFAULT '',
    href TEXT NOT NULL DEFAULT '',
    etag TEXT NOT NULL DEFAULT '',
    remote_hash TEXT NOT NULL DEFAULT '',
    phone_hash TEXT NOT NULL DEFAULT '',
    event_day TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (device_id, uid)
);
CREATE INDEX IF NOT EXISTS events_by_event_id
    ON events(device_id, event_id);
"""

UTC = dt_timezone.utc


class PhoneCalendarError(RuntimeError):
    """The sync cannot run (bad configuration, collection unreachable)."""


@dataclass(frozen=True)
class PhoneRow:
    """One row of the managed calendar as the app sees it."""

    event_id: str
    uid: str
    title: str
    description: str
    location: str
    all_day: bool
    starts_at: str
    ends_at: str
    timezone: str
    recurrence: str


@dataclass(frozen=True)
class RemoteEvent:
    uid: str
    href: str
    etag: str
    fields: dict[str, object]
    raw: bytes


@dataclass(frozen=True)
class Report:
    linked: int = 0
    ops: list[dict] | None = None
    assignments: list[dict] | None = None
    conflicts: list[dict] | None = None
    deleted_remote: int = 0
    guard_skipped: int = 0
    errors: list[str] | None = None
    message: str = ""

    def as_dict(self) -> dict:
        return {
            "ok": not self.errors,
            "linked": self.linked,
            "ops": self.ops or [],
            "assignments": self.assignments or [],
            "conflicts": self.conflicts or [],
            "deleted_remote": self.deleted_remote,
            "guards": {"deletions_skipped": self.guard_skipped},
            "errors": self.errors or [],
            "message": self.message,
        }


def _zone(name: str, default: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or default)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(default)


def _moment(value: str, zone: ZoneInfo) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _window_day(fields: dict[str, object]) -> date | None:
    raw = str(fields.get("day") or "")
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def phone_fields(row: PhoneRow, *, default_timezone: str) -> dict[str, object]:
    """Normalise one app row into the shape the sync compares and writes."""
    zone = _zone(row.timezone, default_timezone)
    starts = _moment(row.starts_at, zone)
    title = row.title.strip()
    if not title:
        raise ValueError("the event has no title")
    if row.all_day:
        day = starts.astimezone(zone).date()
        start = datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)
        end = start + timedelta(days=1)
        return {
            "title": title,
            "description": row.description.strip(),
            "location": row.location.strip(),
            "all_day": True,
            "day": day.isoformat(),
            "starts_at": _iso(start),
            "ends_at": _iso(end),
            "timezone": zone.key,
            "recurrence": _rrule(row.recurrence),
        }
    end = _moment(row.ends_at, zone) if row.ends_at else starts + timedelta(minutes=30)
    if end <= starts:
        end = starts + timedelta(minutes=30)
    return {
        "title": title,
        "description": row.description.strip(),
        "location": row.location.strip(),
        "all_day": False,
        "day": starts.astimezone(zone).date().isoformat(),
        "starts_at": _iso(starts),
        "ends_at": _iso(end),
        "timezone": zone.key,
        "recurrence": _rrule(row.recurrence),
    }


def _rrule(value: str) -> str:
    text = (value or "").strip()
    return text[7:] if text.upper().startswith("RRULE:") else text


def remote_fields(
    component: object,
    *,
    default_timezone: str,
    default_duration_minutes: int,
) -> dict[str, object]:
    """Map one ``VEVENT`` component to the same normalised shape."""
    zone = ZoneInfo(default_timezone)
    start_value = component.decoded("DTSTART")
    summary = str(component.get("SUMMARY") or "").strip()
    note = str(component.get("DESCRIPTION") or "").strip()
    location = str(component.get("LOCATION") or "").strip()
    recurrence = component.get("RRULE")
    recurrence_text = ""
    if recurrence is not None:
        recurrence_text = _rrule(recurrence.to_ical().decode() if hasattr(recurrence, "to_ical") else str(recurrence))
    if isinstance(start_value, datetime):
        start = start_value if start_value.tzinfo else start_value.replace(tzinfo=zone)
        end_value = component.decoded("DTEND") if component.get("DTEND") else None
        if isinstance(end_value, datetime):
            end = end_value if end_value.tzinfo else end_value.replace(tzinfo=zone)
        elif isinstance(end_value, timedelta):
            end = start + end_value
        else:
            end = start + timedelta(minutes=default_duration_minutes)
        if end <= start:
            end = start + timedelta(minutes=default_duration_minutes)
        tzid = getattr(start.tzinfo, "key", "") or default_timezone
        return {
            "title": summary,
            "description": note,
            "location": location,
            "all_day": False,
            "day": start.astimezone(zone).date().isoformat(),
            "starts_at": _iso(start),
            "ends_at": _iso(end),
            "timezone": tzid,
            "recurrence": recurrence_text,
        }
    if isinstance(start_value, date):
        start = datetime.combine(start_value, time.min, tzinfo=zone).astimezone(UTC)
        end = start + timedelta(days=1)
        return {
            "title": summary,
            "description": note,
            "location": location,
            "all_day": True,
            "day": start_value.isoformat(),
            "starts_at": _iso(start),
            "ends_at": _iso(end),
            "timezone": zone.key,
            "recurrence": recurrence_text,
        }
    raise ValueError(f"unsupported DTSTART {type(start_value).__name__}")


def fingerprint(fields: dict[str, object]) -> str:
    """What must be equal for two sides to agree; the label alone never counts."""
    comparable = [
        fields.get("title"),
        fields.get("description"),
        fields.get("location"),
        bool(fields.get("all_day")),
        fields.get("starts_at"),
        fields.get("ends_at"),
        fields.get("recurrence"),
    ]
    return hashlib.sha1(
        json.dumps(comparable, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _signature(fields: dict[str, object]) -> str:
    raw = "|".join(
        str(fields.get(key) or "")
        for key in ("title", "all_day", "starts_at")
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def payload(fields: dict[str, object]) -> dict[str, object]:
    """The JSON the app inserts or updates with."""
    return {
        "title": fields["title"],
        "description": fields["description"],
        "location": fields["location"],
        "all_day": bool(fields["all_day"]),
        "starts_at": fields["starts_at"],
        "ends_at": fields["ends_at"],
        "timezone": fields["timezone"],
        "recurrence": fields["recurrence"],
    }


def _patch_ics(raw: bytes, fields: dict[str, object]) -> bytes:
    """Overwrite only the phone-owned properties of an existing resource."""
    calendar = Calendar.from_ical(raw)
    components = list(calendar.walk("VEVENT"))
    if len(components) != 1:
        raise ValueError("resource does not hold exactly one VEVENT")
    component = components[0]
    component.pop("SUMMARY", None)
    component.add("SUMMARY", fields["title"])
    for name, key in (("DESCRIPTION", "description"), ("LOCATION", "location")):
        component.pop(name, None)
        if fields[key]:
            component.add(name, fields[key])
    component.pop("DTSTART", None)
    component.pop("DTEND", None)
    if fields["all_day"]:
        day = date.fromisoformat(str(fields["day"]))
        component.add("DTSTART", day)
        component.add("DTEND", day + timedelta(days=1))
    else:
        component.add("DTSTART", datetime.fromisoformat(str(fields["starts_at"])))
        component.add("DTEND", datetime.fromisoformat(str(fields["ends_at"])))
    component.pop("RRULE", None)
    recurrence = str(fields["recurrence"] or "")
    if recurrence:
        component.add("RRULE", vRecur.from_ical(recurrence))
    now = datetime.now(UTC)
    component.pop("DTSTAMP", None)
    component.add("DTSTAMP", now)
    component.pop("LAST-MODIFIED", None)
    component.add("LAST-MODIFIED", now)
    return calendar.to_ical()


def _new_ics(uid: str, fields: dict[str, object]) -> bytes:
    calendar = Calendar()
    calendar.add("PRODID", "-//Winnie//Phone Calendar Sync//EN")
    calendar.add("VERSION", "2.0")
    component = Event()
    component.add("UID", uid)
    now = datetime.now(UTC)
    component.add("DTSTAMP", now)
    component.add("CREATED", now)
    component.add("LAST-MODIFIED", now)
    component.add("SUMMARY", fields["title"])
    if fields["description"]:
        component.add("DESCRIPTION", fields["description"])
    if fields["location"]:
        component.add("LOCATION", fields["location"])
    if fields["all_day"]:
        day = date.fromisoformat(str(fields["day"]))
        component.add("DTSTART", day)
        component.add("DTEND", day + timedelta(days=1))
    else:
        component.add("DTSTART", datetime.fromisoformat(str(fields["starts_at"])))
        component.add("DTEND", datetime.fromisoformat(str(fields["ends_at"])))
    if fields["recurrence"]:
        component.add("RRULE", vRecur.from_ical(str(fields["recurrence"])))
    calendar.add_component(component)
    return calendar.to_ical()


class State:
    """What both sides last agreed on, per device."""

    def __init__(self, directory: Path, *, dry_run: bool = False) -> None:
        self.directory = Path(directory).expanduser()
        self.dry_run = dry_run
        self.directory.mkdir(parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        self.path = self.directory / "state.sqlite3"
        self._db = sqlite3.connect(self.path)
        self._db.row_factory = sqlite3.Row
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

    def rows(self, device_id: str) -> dict[str, sqlite3.Row]:
        rows = self._db.execute(
            "SELECT uid, event_id, href, etag, remote_hash, phone_hash, event_day"
            " FROM events WHERE device_id = ?",
            (device_id,),
        ).fetchall()
        return {row["uid"]: row for row in rows}

    def save(
        self,
        device_id: str,
        uid: str,
        *,
        event_id: str,
        href: str,
        etag: str,
        remote_hash: str,
        phone_hash: str,
        event_day: str,
    ) -> None:
        if self.dry_run:
            return
        self._db.execute(
            "INSERT INTO events(device_id, uid, event_id, href, etag, remote_hash,"
            " phone_hash, event_day, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(device_id, uid) DO UPDATE SET event_id=excluded.event_id,"
            " href=excluded.href, etag=excluded.etag, remote_hash=excluded.remote_hash,"
            " phone_hash=excluded.phone_hash, event_day=excluded.event_day,"
            " updated_at=excluded.updated_at",
            (
                device_id,
                uid,
                event_id,
                href,
                etag,
                remote_hash,
                phone_hash,
                event_day,
                datetime.now(UTC).isoformat(timespec="seconds"),
            ),
        )
        self._db.commit()

    def delete(self, device_id: str, uid: str) -> None:
        if self.dry_run:
            return
        self._db.execute(
            "DELETE FROM events WHERE device_id = ? AND uid = ?", (device_id, uid)
        )
        self._db.commit()


def _load_remote(
    client: CalDAVClient,
    zone: ZoneInfo,
    default_duration_minutes: int,
) -> tuple[dict[str, RemoteEvent], list[str]]:
    try:
        resources = client.list_resources()
    except CalDAVError as exc:
        raise PhoneCalendarError(f"calendar unavailable: {exc}") from exc
    events: dict[str, RemoteEvent] = {}
    errors: list[str] = []
    for href, listed_etag in resources.items():
        try:
            raw, etag = client.get(href)
        except CalDAVError as exc:
            errors.append(f"{href}: {exc}")
            continue
        try:
            calendar = Calendar.from_ical(raw)
            components = list(calendar.walk("VEVENT"))
            if len(components) != 1:
                raise ValueError("not exactly one VEVENT")
            uid = str(components[0].get("UID") or "").strip()
            if not uid:
                raise ValueError("no UID")
            fields = remote_fields(
                components[0],
                default_timezone=zone.key,
                default_duration_minutes=default_duration_minutes,
            )
        except Exception as exc:  # one bad resource must not abort the sync
            errors.append(f"{href}: {exc}")
            continue
        if uid in events:
            errors.append(f"{href}: duplicate UID {uid}")
            continue
        events[uid] = RemoteEvent(
            uid=uid, href=href, etag=etag or listed_etag, fields=fields, raw=raw
        )
    return events, errors


def sync_phone_calendar(
    *,
    rows: list[PhoneRow],
    client: CalDAVClient,
    state_dir: Path,
    device_id: str,
    timezone: str = "Asia/Shanghai",
    default_duration_minutes: int = 30,
    since: date,
    until: date,
    max_deletions: int = 10,
    max_deletion_fraction: float = 0.2,
    dry_run: bool = False,
) -> dict:
    """One manual sync: return the ops the app must apply and persist state."""
    zone = _zone(timezone, "Asia/Shanghai")
    remote, errors = _load_remote(client, zone, default_duration_minutes)
    state = State(state_dir, dry_run=dry_run)
    try:
        stored = state.rows(device_id)
        by_event = {
            str(row["event_id"]): uid
            for uid, row in stored.items()
            if str(row["event_id"] or "")
        }

        mapped: dict[str, PhoneRow] = {}
        unmapped: list[PhoneRow] = []
        for row in rows:
            uid = row.uid if (row.uid in remote or row.uid in stored) else ""
            if not uid:
                uid = by_event.get(row.event_id, "")
            if uid and uid not in mapped:
                mapped[uid] = row
            else:
                unmapped.append(row)

        # A lost app map (reinstall) is not a reason to duplicate every event:
        # adopt an unmapped row onto an unmapped remote event with the same
        # title and start, when that signature is unique on both sides.
        remote_signatures: dict[str, list[str]] = {}
        for uid, event in remote.items():
            if uid in stored or uid in mapped:
                continue
            remote_signatures.setdefault(_signature(event.fields), []).append(uid)
        for row in list(unmapped):
            try:
                fields = phone_fields(row, default_timezone=timezone)
            except ValueError:
                continue
            candidates = remote_signatures.get(_signature(fields)) or []
            if len(candidates) == 1:
                uid = candidates.pop()
                mapped[uid] = row
                unmapped.remove(row)

        ops: list[dict] = []
        assignments: list[dict] = []
        conflicts: list[dict] = []
        writes: list[tuple[str, dict[str, object], RemoteEvent | None, str]] = []
        remote_deletes: list[tuple[str, RemoteEvent, str]] = []
        phone_deletes: list[tuple[str, RemoteEvent, str]] = []
        guard_notes: list[str] = []

        # Rows the app neither mapped nor matched: events the owner created on
        # the phone since the last sync. Each gets a UID and a remote resource.
        for row in unmapped:
            try:
                fields = phone_fields(row, default_timezone=timezone)
            except ValueError as exc:
                errors.append(f"event {row.event_id}: {exc}")
                continue
            new_uid = str(uuid.uuid4())
            writes.append((new_uid, fields, None, row.event_id))
            assignments.append({"event_id": row.event_id, "uid": new_uid})

        def in_window(fields: dict[str, object]) -> bool:
            day = _window_day(fields)
            return day is not None and since <= day <= until

        for uid in sorted(set(remote) | set(stored) | set(mapped)):
            event = remote.get(uid)
            base = stored.get(uid)
            row = mapped.get(uid)
            event_day = str((base["event_day"] if base else "") or "")
            if base is None:
                if event is not None and row is None:
                    if in_window(event.fields):
                        ops.append(
                            {"op": "create", "uid": uid, "event": payload(event.fields)}
                        )
                    continue
                if event is not None and row is not None:
                    # First pairing: the collection wins, because it is what
                    # every other client already shows.
                    try:
                        fields = phone_fields(row, default_timezone=timezone)
                    except ValueError:
                        continue
                    if fingerprint(fields) != fingerprint(event.fields):
                        ops.append(
                            {
                                "op": "update",
                                "event_id": row.event_id,
                                "uid": uid,
                                "event": payload(event.fields),
                            }
                        )
                    state.save(
                        device_id,
                        uid,
                        event_id=row.event_id,
                        href=event.href,
                        etag=event.etag,
                        remote_hash=fingerprint(event.fields),
                        phone_hash=fingerprint(event.fields),
                        event_day=str(event.fields["day"]),
                    )
                    continue
                continue

            phone_changed = False
            if row is not None:
                try:
                    fields = phone_fields(row, default_timezone=timezone)
                except ValueError as exc:
                    errors.append(f"event {row.event_id}: {exc}")
                    continue
                phone_changed = fingerprint(fields) != str(base["phone_hash"])
            remote_changed = (
                fingerprint(event.fields) != str(base["remote_hash"])
                if event is not None
                else bool(base["remote_hash"])
            )

            if row is not None and event is not None:
                if not phone_changed and not remote_changed:
                    state.save(
                        device_id,
                        uid,
                        event_id=row.event_id,
                        href=event.href,
                        etag=event.etag,
                        remote_hash=fingerprint(event.fields),
                        phone_hash=fingerprint(fields),
                        event_day=str(fields["day"]),
                    )
                elif phone_changed and remote_changed:
                    conflicts.append(
                        {"uid": uid, "reason": "phone wins", "fields": _changed(fields, event.fields)}
                    )
                    writes.append((uid, fields, event, row.event_id))
                elif phone_changed:
                    writes.append((uid, fields, event, row.event_id))
                else:
                    ops.append(
                        {
                            "op": "update",
                            "event_id": row.event_id,
                            "uid": uid,
                            "event": payload(event.fields),
                        }
                    )
                    state.save(
                        device_id,
                        uid,
                        event_id=row.event_id,
                        href=event.href,
                        etag=event.etag,
                        remote_hash=fingerprint(event.fields),
                        phone_hash=fingerprint(event.fields),
                        event_day=str(event.fields["day"]),
                    )
                continue

            if row is not None and event is None:
                # The resource vanished since the last sync: Ubuntu deleted it,
                # or the phone edited it while it was gone. An edit recreates
                # the resource; otherwise the phone row follows the deletion.
                if phone_changed:
                    conflicts.append(
                        {"uid": uid, "reason": "remote deleted, phone edited: restored"}
                    )
                    writes.append((uid, fields, None, row.event_id))
                elif _day_in_window(str(base["event_day"]), since, until):
                    phone_deletes.append((uid, event, row.event_id))
                continue

            if row is None and event is not None and base is not None:
                # The phone did not send this row. Inside the window that is a
                # deletion; outside it only means the app no longer reports it.
                if not _day_in_window(str(base["event_day"]), since, until):
                    continue
                if fingerprint(event.fields) != str(base["remote_hash"]):
                    conflicts.append(
                        {"uid": uid, "reason": "phone deleted, remote edited: restored"}
                    )
                    ops.append(
                        {"op": "create", "uid": uid, "event": payload(event.fields)}
                    )
                    continue
                remote_deletes.append((uid, event, str(base["event_id"] or "")))
                continue

            if row is None and event is None:
                state.delete(device_id, uid)

        # ---- guards: an empty snapshot or a mass deletion never propagates
        linked = len(stored)
        planned_deletes = len(remote_deletes) + len(phone_deletes)
        empty_snapshot = not rows and linked > 0
        too_many = planned_deletes > max_deletions
        too_large = linked >= 10 and planned_deletes / linked > max_deletion_fraction
        skip_deletions = empty_snapshot or too_many or too_large
        if skip_deletions and planned_deletes:
            guard_notes.append(
                f"{planned_deletes} deletions held"
                + (" (empty phone snapshot)" if empty_snapshot else "")
            )
            for uid, event, event_id in remote_deletes:
                # Restore the phone copy instead of deleting it. The bridge
                # republishes from the week file on its next cycle, so holding
                # the deletion loses nothing and a wipe loses no data.
                ops.append({"op": "create", "uid": uid, "event": payload(event.fields)})
            remote_deletes = []
            phone_deletes = []

        # The remote resource is gone; the phone row goes with it.
        for uid, _, event_id in phone_deletes:
            ops.append({"op": "delete", "event_id": event_id, "uid": uid})

        if not dry_run:
            for uid, fields, event, event_id in writes:
                try:
                    if event is None:
                        href = f"{uid}.ics"
                        _, etag = client.put(href, _new_ics(uid, fields), create=True)
                        if not etag:
                            raw, etag = client.get(href)
                    else:
                        href = event.href
                        data = _patch_ics(event.raw, fields)
                        try:
                            _, etag = client.put(href, data, etag=event.etag)
                        except CalDAVConflict:
                            raw, fresh_etag = client.get(href)
                            fresh_etag = fresh_etag or event.etag
                            _, etag = client.put(href, _patch_ics(raw, fields), etag=fresh_etag)
                    state.save(
                        device_id,
                        uid,
                        event_id=event_id,
                        href=href,
                        etag=etag or "",
                        remote_hash=fingerprint(fields),
                        phone_hash=fingerprint(fields),
                        event_day=str(fields["day"]),
                    )
                except (CalDAVError, ValueError) as exc:
                    errors.append(f"{uid}: write failed: {exc}")

            for uid, event, event_id in remote_deletes:
                try:
                    client.delete(event.href, etag=event.etag)
                    state.delete(device_id, uid)
                except CalDAVError as exc:
                    errors.append(f"{uid}: delete failed: {exc}")
                    ops.append(
                        {"op": "create", "uid": uid, "event": payload(event.fields)}
                    )

            for uid, _, event_id in phone_deletes:
                # The remote resource is gone. Keep the mapping with an empty
                # remote hash: if the phone failed to apply the delete, the next
                # upload still matches this uid and the delete is sent again,
                # instead of looking like a new phone-created event.
                row = stored.get(uid)
                state.save(
                    device_id,
                    uid,
                    event_id=event_id or (str(row["event_id"]) if row else ""),
                    href=str(row["href"]) if row else "",
                    etag="",
                    remote_hash="",
                    phone_hash=str(row["phone_hash"]) if row else "",
                    event_day=str(row["event_day"]) if row else "",
                )

        return Report(
            linked=linked,
            ops=ops,
            assignments=assignments,
            conflicts=conflicts,
            deleted_remote=len(remote_deletes),
            guard_skipped=planned_deletes if skip_deletions else 0,
            errors=errors,
            message="; ".join(guard_notes),
        ).as_dict()
    finally:
        state.close()


def _day_in_window(day: str, since: date, until: date) -> bool:
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        return False
    return since <= parsed <= until


def _changed(left: dict[str, object], right: dict[str, object]) -> list[str]:
    return [
        key
        for key in ("title", "description", "location", "all_day", "starts_at", "ends_at", "recurrence")
        if left.get(key) != right.get(key)
    ]
