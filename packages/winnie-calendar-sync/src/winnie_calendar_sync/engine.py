"""The reconciliation engine: one dedicated CalDAV collection and one schedule tree."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from icalendar import Calendar

from winnie_schedule import editor, layout
from winnie_schedule.editor import ScheduleError
from winnie_schedule.lock import tree_lock
from winnie_schedule.model import DAY_SCOPE, Event
from winnie_schedule.parser import ParseError, parse_file

from .caldav import CalDAVAuthError, CalDAVClient, CalDAVConflict, CalDAVError
from .canonical import (
    Item,
    RESERVED_TAGS,
    WEEKDAY_TAGS,
    UnsupportedEvent,
    add_minutes,
    from_component,
    from_markdown,
    is_placeholder,
    is_priority,
    markdown_time,
)
from .config import RunReport, SyncConfig
from .ics import ICSBuildError, build_calendar
from .state import State
from .weeks import ensure_week

FIELDS = ("summary", "note", "tags", "done", "priority", "date", "start", "end", "all_day")
MARKDOWN_FIELDS = frozenset({"summary", "note", "tags", "done", "priority"})


class SyncError(RuntimeError):
    """The cycle cannot run (tree unreadable, configuration wrong)."""


@dataclass
class Local:
    item: Item
    path: Path
    event_id: str
    lines: tuple[str, ...]


@dataclass
class Remote:
    item: Item
    href: str
    etag: str
    raw: bytes


@dataclass
class Deletion:
    kind: str  # "md" means the Markdown line is gone, "calendar" means the resource is gone
    uid: str
    local: Local | None = None
    remote: Remote | None = None


@dataclass
class Engine:
    config: SyncConfig
    client: CalDAVClient
    state: State
    timezone: ZoneInfo = field(init=False)

    def __post_init__(self) -> None:
        self.timezone = ZoneInfo(self.config.timezone)
        self._unreadable: set[str] = set()

    # ------------------------------------------------------------------ run

    def run(self) -> RunReport:
        report = RunReport(started_at=_now())
        self.client.ensure_collection()
        remotes = self._remote_items(report)
        with tree_lock(self.config.root):
            locals_ = self._local_items(report)
            rows = self.state.links()
            deletions: list[Deletion] = []
            for uid in sorted(set(locals_) | set(remotes) | set(rows)):
                try:
                    self._handle(uid, locals_.get(uid), remotes.get(uid), rows.get(uid), deletions, report)
                except CalDAVAuthError:
                    raise
                except (CalDAVError, ScheduleError, ParseError, UnsupportedEvent, ICSBuildError, ValueError, KeyError) as exc:
                    report.errors.append(f"{uid}: {exc}")
            self._apply_deletions(deletions, rows, report, remote_count=len(remotes))
        report.finished_at = _now()
        self.state.set_meta("last_run", report.to_dict())
        if report.ok:
            self.state.set_meta("last_success_at", report.finished_at)
        return report

    # --------------------------------------------------------------- reading

    def _local_items(self, report: RunReport) -> dict[str, Local]:
        found: dict[str, Local] = {}
        try:
            files = layout.week_files(self.config.root)
        except layout.LayoutError as exc:
            raise SyncError(str(exc)) from exc
        for path in files:
            try:
                week = parse_file(path)
            except ParseError as exc:
                raise SyncError(f"cannot parse {path}: {exc}") from exc
            for event in list(week.all_events(DAY_SCOPE)):
                text = event.text.strip()
                tagged = self.config.scope_tag in event.tags
                priority = is_priority(text)
                if event.day is None or not self._in_window(event.day):
                    continue
                if self.config.exclude_tag and self.config.exclude_tag in event.tags:
                    continue
                if self.config.include_tag and self.config.include_tag not in event.tags:
                    continue
                if is_placeholder(text):
                    continue
                if (event.every or event.weekday_tag) and not (tagged or priority):
                    # A routine without the calendar selector stays a routine;
                    # with [日程]/[重点] it is a real repeated appointment.
                    continue
                if event.done and not event.uid:
                    # A task ticked before it ever reached a calendar has
                    # nothing to maintain; a paired done item still syncs so
                    # its event can follow the completion policy.
                    continue
                if not event.uid:
                    if self.config.dry_run:
                        event.uid = f"dry-{uuid.uuid4()}"
                        report.actions.append(
                            {"action": "would-assign-uid", "path": str(path), "text": event.text}
                        )
                    uid = event.uid or str(uuid.uuid4())
                    if not self.config.dry_run:
                        result = editor.set_event_uid(week, event.id, uid)
                        week = result.week
                        event = result.event or _find_event(week, uid)
                        if event is None:
                            report.errors.append(f"{path}: could not attach a UID to {event.text!r}")
                            continue
                try:
                    item = from_markdown(event, default_duration_minutes=self.config.default_duration_minutes)
                except (AssertionError, ValueError) as exc:
                    report.errors.append(f"{path}: {exc}")
                    continue
                if item.uid in found:
                    report.skipped += 1
                    report.actions.append(
                        {"action": "skip", "path": str(path), "reason": f"duplicate UID {item.uid}"}
                    )
                    continue
                found[item.uid] = Local(item=item, path=path, event_id=event.id, lines=event.lines)
        return found

    def _remote_items(self, report: RunReport) -> dict[str, Remote]:
        try:
            resources = self.client.list_resources()
        except CalDAVAuthError:
            raise
        except CalDAVError as exc:
            raise SyncError(f"calendar unavailable: {exc}") from exc
        found: dict[str, Remote] = {}
        for href, etag in resources.items():
            try:
                raw, current_etag = self.client.get(href)
            except CalDAVError as exc:
                self._unreadable.add(href)
                report.errors.append(f"{href}: {exc}")
                continue
            try:
                calendar = Calendar.from_ical(raw)
            except Exception as exc:
                self._unreadable.add(href)
                report.skipped += 1
                report.errors.append(f"{href}: cannot parse iCalendar: {exc}")
                continue
            components = list(calendar.walk("VEVENT"))
            if len(components) != 1:
                self._unreadable.add(href)
                report.skipped += 1
                report.actions.append({"action": "skip", "href": href, "reason": "not exactly one VEVENT"})
                continue
            try:
                item = from_component(
                    components[0],
                    timezone=self.timezone,
                    default_duration_minutes=self.config.default_duration_minutes,
                )
            except Exception as exc:  # one malformed event must not abort the cycle
                self._unreadable.add(href)
                report.skipped += 1
                report.actions.append({"action": "skip", "href": href, "reason": str(exc)})
                continue
            if item.uid in found:
                self._unreadable.add(href)
                report.skipped += 1
                report.actions.append({"action": "skip", "href": href, "reason": f"duplicate UID {item.uid}"})
                continue
            found[item.uid] = Remote(item=item, href=href, etag=current_etag or etag, raw=raw)
        return found

    # ---------------------------------------------------------- reconciliation

    def _handle(
        self,
        uid: str,
        local: Local | None,
        remote: Remote | None,
        row: dict[str, str] | None,
        deletions: list[Deletion],
        report: RunReport,
    ) -> None:
        if row is None:
            if local and remote:
                if _same(local.item, remote.item):
                    self._remember(local.item, remote, report)
                else:
                    merged = self._merge(local.item, local.item, remote.item, report)
                    self._write_both(local, remote, merged, report)
            elif local:
                self._create_remote(local.item, report)
            elif remote:
                if not self.config.one_way:
                    self._import_remote(remote, report)
            return

        base = Item.from_dict(json.loads(row["base"]))
        if local is None and remote is None:
            self.state.delete(uid)
            return
        if local is None and remote is not None:
            deletions.append(Deletion(kind="md", uid=uid, remote=remote))
            return
        if remote is None and local is not None:
            if row is not None and row["href"] in self._unreadable:
                report.skipped += 1
                return
            if self.config.one_way:
                # A projection ignores a remote deletion: recreate the event
                # from the line rather than deleting the owner's plan.
                self._create_remote(local.item, report)
                return
            deletions.append(Deletion(kind="calendar", uid=uid, local=local))
            return
        assert local is not None and remote is not None

        if self.config.one_way:
            if _same(local.item, remote.item):
                self._remember(local.item, remote, report)
            else:
                etag = self._update_remote(local.item, remote, report)
                if not self.config.dry_run:
                    self.state.save(
                        local.item.uid,
                        href=remote.href,
                        etag=etag or remote.etag,
                        base=local.item,
                    )
                report.pushed += 1
            return

        if _same(local.item, remote.item):
            self._remember(local.item, remote, report)
            return
        local_changed = not _same(local.item, base)
        remote_changed = not _same(remote.item, base)
        if local_changed and not remote_changed:
            etag = self._update_remote(local.item, remote, report)
            if not self.config.dry_run:
                self.state.save(local.item.uid, href=remote.href, etag=etag or remote.etag, base=local.item)
            report.pushed += 1
            return
        if remote_changed and not local_changed:
            if self._apply_remote(local, remote.item, report):
                report.pulled += 1
                self._remember(remote.item, remote, report)
            return
        merged = self._merge(base, local.item, remote.item, report)
        report.merged += 1
        self._write_both(local, remote, merged, report)

    def _merge(self, base: Item, local: Item, remote: Item, report: RunReport) -> Item:
        base_values = base.to_dict()
        local_values = local.to_dict()
        remote_values = remote.to_dict()
        values = dict(base_values)
        for field in FIELDS:
            b = base_values[field]
            l = local_values[field]
            r = remote_values[field]
            l_changed = l != b
            r_changed = r != b
            if l_changed and r_changed:
                if l == r:
                    values[field] = l
                    continue
                winner = "markdown" if field in MARKDOWN_FIELDS else "calendar"
                values[field] = l if winner == "markdown" else r
                if not self.config.dry_run:
                    self.state.conflict(
                        uid=local.uid,
                        field=field,
                        base=b,
                        local=l,
                        remote=r,
                        winner=winner,
                    )
                report.conflicts += 1
            elif l_changed:
                values[field] = l
            elif r_changed:
                values[field] = r
        merged = Item.from_dict(values)
        return _normalize(merged, self.config.default_duration_minutes)

    def _write_both(self, local: Local, remote: Remote, merged: Item, report: RunReport) -> None:
        etag = remote.etag
        if not _same(merged, local.item):
            if not self._apply_remote(local, merged, report):
                return
            report.pulled += 1
        if not _same(merged, remote.item):
            etag = self._update_remote(merged, remote, report)
            report.pushed += 1
        if not self.config.dry_run:
            self.state.save(merged.uid, href=remote.href, etag=etag or remote.etag, base=merged)

    # ------------------------------------------------------------- operations

    def _create_remote(self, item: Item, report: RunReport) -> str:
        if item.priority and item.done:
            # A plan ticked before its first sync has nothing left to alarm;
            # creating a completed event would only add calendar noise.
            report.skipped += 1
            report.actions.append(
                {"action": "skip", "uid": item.uid, "reason": "done priority plan"}
            )
            return ""
        href = self.config.collection + f"{item.uid}.ics"
        report.actions.append({"action": "push-create", "uid": item.uid, "summary": item.summary})
        report.pushed += 1
        if self.config.dry_run:
            return ""
        data = build_calendar(
            item,
            timezone=self.timezone,
            default_duration_minutes=self.config.default_duration_minutes,
            done_policy=self.config.done_policy,
        )
        try:
            _, etag = self.client.put(href, data, create=True)
        except CalDAVConflict as exc:
            report.errors.append(f"{item.uid}: created concurrently ({exc})")
            return ""
        if not etag:
            etag = self.client.get(href)[1]
        self.state.save(item.uid, href=href, etag=etag, base=item)
        return etag

    def _update_remote(self, item: Item, remote: Remote, report: RunReport) -> str:
        report.actions.append({"action": "push-update", "uid": item.uid, "summary": item.summary})
        if self.config.dry_run:
            return remote.etag
        data = build_calendar(
            item,
            timezone=self.timezone,
            default_duration_minutes=self.config.default_duration_minutes,
            done_policy=self.config.done_policy,
            existing=remote.raw,
        )
        _, etag = self.client.put(remote.href, data, etag=remote.etag)
        if not etag:
            etag = self.client.get(remote.href)[1]
        return etag

    def _apply_remote(self, local: Local, item: Item, report: RunReport) -> bool:
        report.actions.append({"action": "pull", "uid": item.uid, "summary": item.summary})
        if self.config.dry_run:
            return True
        week = parse_file(local.path)
        event = _find_event(week, item.uid)
        if event is None:
            raise SyncError(f"{local.path}: UID {item.uid} disappeared during the cycle")
        target_path = self._week_path(item.date)
        if item.date != event.day:
            if target_path is None:
                report.held += 1
                report.actions.append(
                    {"action": "hold", "uid": item.uid, "reason": f"no week file for {item.date}"}
                )
                return False
            if week.path != target_path:
                target = parse_file(target_path)
                editor.move_event_to_week(week, target, event.id, item.date)
                week = parse_file(target_path)
                event = _find_event(week, item.uid)
                if event is None:
                    raise SyncError(f"{target_path}: the moved event disappeared")
            else:
                result = editor.update_event(week, event.id, move_to=item.date)
                week = result.week
                event = _find_event(week, item.uid)
                if event is None:
                    raise SyncError(f"{week.path}: the moved event disappeared")

        start, end = markdown_time(item, default_duration_minutes=self.config.default_duration_minutes)
        desired = list(item.tags)
        current = [tag for tag in event.tags if tag not in RESERVED_TAGS and tag not in WEEKDAY_TAGS]
        add = [tag for tag in desired if tag not in current]
        remove = [tag for tag in current if tag not in desired]
        editor.update_event(
            week,
            event.id,
            text=_markdown_text(item),
            start=start or "",
            end=end,
            done=item.done,
            tags_add=tuple(add),
            tags_remove=tuple(remove),
            uid=item.uid,
            note_replace=item.note,
        )
        return True

    def _import_remote(self, remote: Remote, report: RunReport) -> None:
        item = remote.item
        if not self._in_window(item.date):
            report.skipped += 1
            return
        target_path = self._week_path(item.date)
        if target_path is None:
            report.held += 1
            report.actions.append(
                {"action": "hold", "uid": item.uid, "reason": f"no week file for {item.date}"}
            )
            return
        report.actions.append({"action": "pull-create", "uid": item.uid, "summary": item.summary})
        report.pulled += 1
        if self.config.dry_run:
            return
        week = parse_file(target_path)
        start, end = markdown_time(item, default_duration_minutes=self.config.default_duration_minutes)
        result = editor.add_event(
            week,
            text=_markdown_text(item),
            day=item.date,
            start=start,
            end=end,
            tags=(
                self.config.scope_tag,
                *((self.config.import_tag,) if self.config.import_tag else ()),
                *item.tags,
            ),
            done=item.done,
            uid=item.uid,
        )
        if item.note:
            editor.set_event_note(result.week, result.event.id, item.note) if result.event else None
        self._remember(item, remote, report)

    # --------------------------------------------------------------- deletion

    def _apply_deletions(
        self,
        deletions: list[Deletion],
        rows: dict[str, dict[str, str]],
        report: RunReport,
        *,
        remote_count: int,
    ) -> None:
        if not deletions:
            return
        count = len(deletions)
        fraction = count / max(1, len(rows))
        guarded = (
            not self.config.approve_deletions
            and not self.config.dry_run
            and (
                (remote_count == 0 and bool(rows))
                or count > self.config.max_deletions_per_cycle
                or (len(rows) >= 10 and fraction > self.config.max_deletion_fraction)
            )
        )
        if guarded:
            report.held += count
            report.errors.append(
                f"deletion guard: {count} deletions of {len(rows)} paired items "
                f"(calendar resources: {remote_count}) exceeds "
                f"{self.config.max_deletions_per_cycle} or {self.config.max_deletion_fraction:.0%}; "
                "nothing was deleted (run with --approve-deletions)"
            )
            return
        for deletion in deletions:
            try:
                if deletion.kind == "calendar":
                    self._delete_local(deletion, report)
                else:
                    self._delete_remote(deletion, report)
            except (CalDAVError, ScheduleError) as exc:
                report.errors.append(f"{deletion.uid}: {exc}")

    def _delete_local(self, deletion: Deletion, report: RunReport) -> None:
        assert deletion.local is not None
        report.actions.append({"action": "delete-md", "uid": deletion.uid})
        report.deleted += 1
        if self.config.dry_run:
            return
        self.state.trash(uid=deletion.uid, lines=deletion.local.lines)
        week = parse_file(deletion.local.path)
        event = _find_event(week, deletion.uid)
        if event is None:
            self.state.delete(deletion.uid)
            return
        editor.delete_event(week, event.id)
        self.state.delete(deletion.uid)

    def _delete_remote(self, deletion: Deletion, report: RunReport) -> None:
        assert deletion.remote is not None
        report.actions.append({"action": "delete-calendar", "uid": deletion.uid})
        report.deleted += 1
        if self.config.dry_run:
            return
        self.client.delete(deletion.remote.href, etag=deletion.remote.etag)
        self.state.delete(deletion.uid)

    # ---------------------------------------------------------------- helpers

    def _remember(self, item: Item, remote: Remote, report: RunReport) -> None:
        if self.config.dry_run:
            return
        self.state.save(item.uid, href=remote.href, etag=remote.etag, base=item)

    def _in_window(self, day: date) -> bool:
        today = date.today()
        return today - timedelta(weeks=self.config.window_back_weeks) <= day <= today + timedelta(
            weeks=self.config.window_forward_weeks
        )

    def _week_path(self, day: date) -> Path:
        return ensure_week(self.config.root, day)


def _same(left: Item, right: Item) -> bool:
    return left.payload() == right.payload()


def _markdown_text(item: Item) -> str:
    """The line text: the badge is part of the schedule's own notation."""
    summary = item.summary or "未命名日程"
    return f"![重点] {summary}" if item.priority else summary


def _find_event(week, uid: str) -> Event | None:
    for event in week.all_events():
        if event.uid == uid:
            return event
    return None


def _normalize(item: Item, default_duration_minutes: int) -> Item:
    if item.all_day:
        return item.with_values({"start": None, "end": None})
    if item.start is None:
        return item.with_values({"all_day": True, "end": None})
    if item.end is None:
        return item.with_values({"end": add_minutes(item.start, default_duration_minutes)})
    return item


def _now() -> str:
    return datetime.now(dt_timezone.utc).isoformat(timespec="seconds")
