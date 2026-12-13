"""Build and update ``VEVENT`` resources from canonical items."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from icalendar import Alarm, Calendar, Event, Timezone

from .canonical import PRIORITY_PREFIX, Item


class ICSBuildError(ValueError):
    """An existing resource cannot be updated safely."""


def build_calendar(
    item: Item,
    *,
    timezone: ZoneInfo,
    default_duration_minutes: int,
    done_policy: str,
    existing: bytes | None = None,
) -> bytes:
    """Return the complete ``VCALENDAR`` for ``item``.

    With ``existing`` the same component is updated, so alarms, attendees,
    location and any other calendar-owned property survive a Markdown edit.
    """
    calendar, component = _load(existing, uid=item.uid)
    if "PRODID" not in calendar:
        calendar.add("prodid", "-//Winnie//Schedule Sync//EN")
    if "VERSION" not in calendar:
        calendar.add("version", "2.0")

    _set(component, "UID", item.uid)
    summary = f"{PRIORITY_PREFIX}{item.summary}" if item.priority else item.summary
    _set(component, "SUMMARY", summary)
    if item.note:
        _set(component, "DESCRIPTION", item.note)
    else:
        component.pop("DESCRIPTION", None)
    component.pop("CATEGORIES", None)
    categories = list(item.tags)
    if item.priority and "重点" not in categories:
        categories.append("重点")
    if categories:
        component.add("CATEGORIES", categories)
    component.pop("PRIORITY", None)
    if item.priority:
        component.add("PRIORITY", 1)

    component.pop("DTSTART", None)
    component.pop("DTEND", None)
    if item.all_day:
        component.add("DTSTART", item.date)
        component.add("DTEND", item.date + timedelta(days=1))
    else:
        if item.start is None:
            raise ICSBuildError("a timed item needs a start")
        start = _at(item.date, item.start, timezone)
        end = _at(item.date, item.end or item.start, timezone)
        if end <= start:
            raise ICSBuildError("a timed item must end after it starts")
        component.add("DTSTART", start)
        component.add("DTEND", end)

    component.pop("X-WINNIE-DONE", None)
    component.add("X-WINNIE-DONE", "TRUE" if item.done else "FALSE")
    _set(component, "X-WINNIE-PRIORITY", "TRUE" if item.priority else "FALSE")
    _apply_done_policy(component, item, done_policy)
    _apply_priority_alarms(component, item, timezone)

    sequence = component.get("SEQUENCE")
    try:
        next_sequence = int(sequence or 0) + 1
    except (TypeError, ValueError):
        next_sequence = 1
    _set(component, "SEQUENCE", next_sequence)
    now = datetime.now(dt_timezone.utc)
    _set(component, "DTSTAMP", now)
    _set(component, "LAST-MODIFIED", now)
    if "CREATED" not in component:
        component.add("CREATED", now)

    if not item.all_day and not any(
        getattr(sub, "name", "") == "VTIMEZONE" for sub in calendar.subcomponents
    ):
        calendar.subcomponents.insert(
            0,
            Timezone.from_tzinfo(timezone, first_date=date(1990, 1, 1), last_date=date(2100, 1, 1)),
        )
    return calendar.to_ical()


def _load(existing: bytes | None, *, uid: str) -> tuple[Calendar, Event]:
    if existing is None:
        calendar = Calendar()
        component = Event()
        calendar.add_component(component)
        return calendar, component
    try:
        calendar = Calendar.from_ical(existing)
    except Exception as exc:  # icalendar raises several parser types
        raise ICSBuildError(f"cannot parse the existing resource: {exc}") from exc
    for sub in calendar.walk("VEVENT"):
        if str(sub.get("UID") or "").strip() == uid:
            return calendar, sub
    raise ICSBuildError(f"the resource does not contain UID {uid}")


def _set(component, name: str, value) -> None:
    component.pop(name, None)
    component.add(name, value)


def _at(day: date, clock: str, timezone: ZoneInfo) -> datetime:
    hour, minute = (int(part) for part in clock.split(":"))
    return datetime.combine(day, time(hour, minute), tzinfo=timezone)


def _apply_done_policy(component, item: Item, done_policy: str) -> None:
    if done_policy == "keep":
        return
    if done_policy == "cancel":
        _set(component, "STATUS", "CANCELLED" if item.done else "CONFIRMED")
        return
    if done_policy == "transparent":
        _set(component, "TRANSP", "TRANSPARENT" if item.done else "OPAQUE")
        return
    raise ICSBuildError(f"unknown done policy: {done_policy}")


def priority_alarm_offsets(item: Item, timezone: ZoneInfo) -> tuple[timedelta, ...]:
    """The two OS-level alarms for a marked plan, as offsets from DTSTART.

    T-1 at 20:00 and T-0 at 09:00 local. Durations, not absolute date-times:
    DAVx⁵ stores an alarm as minutes relative to the event start, and the
    absolute form sent in UTC was read as a local wall-clock time (a 20:00
    alarm arrived as 12:00 and a 09:00 one as 01:00). A relative trigger is
    what the CalDAV client maps correctly, for an all-day event (midnight) and
    a timed one alike.
    """
    if item.all_day or item.start is None:
        start = datetime.combine(item.date, time(0, 0), tzinfo=timezone)
    else:
        start = _at(item.date, item.start, timezone)
    evening_before = datetime.combine(
        item.date - timedelta(days=1), time(20, 0), tzinfo=timezone
    )
    morning_of = datetime.combine(item.date, time(9, 0), tzinfo=timezone)
    return (evening_before - start, morning_of - start)


def _apply_priority_alarms(component, item: Item, timezone: ZoneInfo) -> None:
    """Replace only the alarms this bridge owns.

    A reminder the owner set on the phone has no ``X-WINNIE-ALARM`` property
    and must survive; ours are removed when the plan is ticked or unmarked so
    a completed plan cannot ring.
    """
    component.subcomponents = [
        sub
        for sub in component.subcomponents
        if not (
            getattr(sub, "name", "") == "VALARM"
            and str(sub.get("X-WINNIE-ALARM") or "").strip().upper()
            in {"TRUE", "1", "YES"}
        )
    ]
    if not item.priority or item.done:
        return
    for offset in priority_alarm_offsets(item, timezone):
        alarm = Alarm()
        alarm.add("ACTION", "DISPLAY")
        alarm.add("DESCRIPTION", "重点计划")
        alarm.add("TRIGGER", offset)
        alarm.add("X-WINNIE-ALARM", "TRUE")
        component.add_component(alarm)
