"""Read-only GitPIM view for the WLB bridge (phase 6.1).

GitPIM exposes events over HTTP with no change cursor, so the bridge compares
a window of events by a tag it writes: ``winnie-uid:<uid>``. This module is
deliberately read-only; the write half is a separate, later change. It exists
so the two stores can be compared on the real data before anything is written.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from winnie_schedule import layout
from winnie_schedule.model import DAY_SCOPE
from winnie_schedule.parser import parse_file

from .canonical import Item, from_markdown, is_placeholder, is_priority, split_priority_prefix

UID_TAG_PREFIX = "winnie-uid:"


class GitPimError(RuntimeError):
    """The GitPIM API is unreachable or refused the request."""


@dataclass(frozen=True)
class PimEvent:
    id: str
    title: str
    date: date
    all_day: bool
    start: str
    end: str
    timezone: str
    body: str
    tags: tuple[str, ...]
    calendar: str
    rrule: str = ""

    @property
    def uid(self) -> str:
        for tag in self.tags:
            if tag.startswith(UID_TAG_PREFIX):
                return tag[len(UID_TAG_PREFIX):]
        return ""

    @property
    def visible_tags(self) -> tuple[str, ...]:
        return tuple(tag for tag in self.tags if not tag.startswith("winnie-"))

    @property
    def done(self) -> bool:
        return "winnie-done" in self.tags

    @property
    def priority(self) -> bool:
        return "winnie-priority" in self.tags

    @classmethod
    def from_api(cls, payload: dict) -> "PimEvent":
        raw = str(payload.get("start") or "")
        all_day = bool(payload.get("all_day"))
        try:
            if all_day or len(raw) == 10:
                on = date.fromisoformat(raw[:10])
                start, end = "", ""
            else:
                moment = datetime.fromisoformat(raw)
                on = moment.date()
                start = moment.strftime("%H:%M")
                finish = str(payload.get("end") or "")
                end = (
                    datetime.fromisoformat(finish).strftime("%H:%M")
                    if finish
                    else start
                )
        except ValueError as exc:
            raise GitPimError(f"event {payload.get('id')} has an unreadable start: {raw}") from exc
        return cls(
            id=str(payload.get("id") or ""),
            title=str(payload.get("title") or "").strip(),
            date=on,
            all_day=all_day,
            start=start,
            end=end,
            timezone=str(payload.get("timezone") or ""),
            body=str(payload.get("body") or "").strip(),
            tags=tuple(str(tag) for tag in payload.get("tags") or ()),
            calendar=str(payload.get("calendar") or ""),
            rrule=str(payload.get("rrule") or ""),
        )


class GitPimClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def events(self, *, since: date, until: date) -> list[PimEvent]:
        query = urllib.parse.urlencode(
            {"from": since.isoformat(), "to": until.isoformat()}
        )
        payload = self._request("GET", f"/api/v1/events?{query}")
        if not isinstance(payload, list):
            raise GitPimError("GitPIM returned something other than an event list")
        return [PimEvent.from_api(row) for row in payload if isinstance(row, dict)]

    def create(self, payload: dict) -> PimEvent:
        created = self._request("POST", "/api/v1/events", payload)
        if not isinstance(created, dict):
            raise GitPimError("GitPIM did not return the created event")
        return PimEvent.from_api(created)

    def update(self, event_id: str, payload: dict) -> PimEvent:
        updated = self._request("PUT", f"/api/v1/events/{event_id}", payload)
        if not isinstance(updated, dict):
            raise GitPimError("GitPIM did not return the updated event")
        return PimEvent.from_api(updated)

    def delete(self, event_id: str) -> None:
        self._request("DELETE", f"/api/v1/events/{event_id}")

    def _request(self, method: str, path: str, payload: dict | None = None):
        data = None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8").strip()
        except urllib.error.HTTPError as exc:
            raise GitPimError(f"GitPIM returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise GitPimError(f"GitPIM is unreachable: {exc}") from exc
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise GitPimError(f"GitPIM returned invalid JSON: {exc}") from exc


@dataclass(frozen=True)
class Selection:
    items: tuple[Item, ...]
    unpaired: tuple[str, ...]


def select_items(
    root: Path,
    *,
    since: date,
    until: date,
    scope_tag: str = "日程",
    default_duration_minutes: int = 30,
) -> Selection:
    """Read-only selection of the day items the bridge would own.

    A line without a UID is reported instead of assigning one: observation must
    not mutate the week files.
    """
    items: list[Item] = []
    unpaired: list[str] = []
    for path in layout.week_files(root):
        week = parse_file(path)
        for event in week.all_events(DAY_SCOPE):
            text = event.text.strip()
            tagged = scope_tag in event.tags
            priority = is_priority(text)
            if event.day is None or not (since <= event.day <= until):
                continue
            if is_placeholder(text):
                continue
            if (event.every or event.weekday_tag) and not (tagged or priority):
                continue
            if "系列实例" in event.tags:
                # Expanded series occurrences are WLB-only; the recurring
                # event in GitPIM represents the series.
                continue
            if event.done and not event.uid:
                continue
            if not event.uid:
                unpaired.append(f"{path.name}: {event.text}")
                continue
            items.append(
                from_markdown(event, default_duration_minutes=default_duration_minutes)
            )
    return Selection(items=tuple(items), unpaired=tuple(unpaired))


def observe(
    local: tuple[Item, ...], remote: list[PimEvent]
) -> dict[str, object]:
    """Compare the two sides without deciding any write."""
    local_by = {item.uid: item for item in local}
    remote_by = {event.uid: event for event in remote if event.uid}
    both = sorted(set(local_by) & set(remote_by))
    updates: list[dict[str, object]] = []
    for uid in both:
        item, event = local_by[uid], remote_by[uid]
        fields: dict[str, object] = {}
        title, _ = split_priority_prefix(event.title)
        if item.summary != title:
            fields["title"] = [item.summary, title]
        if item.date != event.date:
            fields["date"] = [item.date.isoformat(), event.date.isoformat()]
        if item.all_day != event.all_day:
            fields["all_day"] = [item.all_day, event.all_day]
        if not item.all_day and (item.start or "") != event.start:
            fields["start"] = [item.start, event.start]
        if fields:
            updates.append({"uid": uid, "fields": fields})
    return {
        "local": len(local),
        "remote": len(remote),
        "would_create": [
            {"uid": uid, "summary": local_by[uid].summary, "date": local_by[uid].date.isoformat()}
            for uid in sorted(set(local_by) - set(remote_by))
        ],
        "would_import": [
            {"uid": uid, "title": remote_by[uid].title, "date": remote_by[uid].date.isoformat()}
            for uid in sorted(set(remote_by) - set(local_by))
        ],
        "would_update": updates,
        "untagged_remote": [
            {"id": event.id, "title": event.title}
            for event in remote
            if not event.uid and not event.rrule
        ],
    }


__all__ = [
    "GitPimClient",
    "GitPimError",
    "PimEvent",
    "Selection",
    "observe",
    "select_items",
]
