"""The phone sync must be safe: it replaces a CalDAV client, on demand.

These tests drive the engine against an in-memory CalDAV collection. The cases
that matter are the ones a manual sync makes possible: an empty phone snapshot,
a lost app-side UID map, and a phone edit racing a desktop edit.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path

import pytest
from icalendar import Calendar, Event

from winnie_calendar_sync.caldav import CalDAVConflict, CalDAVNotFound
from winnie_calendar_sync.phone_calendar import PhoneRow, sync_phone_calendar

UTC = dt_timezone.utc
SINCE = date(2026, 10, 1)
UNTIL = date(2027, 12, 31)


class FakeClient:
    """Just enough of CalDAVClient for the engine, with ETags that move."""

    def __init__(self, resources: dict[str, bytes] | None = None) -> None:
        self.resources: dict[str, bytes] = dict(resources or {})
        self.etags: dict[str, str] = {href: f"etag-{idx}" for idx, href in enumerate(self.resources)}
        self.version = len(self.resources)
        self.puts: list[str] = []
        self.deletes: list[str] = []

    def list_resources(self) -> dict[str, str]:
        return dict(self.etags)

    def get(self, href: str) -> tuple[bytes, str]:
        if href not in self.resources:
            raise CalDAVNotFound(href)
        return self.resources[href], self.etags[href]

    def put(self, href: str, data: bytes, *, etag: str | None = None, create: bool = False) -> tuple[int, str]:
        if etag is not None and self.etags.get(href) != etag:
            raise CalDAVConflict(href)
        if create and href in self.resources:
            raise CalDAVConflict(href)
        self.version += 1
        self.resources[href] = data
        self.etags[href] = f"etag-{self.version}"
        self.puts.append(href)
        return 201, self.etags[href]

    def delete(self, href: str, *, etag: str | None = None) -> None:
        if href not in self.resources:
            return
        if etag is not None and self.etags.get(href) != etag:
            raise CalDAVConflict(href)
        self.resources.pop(href, None)
        self.etags.pop(href, None)
        self.deletes.append(href)


def build_ics(
    uid: str,
    title: str,
    start: datetime | date,
    *,
    minutes: int = 60,
    description: str = "",
) -> bytes:
    calendar = Calendar()
    calendar.add("PRODID", "-//test//EN")
    calendar.add("VERSION", "2.0")
    event = Event()
    event.add("UID", uid)
    event.add("SUMMARY", title)
    if description:
        event.add("DESCRIPTION", description)
    if isinstance(start, datetime):
        event.add("DTSTART", start)
        event.add("DTEND", start + timedelta(minutes=minutes))
    else:
        event.add("DTSTART", start)
        event.add("DTEND", start + timedelta(days=1))
    calendar.add_component(event)
    return calendar.to_ical()


def row(
    event_id: str,
    uid: str = "",
    *,
    title: str = "带图图去上课",
    starts: datetime | None = None,
    all_day: bool = False,
    description: str = "",
) -> PhoneRow:
    start = starts or datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    end = start + timedelta(hours=1)
    return PhoneRow(
        event_id=event_id,
        uid=uid,
        title=title,
        description=description,
        location="",
        all_day=all_day,
        starts_at=start.astimezone(UTC).isoformat(),
        ends_at=end.astimezone(UTC).isoformat(),
        timezone="Asia/Shanghai",
        recurrence="",
    )


def run(rows: list[PhoneRow], client: FakeClient, state_dir: Path, **kwargs) -> dict:
    return sync_phone_calendar(
        rows=rows,
        client=client,
        state_dir=state_dir,
        device_id="device-1",
        since=SINCE,
        until=UNTIL,
        **kwargs,
    )


def test_first_sync_creates_remote_events_on_the_phone(tmp_path: Path) -> None:
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient({"a.ics": build_ics("uid-a", "计划 A", start)})

    report = run([], client, tmp_path)

    assert [op["op"] for op in report["ops"]] == ["create"]
    assert report["ops"][0]["uid"] == "uid-a"
    assert report["ops"][0]["event"]["title"] == "计划 A"
    assert report["errors"] == []


def test_phone_edit_is_written_to_the_collection(tmp_path: Path) -> None:
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient({"a.ics": build_ics("uid-a", "计划 A", start)})
    run([row("42", "uid-a", title="计划 A")], client, tmp_path)

    report = run([row("42", "uid-a", title="计划 A 改")], client, tmp_path)

    assert report["ops"] == []
    assert "计划 A 改" in client.resources["a.ics"].decode("utf-8")
    assert "a.ics" in client.puts


def test_remote_edit_becomes_an_update_op(tmp_path: Path) -> None:
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient({"a.ics": build_ics("uid-a", "计划 A", start)})
    run([row("42", "uid-a", title="计划 A")], client, tmp_path)

    client.resources["a.ics"] = build_ics("uid-a", "计划 A 远程改", start)
    client.etags["a.ics"] = "etag-moved"

    report = run([row("42", "uid-a", title="计划 A")], client, tmp_path)

    assert [op["op"] for op in report["ops"]] == ["update"]
    assert report["ops"][0]["event"]["title"] == "计划 A 远程改"


def test_phone_wins_when_both_sides_changed(tmp_path: Path) -> None:
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient({"a.ics": build_ics("uid-a", "计划 A", start)})
    run([row("42", "uid-a", title="计划 A")], client, tmp_path)

    client.resources["a.ics"] = build_ics("uid-a", "计划 A 远程", start)
    client.etags["a.ics"] = "etag-moved"
    report = run([row("42", "uid-a", title="计划 A 手机")], client, tmp_path)

    assert report["conflicts"][0]["uid"] == "uid-a"
    assert "计划 A 手机" in client.resources["a.ics"].decode("utf-8")


def test_new_phone_event_gets_an_assignment(tmp_path: Path) -> None:
    client = FakeClient()
    report = run([row("77", title="手机新建")], client, tmp_path)

    assert report["assignments"] and report["assignments"][0]["event_id"] == "77"
    uid = report["assignments"][0]["uid"]
    assert any(href.startswith(uid) for href in client.resources)


def test_phone_deletion_deletes_the_remote_event(tmp_path: Path) -> None:
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    other = datetime(2026, 12, 16, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient(
        {
            "a.ics": build_ics("uid-a", "计划 A", start),
            "b.ics": build_ics("uid-b", "计划 B", other),
        }
    )
    run([row("42", "uid-a", title="计划 A"), row("43", "uid-b", title="计划 B")], client, tmp_path)

    report = run([row("43", "uid-b", title="计划 B")], client, tmp_path)

    assert client.deletes == ["a.ics"]
    assert report["deleted_remote"] == 1


def test_empty_snapshot_never_deletes(tmp_path: Path) -> None:
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient({"a.ics": build_ics("uid-a", "计划 A", start)})
    run([row("42", "uid-a", title="计划 A")], client, tmp_path)

    report = run([], client, tmp_path)

    assert client.deletes == []
    assert report["guards"]["deletions_skipped"] >= 1
    assert [op["op"] for op in report["ops"]] == ["create"]


def test_lost_uid_map_is_matched_by_event_id(tmp_path: Path) -> None:
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient({"a.ics": build_ics("uid-a", "计划 A", start)})
    run([row("42", "uid-a", title="计划 A")], client, tmp_path)

    # The app lost its uid map but the event id is the same: no duplicate.
    report = run([row("42", title="计划 A")], client, tmp_path)

    assert report["assignments"] == []
    assert [op["op"] for op in report["ops"]] == []


def test_all_day_round_trip(tmp_path: Path) -> None:
    client = FakeClient({"a.ics": build_ics("uid-a", "全天", date(2026, 12, 25))})

    report = run([], client, tmp_path)

    event = report["ops"][0]["event"]
    assert event["all_day"] is True
    assert event["starts_at"].startswith("2026-12-24T16:00:00")


def test_recurring_event_is_passed_through(tmp_path: Path) -> None:
    calendar = Calendar()
    calendar.add("PRODID", "-//test//EN")
    calendar.add("VERSION", "2.0")
    event = Event()
    event.add("UID", "uid-r")
    event.add("SUMMARY", "每周")
    event.add(
        "DTSTART",
        datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8))),
    )
    event.add("DTEND", datetime(2026, 12, 15, 10, 0, tzinfo=dt_timezone(timedelta(hours=8))))
    event.add("RRULE", {"FREQ": "WEEKLY", "BYDAY": "MO"})
    calendar.add_component(event)

    report = run([], FakeClient({"r.ics": calendar.to_ical()}), tmp_path)

    assert report["ops"][0]["event"]["recurrence"].startswith("FREQ=WEEKLY")


def test_a_failed_phone_delete_is_retried(tmp_path: Path) -> None:
    """A delete the app did not apply must not come back as a new event.

    The host already removed the resource; if it forgot the uid as well, the
    unchanged phone row would look like an event the owner just created, and
    the deletion would be undone.
    """
    start = datetime(2026, 12, 15, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    client = FakeClient({"a.ics": build_ics("uid-a", "计划 A", start)})
    run([row("42", "uid-a", title="计划 A")], client, tmp_path)

    client.resources.pop("a.ics")
    client.etags.pop("a.ics")

    first = run([row("42", "uid-a", title="计划 A")], client, tmp_path)
    assert [op["op"] for op in first["ops"]] == ["delete"]

    second = run([row("42", "uid-a", title="计划 A")], client, tmp_path)
    assert [op["op"] for op in second["ops"]] == ["delete"]
    assert not any(op["op"] == "create" for op in second["ops"])
