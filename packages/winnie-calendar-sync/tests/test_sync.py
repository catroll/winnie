"""End-to-end engine tests against a real HTTP CalDAV shape."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from icalendar import Alarm, Calendar

from winnie_calendar_sync.caldav import CalDAVClient
from winnie_calendar_sync.canonical import Item, from_component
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


def test_first_run_pushes_active_day_items(schedule: Path, calendar: FakeCalDAV, tmp_path: Path) -> None:
    config = make_config(schedule, calendar, tmp_path)
    report = run(config)
    assert report.ok, report.errors
    assert report.pushed == 3
    assert len(calendar.items) == 3
    text = markdown(schedule)
    assert text.count("winnie:uid=") == 3
    assert "普通任务" in text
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
    assert [kind for kind, _ in calendar.requests[before:]] == ["PROPFIND", "PROPFIND", "GET", "GET", "GET"]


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
    assert report.pushed == 3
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


def _priority_week(root: Path, *, done: bool = False) -> tuple[Path, date]:
    monday = date.today() - timedelta(days=date.today().weekday())
    marker = "x" if done else " "
    write_week(
        root,
        monday,
        {0: [f"- [{marker}] `{monday:%m/%d}` ![重点] 残联补贴申请"]},
    )
    return next((root / "work").rglob("*.md")), monday


def test_a_marked_plan_is_mirrored_with_two_absolute_alarms(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    _priority_week(root)
    config = make_config(root, calendar, tmp_path)

    report = run(config)

    assert report.ok, report.errors
    assert report.pushed == 1
    body = next(iter(calendar.items.values()))[0]
    assert b"X-WINNIE-PRIORITY:TRUE" in body
    assert body.count(b"BEGIN:VALARM") == 2
    assert body.count(b"X-WINNIE-ALARM:TRUE") == 2
    # Durations, not absolute times: the client maps these to the right local
    # wall clock (20:00 the day before, 09:00 on the day).
    assert b"TRIGGER:-PT4H" in body
    assert b"TRIGGER:PT9H" in body
    # The badge is schedule notation, not part of the calendar summary.
    assert "![重点]" not in body.decode()
    assert "残联补贴申请" in body.decode()
    item = from_component(
        Calendar.from_ical(body).walk("VEVENT")[0],
        timezone=ZoneInfo("Asia/Shanghai"),
        default_duration_minutes=30,
    )
    assert item.priority is True


def test_ticking_the_plan_removes_only_the_bridge_alarms(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    path, monday = _priority_week(root)
    config = make_config(root, calendar, tmp_path)
    run(config)

    # A reminder the owner set on the phone has no X-WINNIE-ALARM and must stay.
    href, (body, etag) = next(iter(calendar.items.items()))
    document = Calendar.from_ical(body)
    event = document.walk("VEVENT")[0]
    foreign = Alarm()
    foreign.add("ACTION", "DISPLAY")
    foreign.add("DESCRIPTION", "手机自设提醒")
    foreign.add("TRIGGER", timedelta(minutes=-10))
    event.add_component(foreign)
    calendar.put(Path(href).stem, document.to_ical(), etag=etag)
    run(config)

    path.write_text(path.read_text(encoding="utf-8").replace("- [ ]", "- [x]", 1), encoding="utf-8")
    report = run(config)

    assert report.ok, report.errors
    body = next(iter(calendar.items.values()))[0]
    assert b"X-WINNIE-ALARM:TRUE" not in body
    assert b"BEGIN:VALARM" in body  # the owner's alarm survived
    assert b"X-WINNIE-DONE:TRUE" in body


def test_removing_the_badge_keeps_the_event_and_drops_its_alarms(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    path, _ = _priority_week(root)
    config = make_config(root, calendar, tmp_path)
    run(config)

    path.write_text(path.read_text(encoding="utf-8").replace("![重点] ", ""), encoding="utf-8")
    report = run(config)

    assert report.pushed == 1
    body = next(iter(calendar.items.values()))[0]
    assert b"X-WINNIE-PRIORITY:FALSE" in body
    assert b"X-WINNIE-ALARM:TRUE" not in body
    assert "残联补贴申请" in markdown(root)


def test_a_plan_ticked_before_its_first_sync_creates_no_event(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    _priority_week(root, done=True)
    config = make_config(root, calendar, tmp_path)

    report = run(config)

    assert report.ok, report.errors
    assert report.pushed == 0
    assert report.skipped == 0
    assert calendar.items == {}
    assert "winnie:uid" not in markdown(root)


def test_an_old_ticked_plan_is_left_untouched(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    old_monday = date(2024, 1, 1)
    write_week(
        root,
        old_monday,
        {0: [f"- [x] `{old_monday:%m/%d}` ![重点] 两年前已完成的事"]},
    )
    config = make_config(root, calendar, tmp_path)

    report = run(config)

    assert report.ok, report.errors
    assert calendar.items == {}
    assert "winnie:uid" not in markdown(root)


def test_placeholders_and_routines_are_not_calendar_items(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(
        root,
        monday,
        {
            0: [
                f"- [ ] `{monday:%m/%d}` xxx",
                f"- [ ] `{monday:%m/%d}` [每天] 值班巡检",
                f"- [ ] `{monday:%m/%d}` [周一] 周会",
                f"- [ ] `{monday:%m/%d}` 真任务",
            ]
        },
    )
    report = run(make_config(root, calendar, tmp_path))

    assert report.ok, report.errors
    assert report.pushed == 1
    assert len(calendar.items) == 1
    text = markdown(root)
    assert text.count("winnie:uid=") == 1
    assert "真任务" in text


def test_a_distant_remote_event_gets_a_week_skeleton(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    from winnie_schedule import layout

    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
    day = date.today() + timedelta(weeks=20)
    uid = "88888888-8888-4888-8888-888888888888"
    item = Item(uid=uid, date=day, summary="远期事项", all_day=True)
    calendar.put(
        uid,
        build_calendar(
            item,
            timezone=ZoneInfo("Asia/Shanghai"),
            default_duration_minutes=30,
            done_policy="keep",
        ),
    )

    report = run(make_config(root, calendar, tmp_path))

    assert report.ok, report.errors
    path = layout.week_path(root, day)
    assert path.is_file()
    assert "远期事项" in path.read_text(encoding="utf-8")


def test_tag_routing_excludes_and_includes(tmp_path: Path) -> None:
    from tests.conftest import FakeCalDAV

    normal = "99999999-9999-4999-8999-999999999999"
    phone = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    week = {
        0: [
            f"- [ ] `01/01` 普通任务 <!-- winnie:uid={normal} -->",
            f"- [ ] `01/01` [手机] 手机项 <!-- winnie:uid={phone} -->",
        ]
    }
    main_root = tmp_path / "main"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(main_root, monday, week)
    main_calendar = FakeCalDAV()
    try:
        report = run(
            make_config(
                main_root, main_calendar, tmp_path, exclude_tag="手机"
            )
        )
        assert report.ok, report.errors
        assert report.pushed == 1
        summaries = [body.decode() for body, _ in main_calendar.items.values()]
        assert any("普通任务" in body for body in summaries)
        assert not any("手机项" in body for body in summaries)
    finally:
        main_calendar.close()

    mirror_root = tmp_path / "mirror"
    write_week(mirror_root, monday, week)
    mirror_calendar = FakeCalDAV()
    try:
        report = run(
            make_config(
                mirror_root,
                mirror_calendar,
                tmp_path,
                include_tag="手机",
            )
        )
        assert report.ok, report.errors
        assert report.pushed == 1
        summaries = [body.decode() for body, _ in mirror_calendar.items.values()]
        assert any("手机项" in body for body in summaries)
        assert not any("普通任务" in body for body in summaries)
    finally:
        mirror_calendar.close()


def test_a_mirror_import_stamps_the_phone_tag(tmp_path: Path) -> None:
    from tests.conftest import FakeCalDAV

    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
    calendar = FakeCalDAV()
    try:
        uid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        item = Item(uid=uid, date=monday + timedelta(days=1), summary="Ubuntu 建到镜像", all_day=True)
        calendar.put(
            uid,
            build_calendar(
                item,
                timezone=ZoneInfo("Asia/Shanghai"),
                default_duration_minutes=30,
                done_policy="keep",
            ),
        )
        report = run(
            make_config(
                root,
                calendar,
                tmp_path,
                include_tag="手机",
                import_tag="手机",
            )
        )
        assert report.ok, report.errors
        assert "手机" in markdown(root)
        assert "Ubuntu 建到镜像" in markdown(root)
    finally:
        calendar.close()


def test_a_priority_event_carries_a_portable_title_and_property() -> None:
    from winnie_calendar_sync.canonical import from_component

    item = Item(
        uid="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        date=date(2026, 12, 26),
        summary="残联补贴申请",
        all_day=True,
        priority=True,
    )
    body = build_calendar(
        item,
        timezone=ZoneInfo("Asia/Shanghai"),
        default_duration_minutes=30,
        done_policy="keep",
    )
    assert "SUMMARY:【重点】残联补贴申请" in body.decode()
    assert "PRIORITY:1" in body.decode()
    assert "重点" in body.decode()

    parsed = from_component(
        Calendar.from_ical(body).walk("VEVENT")[0],
        timezone=ZoneInfo("Asia/Shanghai"),
        default_duration_minutes=30,
    )
    assert parsed.priority is True
    assert parsed.summary == "残联补贴申请"


def test_series_occurrences_stay_out_of_the_mirror(tmp_path: Path) -> None:
    from tests.conftest import FakeCalDAV

    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    normal = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
    series = "ffffffff-ffff-4fff-8fff-ffffffffffff"
    write_week(
        root,
        monday,
        {
            0: [
                f"- [ ] `{monday:%m/%d}` [手机] 普通手机事件 <!-- winnie:uid={normal} -->",
                f"- [ ] `{monday:%m/%d}` [手机] [系列实例] 系列实例行 <!-- winnie:uid={series} -->",
            ]
        },
    )
    calendar = FakeCalDAV()
    try:
        report = run(
            make_config(
                root,
                calendar,
                tmp_path,
                include_tag="手机",
                exclude_tag="系列实例",
            )
        )
        assert report.ok, report.errors
        assert report.pushed == 1
        body = next(iter(calendar.items.values()))[0].decode()
        assert "普通手机事件" in body
        assert "系列实例行" not in body
    finally:
        calendar.close()


def test_a_one_way_collection_does_not_import_remote_only_events(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
    uid = "12121212-1212-4212-8212-121212121212"
    item = Item(uid=uid, date=monday, summary="Ubuntu 写入镜像", all_day=True)
    calendar.put(
        uid,
        build_calendar(
            item,
            timezone=ZoneInfo("Asia/Shanghai"),
            default_duration_minutes=30,
            done_policy="keep",
        ),
    )

    report = run(make_config(root, calendar, tmp_path, one_way=True))

    assert report.ok, report.errors
    assert "Ubuntu 写入镜像" not in markdown(root)


def test_a_one_way_collection_restores_local_edits_and_deleted_events(
    tmp_path: Path, calendar: FakeCalDAV
) -> None:
    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    uid = "34343434-3434-4434-8434-343434343434"
    write_week(
        root,
        monday,
        {0: [f"- [ ] `{monday:%m/%d}` [手机] 给妈妈打电话 <!-- winnie:uid={uid} -->"]},
    )
    config = make_config(root, calendar, tmp_path, one_way=True)
    run(config)
    href, (body, etag) = next(iter(calendar.items.items()))

    document = Calendar.from_ical(body)
    document.walk("VEVENT")[0].pop("SUMMARY")
    document.walk("VEVENT")[0].add("SUMMARY", "Ubuntu 改名")
    calendar.put(Path(href).stem, document.to_ical(), etag=etag)
    report = run(config)
    assert report.ok, report.errors
    assert "给妈妈打电话" in markdown(root)
    assert "Ubuntu 改名" not in markdown(root)
    assert "给妈妈打电话" in next(iter(calendar.items.values()))[0].decode()

    # A remote deletion is a client mistake in a projection: recreate it.
    calendar.items.clear()
    report = run(config)
    assert report.ok, report.errors
    assert calendar.items
