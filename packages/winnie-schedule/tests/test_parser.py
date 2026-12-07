"""The parser: day sections, event grammar, tags and lossless round-tripping."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from winnie_schedule.model import DAY_SCOPE, WEEK_SCOPE
from winnie_schedule.parser import ParseError, parse_file, parse_week

from .conftest import WEEK_TEXT, write_week


def test_week_header_and_days(week) -> None:
    assert week.title == "周安排 05 - 11"
    assert week.weeks.monday == date(2026, 10, 5)
    assert week.layout == "canonical"
    assert [day.date.isoformat() for day in week.days] == [
        "2026-10-05",
        "2026-10-06",
        "2026-10-07",
        "2026-10-11",
    ]
    assert [day.label for day in week.days] == ["周一", "周二", "周三", "周日"]


def test_week_level_items_are_week_scoped(week) -> None:
    events = week.all_events(WEEK_SCOPE)
    assert [event.text for event in events] == ["**`项目名称`** 开发内容描述", "季度目标对齐全组"]
    assert all(event.date_tag is None for event in events)
    assert events[0].id == "202610-05-11#week#1"


def test_items_under_a_subsection_are_not_events(week) -> None:
    texts = [event.text for event in week.all_events()]
    assert "这不是事件" not in texts


def test_event_fields_and_tags(week) -> None:
    first = week.day(date(2026, 10, 5)).events[0]
    assert first.id == "202610-05-11#10/05#1"
    assert first.date_tag == "10/05"
    assert first.every is True
    assert first.time_range == "09:30~10:30"
    assert first.done is False
    assert first.text == "值班巡检（上午）"

    single = week.day(date(2026, 10, 6)).events[0]
    assert (single.start, single.end) == ("12:00", None)
    assert single.time_range == "12:00"

    tagged = week.day(date(2026, 10, 11)).events[0]
    assert tagged.tags == ("newapi",)
    assert tagged.text == "标签在日期之后"


def test_progress_state_is_read_from_the_checkbox(week) -> None:
    done = week.day(date(2026, 10, 5)).events[1]
    assert done.done is True
    assert done.text.startswith("已完成事项")


def test_nested_lines_belong_to_their_event(week) -> None:
    event = week.day(date(2026, 10, 5)).events[1]
    assert len(event.lines) == 3
    assert "子条目属于上一行" in event.lines[1]
    # The nested checkbox is content, not an event of its own.
    assert len(week.day(date(2026, 10, 5)).events) == 2


def test_a_fenced_block_belongs_to_its_event(week) -> None:
    event = week.day(date(2026, 10, 6)).events[1]
    assert len(event.lines) == 5
    assert any("echo hi" in line for line in event.lines)
    assert week.day(date(2026, 10, 6)).events[1].line_end == event.line_start + 5


def test_links_to_sibling_notes_are_extracted(week) -> None:
    event = week.day(date(2026, 10, 5)).events[1]
    links = event.to_dict()["links"]
    assert links == [{"text": "记录", "target": "20261005-notes.md"}]


def test_round_trip_is_byte_identical(week) -> None:
    assert week.render() == WEEK_TEXT


def test_parse_rejects_crlf(tmp_path: Path) -> None:
    path = tmp_path / "202610-05-11.md"
    with pytest.raises(ParseError):
        parse_week(path, "# 周安排 05 - 11\r\n")


def test_parse_rejects_a_name_that_is_not_a_week(tmp_path: Path) -> None:
    with pytest.raises(ParseError):
        parse_week(tmp_path / "20261005-notes.md", "# x\n")


def test_a_legacy_file_has_no_day_sections(tmp_path: Path) -> None:
    text = "# 周安排 01 - 07\n\n## 开发\n\n-   [x] **04/01** DNS 缓存问题\n"
    week = parse_week(tmp_path / "201904-01-07.md", text)
    assert week.layout == "legacy"
    assert week.editable is False
    assert [event.text for event in week.all_events()] == ["**04/01** DNS 缓存问题"]


def test_mismatched_event_date_produces_a_warning(tmp_path: Path) -> None:
    text = (
        "# 周安排 05 - 11\n\n"
        "### 10/05 周一\n\n"
        "-   [ ] `10/06` 记错日期的事项\n"
    )
    week = parse_week(tmp_path / "202610-05-11.md", text)
    assert any("`10/06`" in warning for warning in week.warnings)
    # The event still belongs to the section it was written in.
    assert week.day(date(2026, 10, 5)).events[0].day == date(2026, 10, 5)


def test_wrong_weekday_in_the_heading_produces_a_warning(tmp_path: Path) -> None:
    text = "# 周安排 05 - 11\n\n### 10/05 周三\n"
    week = parse_week(tmp_path / "202610-05-11.md", text)
    assert any("周三" in warning for warning in week.warnings)


def test_day_heading_outside_the_week_produces_a_warning(tmp_path: Path) -> None:
    text = "# 周安排 05 - 11\n\n### 11/20 周五\n"
    week = parse_week(tmp_path / "202610-05-11.md", text)
    assert week.days[0].date == date(2026, 11, 20)
    assert week.warnings


def test_an_unrelated_bullet_is_not_an_event(tmp_path: Path) -> None:
    text = "# 周安排 05 - 11\n\n## 周末总结\n\n- 一个普通列表项\n"
    week = parse_week(tmp_path / "202610-05-11.md", text)
    assert week.all_events() == []


def test_parse_file_matches_parse_week(week_path: Path) -> None:
    assert parse_file(week_path).render() == week_path.read_text(encoding="utf-8")


def test_a_note_is_the_continuation_block_without_its_indent(week) -> None:
    """The nested list under an event is its note, dedented to Markdown."""
    event = week.day(date(2026, 10, 5)).events[1]
    assert event.note == "-   子条目属于上一行\n-   [ ] 子条目里的复选框不是事件"


def test_a_fenced_block_survives_as_markdown(week) -> None:
    event = week.day(date(2026, 10, 6)).events[1]
    assert event.note == "```sh\necho hi\n```"


def test_an_event_without_continuations_has_no_note(week) -> None:
    assert week.day(date(2026, 10, 5)).events[0].note == ""


def test_note_is_in_the_payload_even_without_raw_lines(week) -> None:
    payload = week.day(date(2026, 10, 5)).to_dict(include_lines=False)
    second = payload["events"][1]
    assert "lines" not in second
    assert second["note"].startswith("-   子条目属于上一行")


def test_blank_lines_inside_a_note_stay_paragraph_breaks(tmp_path: Path) -> None:
    """The reported shape: one line, a blank, then a summary with a list."""
    text = (
        "# 周安排 05 - 11\n\n"
        "### 10/05 周一\n\n"
        "-   [ ] `10/05` [newapi 开发] 所有更新都已经推送到两个平台了。\n"
        "\n"
        "    总结：\n"
        "\n"
        "    1. token 平台启用新的首页。\n"
        "\n"
        "    2. 两个平台都加上企业微信联系人二维码。\n"
    )
    week = parse_week(tmp_path / "202610-05-11.md", text)
    event = week.day(date(2026, 10, 5)).events[0]
    assert event.text == "所有更新都已经推送到两个平台了。"
    assert event.note == (
        "总结：\n"
        "\n"
        "1. token 平台启用新的首页。\n"
        "\n"
        "2. 两个平台都加上企业微信联系人二维码。"
    )
    # The source lines stay untouched: only the view loses the indent.
    assert event.lines[1] == ""
    assert event.lines[2] == "    总结："


def test_uid_marker_is_stripped_from_the_text(week_path: Path) -> None:
    text = week_path.read_text(encoding="utf-8").replace(
        "-   [ ] `10/06` [12:00] 单点时间",
        "-   [ ] `10/06` [12:00] 单点时间 <!-- winnie:uid=0f3c1e5a-6b2d-4c9e-8a71-2d4f6b8c0a11 -->",
    )
    week_path.write_text(text, encoding="utf-8")
    event = parse_file(week_path).day(date(2026, 10, 6)).events[0]
    assert event.text == "单点时间"
    assert event.uid == "0f3c1e5a-6b2d-4c9e-8a71-2d4f6b8c0a11"
    payload = event.to_dict()
    assert payload["uid"] == event.uid
    assert "winnie:uid" not in payload["text"]


def test_a_comment_that_is_not_at_the_end_is_not_a_uid(week_path: Path) -> None:
    text = week_path.read_text(encoding="utf-8").replace(
        "-   [ ] `10/06` [12:00] 单点时间",
        "-   [ ] `10/06` [12:00] 单点时间 <!-- winnie:uid=0123456789abcdef --> 之后的文字",
    )
    week_path.write_text(text, encoding="utf-8")
    event = parse_file(week_path).day(date(2026, 10, 6)).events[0]
    assert event.uid is None
    assert "winnie:uid" in event.text


def test_a_line_as_long_as_a_paragraph_is_reported_once(schedule_root: Path) -> None:
    long_text = "很长的正文" * 30
    text = WEEK_TEXT.replace(
        "-   [x] `10/05` 已完成事项 [记录](20261005-notes.md)",
        f"-   [x] `10/05` {long_text}",
    )
    week = parse_file(write_week(schedule_root, text, date(2026, 10, 5)))
    long_warnings = [warning for warning in week.warnings if "longer than" in warning]
    assert len(long_warnings) == 1
    assert "1 event(s)" in long_warnings[0]
    assert str(len(long_text)) in long_warnings[0]


def test_a_short_summary_raises_no_length_warning(week) -> None:
    assert not [warning for warning in week.warnings if "longer than" in warning]
