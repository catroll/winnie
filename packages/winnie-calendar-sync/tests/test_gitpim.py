"""The read-only GitPIM comparison: selection, mapping and diff."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from winnie_calendar_sync.canonical import Item
from winnie_calendar_sync.gitpim import PimEvent, observe, select_items

from .conftest import write_week


def test_selection_keeps_calendar_and_marked_items_and_reports_unpaired(tmp_path: Path) -> None:
    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(
        root,
        monday,
        {
            0: [
                f"- [ ] `{monday:%m/%d}` [日程] 评审 <!-- winnie:uid=11111111-1111-4111-8111-111111111111 -->",
                f"- [ ] `{monday:%m/%d}` ![重点] 未配对的重点 <!-- winnie:uid=22222222-2222-4222-8222-222222222222 -->",
                f"- [ ] `{monday:%m/%d}` ![重点] 还没配对的重点",
                f"- [x] `{monday:%m/%d}` ![重点] 已完成的历史重点",
                f"- [ ] `{monday:%m/%d}` 普通任务",
            ]
        },
    )

    selection = select_items(
        root, since=monday - timedelta(days=1), until=monday + timedelta(days=7)
    )

    assert {item.uid for item in selection.items} == {"11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"}
    assert len(selection.unpaired) == 1
    assert "还没配对的重点" in selection.unpaired[0]


def test_observation_reports_both_directions() -> None:
    item = Item(uid="11111111-1111-4111-8111-111111111111", date=date(2026, 12, 26), summary="本地标题", all_day=True)
    event = PimEvent(
        id="evt_1",
        title="GitPIM 标题",
        date=date(2026, 12, 26),
        all_day=True,
        start="",
        end="",
        timezone="Asia/Shanghai",
        body="",
        tags=("winnie-uid:11111111-1111-4111-8111-111111111111",),
        calendar="work",
    )
    other = PimEvent(
        id="evt_2",
        title="GitPIM 新建",
        date=date(2026, 12, 27),
        all_day=True,
        start="",
        end="",
        timezone="Asia/Shanghai",
        body="",
        tags=("winnie-uid:22222222-2222-4222-8222-222222222222",),
        calendar="work",
    )

    report = observe((item,), [event, other])

    assert [row["uid"] for row in report["would_update"]] == ["11111111-1111-4111-8111-111111111111"]
    assert report["would_update"][0]["fields"]["title"] == ["本地标题", "GitPIM 标题"]
    assert [row["uid"] for row in report["would_import"]] == ["22222222-2222-4222-8222-222222222222"]
    assert report["would_create"] == []


def test_pim_event_reads_all_day_and_timed_starts() -> None:
    all_day = PimEvent.from_api(
        {"id": "a", "title": "全天", "start": "2026-12-26", "end": "2026-12-27", "all_day": True}
    )
    assert all_day.date == date(2026, 12, 26)
    assert all_day.all_day is True and all_day.start == ""

    timed = PimEvent.from_api(
        {
            "id": "b",
            "title": "评审",
            "start": "2026-12-26T15:00:00+08:00",
            "end": "2026-12-26T15:30:00+08:00",
            "all_day": False,
            "tags": ["winnie-uid:u3"],
        }
    )
    assert timed.date == date(2026, 12, 26)
    assert (timed.start, timed.end) == ("15:00", "15:30")
    assert timed.uid == "u3"
