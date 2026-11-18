"""End-to-end engine tests against a real HTTP CalDAV shape."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from icalendar import Calendar

from winnie_calendar_sync.caldav import CalDAVClient
from winnie_calendar_sync.canonical import Item
from winnie_calendar_sync.config import SyncConfig
from winnie_calendar_sync.engine import Engine
from winnie_calendar_sync.ics import build_calendar
from winnie_calendar_sync.state import State

from .conftest import COLLECTION, PASSWORD, USER, FakeCalDAV, write_week

import pytest


def make_config(root: Path, calendar: FakeCalDAV, tmp_path: Path, **overrides) -> SyncConfig:
    values = dict(
        root=root,
        url=calendar.url,
        collection=COLLECTION,
        username=USER,
        password=PASSWORD,
        state_dir=tmp_path / "state",
        timezone="Asia/Shanghai",
        default_duration_minutes=30,
    )
    values.update(overrides)
    return SyncConfig(**values)


def run(config: SyncConfig) -> object:
    client = CalDAVClient(config.base_url, config.collection, config.username, config.password)
    with State(config.resolved_state_dir()) as state:
        return Engine(config, client, state).run()


def markdown(root: Path) -> str:
    return next((root / "work").rglob("*.md")).read_text(encoding="utf-8")


def test_first_run_pushes_only_tagged_items(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    report = run(config)
    assert report.ok, report.errors
    assert report.pushed == 2
    assert len(calendar.items) == 2
    text = markdown(schedule)
    assert text.count("winnie:uid=") == 2
    assert "普通任务" in text and "winnie:uid" not in text.split("普通任务")[0].splitlines()[-1]
    remote = b"".join(body for body, _ in calendar.items.values())
    assert "周会".encode() in remote
    assert "评审".encode() in remote


def test_second_run_is_a_no_op(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    before = len(calendar.requests)
    report = run(config)
    assert report.ok
    assert report.pushed == 0 and report.pulled == 0 and report.merged == 0
    assert [kind for kind, _ in calendar.requests[before:]] == ["PROPFIND", "PROPFIND", "GET", "GET"]


def test_markdown_edit_pushes(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    path = next((schedule / "work").rglob("*.md"))
    path.write_text(path.read_text(encoding="utf-8").replace("周会", "周会（改）"), encoding="utf-8")
    report = run(config)
    assert report.pushed == 1, report.errors
    assert b"\xe5\x91\xa8\xe4\xbc\x9a\xef\xbc\x88\xe6\x94\xb9\xef\xbc\x89" in b"".join(
        body for body, _ in calendar.items.values()
    )


def test_calendar_edit_pulls(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    href, (body, etag) = next(iter(calendar.items.items()))
    document = Calendar.from_ical(body)
    event = document.walk("VEVENT")[0]
    event.pop("SUMMARY")
    event.add("SUMMARY", "手机改名")
    calendar.put(Path(href).stem, document.to_ical(), etag=etag)
    report = run(config)
    assert report.pulled == 1, report.errors
    assert "手机改名" in markdown(schedule)


def test_new_calendar_event_is_imported(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    monday = date.today() - timedelta(days=date.today().weekday())
    item = Item(uid="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", date=monday + timedelta(days=2), summary="外部新建", start="11:00", end="11:30")
    calendar.put(item.uid, build_calendar(item, timezone=ZoneInfo("Asia/Shanghai"), default_duration_minutes=30, done_policy="keep"))
    report = run(config)
    assert report.pulled == 1, report.errors
    text = markdown(schedule)
    assert "外部新建" in text
    assert "winnie:uid=aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" in text


def test_remote_deletion_removes_the_line_and_keeps_trash(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    deleted = next(href for href in calendar.items if "周会".encode() in calendar.items[href][0])
    del calendar.items[deleted]
    report = run(config)
    assert report.deleted == 1, report.errors
    assert "周会" not in markdown(schedule)
    assert "评审" in markdown(schedule)
    assert list((tmp_path / "state" / "trash").rglob("*.md"))


def test_deletion_guard_stops_a_mass_delete(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    monday = date.today() - timedelta(days=date.today().weekday())
    items = {offset: [f"- [ ] `{monday + timedelta(days=offset):%m/%d}` [日程] 事项{offset}"] for offset in range(4)}
    write_week(schedule, monday, items)
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    assert len(calendar.items) == 4
    calendar.items.clear()
    report = run(config)
    assert not report.ok
    assert "deletion guard" in report.errors[0]
    assert "事项0" in markdown(schedule)
    approved = make_config(schedule, calendar, tmp_path, approve_deletions=True)
    report = run(approved)
    assert report.deleted == 4
    assert "事项0" not in markdown(schedule)


def test_dry_run_writes_nothing(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path, dry_run=True)
    report = run(config)
    assert report.pushed == 2
    assert calendar.items == {}
    assert "winnie:uid" not in markdown(schedule)


def test_recurring_events_are_skipped(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    item = Item(uid="cccccccc-cccc-cccc-cccc-cccccccccccc", date=date.today(), summary="生日", all_day=True)
    raw = build_calendar(item, timezone=ZoneInfo("Asia/Shanghai"), default_duration_minutes=30, done_policy="keep")
    document = Calendar.from_ical(raw)
    event = document.walk("VEVENT")[0]
    event.add("RRULE", {"FREQ": "YEARLY"})
    calendar.put(item.uid, document.to_ical())
    report = run(config)
    assert report.skipped >= 1
    assert "生日" not in markdown(schedule)


def test_update_preserves_calendar_only_properties(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    href, (body, etag) = next(
        (href, value) for href, value in calendar.items.items() if "周会".encode() in value[0]
    )
    document = Calendar.from_ical(body)
    event = document.walk("VEVENT")[0]
    event.add("LOCATION", "会议室 A")
    from icalendar import Alarm

    alarm = Alarm()
    alarm.add("ACTION", "DISPLAY")
    alarm.add("TRIGGER", timedelta(minutes=-10))
    event.add_component(alarm)
    calendar.put(Path(href).stem, document.to_ical(), etag=etag)
    path = next((schedule / "work").rglob("*.md"))
    path.write_text(path.read_text(encoding="utf-8").replace("周会", "周会改"), encoding="utf-8")
    run(config)
    updated = Calendar.from_ical(calendar.items[href][0]).walk("VEVENT")[0]
    assert str(updated.get("LOCATION")) == "会议室 A"
    assert updated.walk("VALARM")
    assert str(updated.get("SUMMARY")) == "周会改"


def test_empty_calendar_does_not_wipe_the_schedule(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    calendar.items.clear()
    report = run(config)
    assert not report.ok
    assert "calendar resources: 0" in " ".join(report.errors)
    assert "周会" in markdown(schedule)


def test_unreadable_resource_does_not_delete_the_line(
    schedule: Path, calendar: FakeCalDAV, tmp_path: Path
) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    href, (body, etag) = next(iter(calendar.items.items()))
    calendar.items[href] = (b"BEGIN:VCALENDAR\nBROKEN", etag)
    report = run(config)
    assert report.errors
    assert "周会" in markdown(schedule) or "评审" in markdown(schedule)


def test_recurring_remote_edit_does_not_delete_the_line(
    schedule: Path, calendar: FakeCalDAV, tmp_path: Path
) -> None:
    config = make_config(schedule, calendar, tmp_path)
    run(config)
    href, (body, etag) = next(iter(calendar.items.items()))
    document = Calendar.from_ical(body)
    event = document.walk("VEVENT")[0]
    event.add("RRULE", {"FREQ": "DAILY"})
    calendar.items[href] = (document.to_ical(), etag)
    report = run(config)
    assert report.skipped >= 1
    assert "周会" in markdown(schedule) or "评审" in markdown(schedule)
