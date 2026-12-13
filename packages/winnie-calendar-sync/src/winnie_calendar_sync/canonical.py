"""The field set both sides agree on, and the conversions around it."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from winnie_schedule.model import Event

# Tags that describe the schedule itself, never a calendar category.
RESERVED_TAGS = frozenset({"日程", "每天", "重点"})
WEEKDAY_TAGS = frozenset(f"周{name}" for name in "一二三四五六日天")

# The owner's "must not slip" badge lives in the item text, not the tag list.
# It is a reference link with no target, so the general Markdown-link stripper
# would leave it in a calendar SUMMARY.
PRIORITY_MARKER_RE = re.compile(r"!?\[重点\]")
# A portable visual marker: every calendar client shows a summary, while
# Huawei's "重点提醒" flag lives only in its own app database and is not
# transported over CalDAV.
PRIORITY_PREFIX = "【重点】"
PRIORITY_PREFIX_RE = re.compile(r"^\s*(?:【重点】|\[重点\])\s*")
PLACEHOLDER_RE = re.compile(r"^x{2,}$", re.IGNORECASE)
MARKDOWN_LINK_RE = re.compile(r"!?\[(?P<text>[^\]]*)\]\([^)]*\)")
ANGLE_LINK_RE = re.compile(r"<([^>\s]+)>")
INLINE_MARKS_RE = re.compile(r"(\*\*|__|~~|`)")
WHITESPACE_RE = re.compile(r"\s+")


class UnsupportedEvent(ValueError):
    """A calendar event cannot be represented as one week-file line."""


def minutes_between(start: str, end: str) -> int:
    start_h, start_m = (int(part) for part in start.split(":"))
    end_h, end_m = (int(part) for part in end.split(":"))
    return (end_h * 60 + end_m) - (start_h * 60 + start_m)


def add_minutes(clock: str, minutes: int) -> str:
    hour, minute = (int(part) for part in clock.split(":"))
    total = hour * 60 + minute + minutes
    total %= 24 * 60
    return f"{total // 60:02d}:{total % 60:02d}"


def strip_inline_markdown(text: str) -> str:
    """Turn an item's Markdown into a calendar summary.

    The week file remains the formatted record; the calendar gets readable
    plain text. Links keep their label, emphasis and code markers disappear.
    """
    text = PRIORITY_MARKER_RE.sub("", text)
    text = MARKDOWN_LINK_RE.sub(lambda match: match.group("text"), text)
    text = ANGLE_LINK_RE.sub(lambda match: match.group(1), text)
    text = INLINE_MARKS_RE.sub("", text)
    text = text.replace("**", "").replace("__", "")
    return WHITESPACE_RE.sub(" ", text).strip()


def is_priority(text: str) -> bool:
    """True when the item carries the ``![重点]`` badge."""
    return bool(PRIORITY_MARKER_RE.search(text))


def split_priority_prefix(text: str) -> tuple[str, bool]:
    """Strip a leading ``【重点】``/``[重点]`` marker from a calendar title."""
    match = PRIORITY_PREFIX_RE.match(text)
    if match is None:
        return text, False
    return text[match.end():].strip(), True


def is_placeholder(text: str) -> bool:
    """The weekly template's ``xxx`` rows are not real plans."""
    return not text.strip() or bool(PLACEHOLDER_RE.match(text.strip()))


def normalize_tags(tags: object) -> tuple[str, ...]:
    """Keep non-reserved tags in their original order, without duplicates."""
    if tags is None:
        return ()
    if isinstance(tags, str):
        candidates = [part.strip() for part in tags.split(",")]
    else:
        candidates = [str(part).strip() for part in tags]  # type: ignore[union-attr]
    seen: list[str] = []
    for tag in candidates:
        if tag and tag not in RESERVED_TAGS and tag not in WEEKDAY_TAGS and tag not in seen:
            seen.append(tag)
    return tuple(seen)


@dataclass(frozen=True)
class Item:
    """One synced appointment, independent of which side it came from."""

    uid: str
    date: date
    summary: str
    note: str = ""
    tags: tuple[str, ...] = ()
    done: bool = False
    priority: bool = False
    all_day: bool = False
    start: str | None = None
    end: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "uid": self.uid,
            "date": self.date.isoformat(),
            "summary": self.summary,
            "note": self.note,
            "tags": list(self.tags),
            "done": self.done,
            "priority": self.priority,
            "all_day": self.all_day,
            "start": self.start,
            "end": self.end,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, object]) -> "Item":
        return cls(
            uid=str(payload["uid"]),
            date=date.fromisoformat(str(payload["date"])),
            summary=str(payload.get("summary", "")),
            note=str(payload.get("note", "")),
            tags=tuple(str(tag) for tag in payload.get("tags", ())),  # type: ignore[arg-type]
            done=bool(payload.get("done", False)),
            priority=bool(payload.get("priority", False)),
            all_day=bool(payload.get("all_day", False)),
            start=(str(payload["start"]) if payload.get("start") else None),
            end=(str(payload["end"]) if payload.get("end") else None),
        )

    def payload(self) -> dict[str, object]:
        """The comparable fields, with stable representation for tuples."""
        data = self.to_dict()
        data["tags"] = list(self.tags)
        return data

    def with_values(self, values: dict[str, object]) -> "Item":
        return replace(self, **values)  # type: ignore[arg-type]


def from_markdown(event: Event, *, default_duration_minutes: int) -> Item:
    """Map a parsed ``[日程]`` item to the canonical form.

    A single time is a point: its canonical end is start + the default
    duration, so it compares equal to a calendar event of that length.
    """
    assert event.uid, "the caller assigns a UID before mapping"
    assert event.day is not None
    priority = is_priority(event.text)
    summary = strip_inline_markdown(event.text)
    if event.start is None:
        return Item(
            uid=event.uid,
            date=event.day,
            summary=summary,
            note=event.note,
            tags=normalize_tags(event.tags),
            done=event.done,
            priority=priority,
            all_day=True,
        )
    end = event.end or add_minutes(event.start, default_duration_minutes)
    return Item(
        uid=event.uid,
        date=event.day,
        summary=summary,
        note=event.note,
        tags=normalize_tags(event.tags),
        done=event.done,
        priority=priority,
        all_day=False,
        start=event.start,
        end=end,
    )


def from_component(component, *, timezone: ZoneInfo, default_duration_minutes: int) -> Item:
    """Map one ``VEVENT`` to the canonical form, or raise UnsupportedEvent."""
    for marker in ("RRULE", "RDATE", "EXDATE"):
        if component.get(marker):
            raise UnsupportedEvent(f"recurring event ({marker})")
    uid = str(component.get("UID") or "").strip()
    if not uid:
        raise UnsupportedEvent("event has no UID")
    summary, prefixed = split_priority_prefix(
        str(component.get("SUMMARY") or "").strip()
    )
    note = str(component.get("DESCRIPTION") or "").strip()
    tags = normalize_tags(_categories(component))
    done = str(component.get("X-WINNIE-DONE") or "").strip().upper() in {"TRUE", "1", "YES"}
    priority = prefixed or str(component.get("X-WINNIE-PRIORITY") or "").strip().upper() in {
        "TRUE",
        "1",
        "YES",
    } or "重点" in _categories(component)

    start_value = component.decoded("DTSTART")
    if isinstance(start_value, datetime):
        if start_value.tzinfo is None:
            start_value = start_value.replace(tzinfo=timezone)
        local = start_value.astimezone(timezone)
        start = f"{local:%H:%M}"
        end_value = component.decoded("DTEND") if component.get("DTEND") else None
        if end_value is None:
            end = add_minutes(start, default_duration_minutes)
        elif isinstance(end_value, datetime):
            if end_value.tzinfo is None:
                end_value = end_value.replace(tzinfo=timezone)
            end_local = end_value.astimezone(timezone)
            if end_local.date() != local.date():
                raise UnsupportedEvent("event spans more than one day")
            end = f"{end_local:%H:%M}"
        else:
            raise UnsupportedEvent("timed event with a date-only DTEND")
        if minutes_between(start, end) <= 0:
            raise UnsupportedEvent("event ends before it starts")
        return Item(
            uid=uid,
            date=local.date(),
            summary=summary,
            note=note,
            tags=tags,
            done=done,
            priority=priority,
            all_day=False,
            start=start,
            end=end,
        )
    if isinstance(start_value, date):
        end_value = component.decoded("DTEND") if component.get("DTEND") else None
        if isinstance(end_value, date) and end_value > start_value + timedelta(days=1):
            raise UnsupportedEvent("all-day event spans more than one day")
        return Item(
            uid=uid,
            date=start_value,
            summary=summary,
            note=note,
            tags=tags,
            done=done,
            priority=priority,
            all_day=True,
        )
    raise UnsupportedEvent(f"unsupported DTSTART {type(start_value).__name__}")


def _categories(component) -> tuple[str, ...]:
    value = component.get("CATEGORIES")
    if value is None:
        return ()
    values: list[str] = []
    for entry in value if isinstance(value, list) else [value]:
        cats = getattr(entry, "cats", None)
        if cats is not None:
            values.extend(str(cat) for cat in cats)
        else:
            values.extend(str(entry).split(","))
    return tuple(values)


def markdown_time(item: Item, *, default_duration_minutes: int) -> tuple[str | None, str | None]:
    """Render the time tags for a line.

    A duration equal to the default is shown as a point, because that is how
    the owner wrote it and how it reads best; a different duration stays a
    range.
    """
    if item.all_day or item.start is None:
        return None, None
    if item.end is None:
        return item.start, None
    if minutes_between(item.start, item.end) == default_duration_minutes:
        return item.start, None
    return item.start, item.end


def item_time(item: Item) -> tuple[str, ...]:
    """A stable label for logs, e.g. ``09:30~10:30`` or ``all-day``."""
    if item.all_day:
        return ("all-day",)
    return (f"{item.start}~{item.end}" if item.end else str(item.start),)
