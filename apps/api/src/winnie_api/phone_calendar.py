"""On-demand phone sync routes: calendar rows and the contact snapshot.

These routes sit beside ``winnie_phone``'s snapshot API on purpose. The phone
service must not depend on the calendar package, and the calendar package must
not depend on the phone service; this module is the only place that knows both.

The phone is not a CalDAV client. It posts the rows it holds, applies the
operations returned here, and calls the contacts route after the snapshot
upload has run. See ``docs/phone-calendar-sync.md`` for the contract.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from winnie_calendar_sync.caldav import CalDAVAuthError, CalDAVClient, CalDAVError
from winnie_calendar_sync.contacts import ContactRow, sync_contacts
from winnie_calendar_sync.phone_calendar import (
    PhoneCalendarError,
    PhoneRow,
    sync_phone_calendar,
)
from winnie_core.auth.dependencies import get_user_id
from winnie_phone.service import DeviceNotFound, PhoneError, PhoneService

from .settings import get_settings

router = APIRouter(prefix="/phone", tags=["phone"])


class EventIn(BaseModel):
    """One row of the managed calendar, as the app sees it."""

    event_id: str = ""
    uid: str = ""
    title: str = ""
    description: str = ""
    location: str = ""
    all_day: bool = False
    starts_at: str = ""
    ends_at: str = ""
    timezone: str = ""
    recurrence: str = ""


class CalendarSyncIn(BaseModel):
    calendar: str = "WLB 计划"
    since: date | None = None
    until: date | None = None
    events: list[EventIn] = Field(default_factory=list)


class ContactsSyncOut(BaseModel):
    created: int = 0
    updated: int = 0
    deleted: int = 0
    skipped: int = 0
    guards: dict = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


def _service(request: Request) -> PhoneService:
    service = getattr(request.app.state, "phone_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="phone sync is disabled")
    return service


def _settings(request: Request):
    """The settings this app was built with, not the module-level default.

    Reading ``get_settings()`` here would ignore an injected Settings (tests,
    embedders) and touch the real ``data/`` state dirs.
    """
    injected = getattr(request.app.state, "settings", None)
    return injected if injected is not None else get_settings()


def _client(collection: str, settings) -> CalDAVClient:
    sync = settings.schedule_sync
    password = os.environ.get(sync.password_env, "")
    if not password:
        raise HTTPException(
            status_code=503,
            detail=f"calendar credentials are not configured ({sync.password_env})",
        )
    return CalDAVClient(
        sync.url,
        collection,
        sync.username,
        password,
        timeout=sync.timeout_seconds,
    )


def _window(payload: CalendarSyncIn, settings) -> tuple[date, date]:
    sync = settings.schedule_sync
    until = payload.until or date.today() + timedelta(weeks=sync.window_forward_weeks)
    since = payload.since or date.today() - timedelta(weeks=sync.window_back_weeks)
    return since, until


def _device_error(exc: PhoneError) -> HTTPException:
    if isinstance(exc, DeviceNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


@router.post("/devices/{device_id}/calendar-sync")
async def calendar_sync(
    device_id: UUID,
    payload: CalendarSyncIn,
    request: Request,
    user_id: str = Depends(get_user_id),
) -> dict:
    """Return the operations that make the phone match the collection."""
    settings = _settings(request)
    if not settings.phone_calendar.enabled:
        raise HTTPException(status_code=503, detail="phone calendar sync is disabled")
    service = _service(request)
    try:
        await service.get_device(user_id, device_id)
    except PhoneError as exc:
        raise _device_error(exc) from None

    since, until = _window(payload, settings)
    rows = [
        PhoneRow(
            event_id=event.event_id,
            uid=event.uid,
            title=event.title,
            description=event.description,
            location=event.location,
            all_day=event.all_day,
            starts_at=event.starts_at,
            ends_at=event.ends_at,
            timezone=event.timezone,
            recurrence=event.recurrence,
        )
        for event in payload.events
        if event.event_id
    ]
    try:
        return await run_in_threadpool(
            sync_phone_calendar,
            rows=rows,
            client=_client(settings.schedule_sync.collection, settings),
            state_dir=settings.resolve_phone_calendar_state_dir(),
            device_id=str(device_id),
            timezone=settings.phone_calendar.timezone,
            default_duration_minutes=settings.phone_calendar.default_duration_minutes,
            since=since,
            until=until,
            max_deletions=settings.phone_calendar.max_deletions_per_sync,
            max_deletion_fraction=settings.phone_calendar.max_deletion_fraction,
        )
    except PhoneCalendarError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except CalDAVAuthError as exc:
        raise HTTPException(status_code=502, detail=f"calendar auth failed: {exc}") from None
    except CalDAVError as exc:
        raise HTTPException(status_code=502, detail=f"calendar unavailable: {exc}") from None


@router.post("/devices/{device_id}/contacts-sync", response_model=ContactsSyncOut)
async def contacts_sync(
    device_id: UUID,
    request: Request,
    user_id: str = Depends(get_user_id),
) -> ContactsSyncOut:
    """Publish the uploaded contact snapshot as vCards in the address book."""
    settings = _settings(request)
    if not settings.phone_contacts_sync.enabled:
        raise HTTPException(status_code=503, detail="phone contacts sync is disabled")
    service = _service(request)
    try:
        await service.get_device(user_id, device_id)
    except PhoneError as exc:
        raise _device_error(exc) from None

    snapshot = await service.contacts(user_id, device_id=device_id, limit=50000)
    rows = [
        ContactRow(
            external_id=str(contact["id"]),
            display_name=str(contact.get("display_name") or ""),
            numbers=[str(value) for value in contact.get("numbers") or []],
            emails=[str(value) for value in contact.get("emails") or []],
            organization=str(contact.get("organization") or ""),
            starred=bool(contact.get("starred")),
            birthdays=list(contact.get("birthdays") or []),
        )
        for contact in snapshot
    ]
    try:
        result = await run_in_threadpool(
            sync_contacts,
            rows=rows,
            client=_client(settings.phone_contacts_sync.collection, settings),
            state_dir=settings.resolve_phone_contacts_state_dir(),
            device_id=str(device_id),
            max_deletions=settings.phone_contacts_sync.max_deletions_per_sync,
            max_deletion_fraction=settings.phone_contacts_sync.max_deletion_fraction,
        )
    except CalDAVAuthError as exc:
        raise HTTPException(status_code=502, detail=f"address book auth failed: {exc}") from None
    except CalDAVError as exc:
        raise HTTPException(status_code=502, detail=f"address book unavailable: {exc}") from None
    return ContactsSyncOut.model_validate(result)
