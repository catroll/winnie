"""The on-demand phone sync endpoints: JSON contract and device scoping.

The diff itself is tested in ``packages/winnie-calendar-sync``; here the route,
the request/response shape and the "no local calendar" guards are what matter.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta, timezone as dt_timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from icalendar import Calendar, Event

import winnie_api.phone_calendar as phone_calendar
from winnie_api.main import create_app
from winnie_api.settings import (
    DatabaseConfig,
    PhoneCalendarConfig,
    PhoneContactsSyncConfig,
    Settings,
)
from winnie_core.config import JobsConfig
from winnie_phone.config import PhoneConfig, PhoneRetentionConfig

UTC = dt_timezone.utc

DEVICE = {
    "device_key": "phone-calendar-key-0001",
    "name": "Pixel 8",
    "platform": "android",
    "manufacturer": "Google",
    "model": "Pixel 8",
    "os_version": "17",
    "app_version": "0.1.0",
    "timezone": "Asia/Shanghai",
    "scopes": ["calendar", "contact"],
    "info": {},
}


class FakeCollection:
    """A CalDAV collection with one event and no write path needed."""

    def __init__(self, resources: dict[str, bytes] | None = None) -> None:
        self.resources = dict(resources or {})
        self.puts: list[str] = []
        self.deletes: list[str] = []

    def list_resources(self) -> dict[str, str]:
        return {href: f"etag-{index}" for index, href in enumerate(self.resources)}

    def get(self, href: str) -> tuple[bytes, str]:
        return self.resources[href], f"etag-{list(self.resources).index(href)}"

    def put(self, href: str, data: bytes, *, etag=None, create=False, content_type=None):
        self.resources[href] = data
        self.puts.append(href)
        return 201, "etag-new"

    def delete(self, href: str, *, etag=None) -> None:
        self.resources.pop(href, None)
        self.deletes.append(href)


def event_ics(uid: str, title: str) -> bytes:
    calendar = Calendar()
    calendar.add("PRODID", "-//test//EN")
    calendar.add("VERSION", "2.0")
    event = Event()
    event.add("UID", uid)
    event.add("SUMMARY", title)
    start = datetime(2026, 12, 20, 9, 0, tzinfo=dt_timezone(timedelta(hours=8)))
    event.add("DTSTART", start)
    event.add("DTEND", start + timedelta(hours=1))
    calendar.add_component(event)
    return calendar.to_ical()


@pytest.fixture
def sync_settings(tmp_path: Path) -> Settings:
    return Settings(
        log_root=str(tmp_path / "logs"),
        routes={},
        phone=PhoneConfig(
            enabled=True,
            sync_interval_minutes=30,
            retention=PhoneRetentionConfig(message_days=365),
        ),
        phone_calendar=PhoneCalendarConfig(
            enabled=True, state_dir=str(tmp_path / "calendar-state")
        ),
        phone_contacts_sync=PhoneContactsSyncConfig(
            enabled=True, state_dir=str(tmp_path / "contacts-state")
        ),
        database=DatabaseConfig(
            url=f"sqlite+aiosqlite:///{tmp_path / 'phone-sync.db'}",
            auto_create_tables=True,
        ),
        jobs=JobsConfig(backend="inline"),
    )


@pytest_asyncio.fixture
async def sync_client(sync_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(500)),
        timeout=httpx.Timeout(5.0),
    )
    app = create_app(settings=sync_settings, http=http)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as test_client:
            yield test_client
    await http.aclose()


async def register(client: httpx.AsyncClient) -> dict:
    response = await client.post("/api/v1/phone/devices", json=DEVICE)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_calendar_sync_returns_create_ops(
    sync_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = await register(sync_client)
    collection = FakeCollection({"a.ics": event_ics("uid-a", "计划 A")})
    monkeypatch.setattr(phone_calendar, "_client", lambda collection_id, settings: collection)

    response = await sync_client.post(
        f"/api/v1/phone/devices/{device['id']}/calendar-sync",
        json={"calendar": "WLB 计划", "events": []},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert [op["op"] for op in body["ops"]] == ["create"]
    assert body["ops"][0]["uid"] == "uid-a"
    assert body["ops"][0]["event"]["title"] == "计划 A"
    assert body["ops"][0]["event"]["all_day"] is False
    # The empty phone snapshot must not delete the collection.
    assert collection.deletes == []
    assert body["guards"]["deletions_skipped"] == 0


@pytest.mark.asyncio
async def test_calendar_sync_rejects_an_unknown_device(
    sync_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(phone_calendar, "_client", lambda collection_id, settings: FakeCollection())

    response = await sync_client.post(
        "/api/v1/phone/devices/00000000-0000-0000-0000-000000000000/calendar-sync",
        json={"events": []},
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_contacts_sync_reports_the_export(
    sync_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = await register(sync_client)
    collection = FakeCollection()
    monkeypatch.setattr(phone_calendar, "_client", lambda collection_id, settings: collection)

    response = await sync_client.post(
        f"/api/v1/phone/devices/{device['id']}/contacts-sync"
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] == 0
    assert body["errors"] == []
    assert "blocked" in body["guards"]
