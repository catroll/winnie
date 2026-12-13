"""Export the WLB schedule to GitPIM, with a state table and a delete guard.

This is the write half of phase 6.2/6.3. It only exports: a line in the week
file becomes an event in the mapped GitPIM calendar, keyed by the
``winnie-uid:`` tag. Importing GitPIM edits back into Markdown is the next
slice; until it lands, GitPIM is a writable viewer, not a peer.

The guard is the same shape as the CalDAV bridge: a cycle that would delete
more than three events, more than 20% of a collection of ten or more, or
anything when the schedule selection is empty, deletes nothing.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from winnie_schedule import editor
from winnie_schedule.lock import tree_lock
from winnie_schedule.parser import parse_file

from .canonical import PRIORITY_PREFIX, Item, add_minutes, markdown_time, split_priority_prefix
from .gitpim import GitPimClient, GitPimError, PimEvent, select_items
from .weeks import ensure_week

UID_TAG = "winnie-uid:"
PRIORITY_TAG = "winnie-priority"
DONE_TAG = "winnie-done"
CALENDARS = ("personal", "work", "family")
CALENDAR_TAG_PREFIX = "gitpim-"


def calendar_tag(calendar: str) -> str:
    return f"{CALENDAR_TAG_PREFIX}{calendar}"


def calendar_for_item(item: Item, default: str) -> str:
    """Honour a `gitpim-<calendar>` tag, otherwise use the default."""
    for tag in item.tags:
        if tag.startswith(CALENDAR_TAG_PREFIX):
            name = tag[len(CALENDAR_TAG_PREFIX):]
            if name in CALENDARS:
                return name
    return default


def item_from_event(event: PimEvent) -> Item:
    summary, prefixed = split_priority_prefix(event.title)
    tags = tuple(tag for tag in event.visible_tags if tag != "重点")
    return Item(
        uid=event.uid,
        date=event.date,
        summary=summary,
        note=event.body,
        tags=tags,
        done=event.done,
        priority=event.priority or prefixed or "重点" in event.tags,
        all_day=event.all_day,
        start=event.start or None,
        end=event.end or None,
    )


def payload_from_item(
    item: Item, *, calendar: str, timezone: str, default_duration_minutes: int = 30
) -> dict:
    tags = [f"{UID_TAG}{item.uid}", *item.tags]
    if item.priority:
        tags.append("重点")
        tags.append(PRIORITY_TAG)
    if item.done:
        tags.append(DONE_TAG)
    if item.all_day:
        start = item.date.isoformat()
        end = (item.date + timedelta(days=1)).isoformat()
    else:
        if item.start is None:
            raise ValueError("a timed item needs a start")
        start = f"{item.date.isoformat()}T{item.start}:00"
        end_clock = item.end or add_minutes(item.start, default_duration_minutes)
        end = f"{item.date.isoformat()}T{end_clock}:00"
    return {
        "title": f"{PRIORITY_PREFIX}{item.summary}" if item.priority else item.summary,
        "calendar": calendar,
        "all_day": item.all_day,
        "start": start,
        "end": end,
        "timezone": timezone,
        "tags": tags,
        "body": item.note,
    }


def _same(left: Item, right: Item) -> bool:
    a, b = left.payload(), right.payload()
    a["tags"] = sorted(a["tags"])
    b["tags"] = sorted(b["tags"])
    return a == b


class PimState:
    """One row per WLB UID: the GitPIM event id and the last agreed payload."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS links ("
            " uid TEXT PRIMARY KEY, event_id TEXT NOT NULL, base TEXT NOT NULL,"
            " updated_at TEXT NOT NULL)"
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def event_id(self, uid: str) -> str:
        row = self.connection.execute(
            "SELECT event_id FROM links WHERE uid = ?", (uid,)
        ).fetchone()
        return str(row["event_id"]) if row else ""

    def save(self, uid: str, event_id: str, base: Item) -> None:
        self.connection.execute(
            "INSERT INTO links (uid, event_id, base, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(uid) DO UPDATE SET event_id = excluded.event_id,"
            " base = excluded.base, updated_at = excluded.updated_at",
            (uid, event_id, json.dumps(base.payload(), ensure_ascii=False),
             datetime.now().isoformat(timespec="seconds")),
        )
        self.connection.commit()

    def load(self, uid: str) -> Item | None:
        row = self.connection.execute(
            "SELECT base FROM links WHERE uid = ?", (uid,)
        ).fetchone()
        if not row:
            return None
        try:
            return Item.from_dict(json.loads(row["base"]))
        except (ValueError, KeyError, TypeError):
            return None

    def delete(self, uid: str) -> None:
        self.connection.execute("DELETE FROM links WHERE uid = ?", (uid,))
        self.connection.commit()


@dataclass
class PimReport:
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


def export(
    root: Path,
    client: GitPimClient,
    *,
    since: date,
    until: date,
    state_path: Path,
    calendar: str = "work",
    timezone: str = "Asia/Shanghai",
    apply: bool = False,
    approve_deletions: bool = False,
    max_deletions: int = 3,
    max_fraction: float = 0.2,
) -> PimReport:
    """Plan or apply WLB -> GitPIM. Returns what happened, never raises per item."""
    zone = ZoneInfo(timezone)
    with tree_lock(root):
        selection = select_items(root, since=since, until=until)
        remote = client.events(since=since, until=until)
    report = PimReport(skipped=len(selection.unpaired))
    state = PimState(state_path)
    try:
        by_uid = {event.uid: event for event in remote if event.uid}
        by_id = {event.id: event for event in remote}
        for item in selection.items:
            event = by_uid.get(item.uid)
            if event is None:
                known = by_id.get(state.event_id(item.uid))
                event = known if known is not None else None
            desired = payload_from_item(
                item,
                calendar=calendar_for_item(item, calendar),
                timezone=timezone,
            )
            known_id = state.event_id(item.uid)
            try:
                if event is None and known_id:
                    # The event was deleted in GitPIM. Recreating it would
                    # resurrect a deletion and fight the owner; leaving the
                    # line alone is the safe half until deletion import lands.
                    report.skipped += 1
                    report.actions.append(
                        {"action": "remote-missing", "uid": item.uid}
                    )
                    continue
                if event is None:
                    report.actions.append(
                        {"action": "create", "uid": item.uid, "summary": item.summary}
                    )
                    if apply:
                        created = client.create(desired)
                        state.save(item.uid, created.id, item)
                    report.created.append(item.uid)
                    continue
                remote_item = item_from_event(event)
                base = state.load(item.uid)
                if base is None:
                    # State loss: rebase on the remote side instead of
                    # overwriting an edit the import half has not seen.
                    if apply:
                        state.save(item.uid, event.id, remote_item)
                    continue
                local_changed = not _same(item, base)
                remote_changed = not _same(remote_item, base)
                if local_changed:
                    report.actions.append(
                        {"action": "update", "uid": item.uid, "summary": item.summary}
                    )
                    if apply:
                        updated = client.update(event.id, desired)
                        state.save(item.uid, updated.id, item)
                    report.updated.append(item.uid)
                elif not remote_changed and not _same(remote_item, item):
                    # Same base, different representations: nothing to write.
                    continue
            except (GitPimError, ValueError) as exc:
                report.errors.append(f"{item.uid}: {exc}")
        alive = {item.uid for item in selection.items}
        stale = [event for event in remote if event.uid and event.uid not in alive]
        tagged = [event for event in remote if event.uid]
        guarded = (
            bool(stale)
            and not approve_deletions
            and (
                not selection.items
                or len(stale) > max_deletions
                or (len(tagged) >= 10 and len(stale) / len(tagged) > max_fraction)
            )
        )
        if guarded:
            report.held = [event.uid for event in stale]
            report.errors.append(
                f"deletion guard: {len(stale)} of {len(tagged)} tagged events; "
                "nothing was deleted (run with --approve-deletions)"
            )
        else:
            for event in stale:
                report.actions.append(
                    {"action": "delete", "uid": event.uid, "id": event.id}
                )
                try:
                    if apply:
                        client.delete(event.id)
                        state.delete(event.uid)
                    report.deleted.append(event.uid)
                except GitPimError as exc:
                    report.errors.append(f"{event.uid}: {exc}")
    finally:
        state.close()
    return report


__all__ = ["PimReport", "PimState", "export", "item_from_event", "payload_from_item"]


@dataclass
class ImportReport:
    adopted: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "adopted": self.adopted,
            "updated": self.updated,
            "held": self.held,
            "skipped": self.skipped,
            "errors": self.errors,
            "actions": self.actions,
            "ok": self.ok,
        }


def _markdown_text(item: Item) -> str:
    summary = item.summary or "未命名日程"
    return f"![重点] {summary}" if item.priority else summary


def _find_event(week, uid: str):
    for event in week.all_events():
        if event.uid == uid:
            return event
    return None


def import_from_gitpim(
    root: Path,
    client: GitPimClient,
    *,
    since: date,
    until: date,
    state_path: Path,
    calendar: str = "work",
    timezone: str = "Asia/Shanghai",
    apply: bool = False,
    limit: int = 10,
) -> ImportReport:
    """Plan or apply GitPIM -> WLB.

    Only two shapes are imported: an untagged event in the mapped calendar is
    adopted as a new `[日程]` line (capped at ``limit`` per cycle), and an edit
    to a tagged event is applied when the local side is still at the last
    agreed base. A local edit wins; the export half pushes it. A date move is
    held rather than spliced across week files.
    """
    report = ImportReport()
    with tree_lock(root):
        selection = select_items(root, since=since, until=until)
        remote = client.events(since=since, until=until)
        local = {item.uid: item for item in selection.items}
        state = PimState(state_path)
        try:
            for event in remote:
                if event.rrule or "winnie-series" in event.tags:
                    report.skipped += 1
                    continue
                if not event.uid:
                    if len(report.adopted) >= limit:
                        report.skipped += 1
                        continue
                    if not (since <= event.date <= until):
                        report.skipped += 1
                        continue
                    week_path = ensure_week(root, event.date)
                    uid = str(uuid.uuid4())
                    item = replace(item_from_event(event), uid=uid)
                    source = calendar_tag(event.calendar) if event.calendar in CALENDARS else ""
                    if source and source not in item.tags:
                        item = replace(item, tags=(*item.tags, source))
                    report.actions.append(
                        {"action": "import-create", "uid": uid, "summary": item.summary}
                    )
                    if apply:
                        week = parse_file(week_path)
                        start, end = markdown_time(
                            item, default_duration_minutes=30
                        )
                        result = editor.add_event(
                            week,
                            text=_markdown_text(item),
                            day=item.date,
                            start=start or "",
                            end=end,
                            tags=("日程", *item.tags),
                            done=item.done,
                            uid=uid,
                        )
                        if item.note and result.event is not None:
                            editor.set_event_note(result.week, result.event.id, item.note)
                        payload = payload_from_item(
                            item,
                            calendar=calendar_for_item(item, event.calendar or calendar),
                            timezone=timezone,
                        )
                        client.update(event.id, payload)
                        state.save(uid, event.id, item)
                    report.adopted.append(uid)
                    continue
                item = local.get(event.uid)
                if item is None:
                    # The line is gone; the export half owns deleting the
                    # remote event. Do not resurrect it here.
                    report.skipped += 1
                    continue
                base = state.load(event.uid)
                remote_item = item_from_event(event)
                if base is None:
                    if apply:
                        state.save(item.uid, event.id, item)
                    continue
                if not _same(item, base):
                    # A local edit wins; export pushes it on its next cycle.
                    continue
                if _same(remote_item, item):
                    continue
                if remote_item.date != item.date:
                    report.held.append(event.uid)
                    continue
                report.actions.append(
                    {"action": "import-update", "uid": event.uid, "summary": remote_item.summary}
                )
                if apply:
                    week_path = ensure_week(root, item.date)
                    week = parse_file(week_path)
                    target = _find_event(week, item.uid)
                    if target is None:
                        report.errors.append(f"{item.uid}: the WLB line disappeared")
                        continue
                    start, end = markdown_time(remote_item, default_duration_minutes=30)
                    desired = list(remote_item.tags)
                    current = list(item.tags)
                    editor.update_event(
                        week,
                        target.id,
                        text=_markdown_text(remote_item),
                        start=start or "",
                        end=end,
                        done=remote_item.done,
                        tags_add=tuple(tag for tag in desired if tag not in current),
                        tags_remove=tuple(tag for tag in current if tag not in desired),
                        note_replace=remote_item.note,
                        uid=item.uid,
                    )
                    state.save(event.uid, event.id, remote_item)
                report.updated.append(event.uid)
        finally:
            state.close()
    return report


__all__ += ["ImportReport", "import_from_gitpim"]
