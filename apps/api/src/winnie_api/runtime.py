"""Host composition for capabilities that need a database."""

from __future__ import annotations

import os

import asyncio
from dataclasses import dataclass

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from winnie_core.auth.models import AuthSession, LoginThrottle, User  # noqa: F401
from winnie_core.auth.service import AuthService
from winnie_core.db import create_all, create_engine, create_session_factory
from winnie_core.usage.ledger import UsageSink
from winnie_meetings.factory import build_meeting_service
from winnie_meetings.models import Meeting  # noqa: F401  (metadata)
from winnie_meetings.service import MeetingService
from winnie_phone.models import (  # noqa: F401  (metadata)
    PhoneCalendarEvent,
    PhoneCall,
    PhoneCommand,
    PhoneContact,
    PhoneDevice,
    PhoneMessage,
    PhoneSignal,
    PhoneSyncState,
)
from winnie_phone.geocode import build_geocoder
from winnie_phone.service import PhoneService
from winnie_projects.models import (  # noqa: F401  (metadata)
    Project,
    Task,
    TaskEvent,
    TaskGroup,
)
from winnie_push.models import PushNotification  # noqa: F401  (metadata)
from winnie_push.service import PushService

# Imported for its table: `create_all` builds metadata from every imported model.
from winnie_api.devloop.models import ErrorIncident  # noqa: F401

from winnie_api.ai.providers import (
    DynamicASRProvider,
    DynamicRealtimeASR,
    DynamicSummarizer,
    DynamicTranslator,
)
from winnie_llm import ProviderRegistry
from winnie_api.push.events import PhoneEventsAdapter
from winnie_api.settings import Settings, refuse_live_database_under_pytest


@dataclass
class AppRuntime:
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    auth_service: AuthService | None
    meeting_service: MeetingService | None
    phone_service: PhoneService | None
    push_service: PushService | None

    async def startup(self) -> None:
        if self.settings.database.auto_create_tables:
            await create_all(self.engine)
        if self.push_service is not None:
            await self.push_service.startup()
        if self.meeting_service is not None:
            await asyncio.to_thread(
                self.settings.resolve_meetings_root().mkdir,
                parents=True,
                exist_ok=True,
            )
            await asyncio.to_thread(
                self.settings.resolve_notes_root().mkdir,
                parents=True,
                exist_ok=True,
            )

    async def shutdown(self) -> None:
        if self.push_service is not None:
            await self.push_service.shutdown()
        await self.engine.dispose()


def build_runtime(
    settings: Settings,
    *,
    ai: ProviderRegistry | None = None,
    http: httpx.AsyncClient | None = None,
    usage: UsageSink | None = None,
) -> AppRuntime | None:
    if not (
        settings.auth.enabled
        or settings.meetings.enabled
        or settings.phone.enabled
        or settings.push.enabled
        # Error collection stores incidents, so it needs the same engine even
        # when no capability that owns data is switched on.
        or settings.devloop.enabled
    ):
        return None

    database_url = settings.resolve_database_url()
    # A test fixture that forgets `database=` must not reach the owner's data;
    # see `refuse_live_database_under_pytest` for the incident behind this.
    refuse_live_database_under_pytest(database_url)
    engine = create_engine(
        database_url,
        echo=settings.database.echo,
    )
    session_factory = create_session_factory(engine)
    auth_service = (
        AuthService(
            session_factory=session_factory,
            config=settings.auth,
        )
        if settings.auth.enabled
        else None
    )
    meeting_service = (
        build_meeting_service(
            config=settings.meetings,
            jobs=settings.jobs,
            session_factory=session_factory,
            meetings_root=settings.resolve_meetings_root(),
            notes_root=settings.resolve_notes_root(),
            asr=DynamicASRProvider(ai, http) if ai is not None else None,
            realtime_asr=DynamicRealtimeASR(ai) if ai is not None else None,
            translator=(
                DynamicTranslator(ai, http, usage) if ai is not None else None
            ),
            summarizer=(
                DynamicSummarizer(ai, http, usage) if ai is not None else None
            ),
        )
        if settings.meetings.enabled
        else None
    )
    push_service = (
        PushService(settings.push, session_factory=session_factory)
        if settings.push.enabled
        else None
    )
    geocoder = (
        build_geocoder(
            settings.phone.geocode,
            key=os.environ.get(settings.phone.geocode.key_env, "").strip(),
            http=http,
        )
        if settings.phone.enabled
        else None
    )
    phone_service = (
        PhoneService(
            settings.phone,
            session_factory=session_factory,
            events=(
                PhoneEventsAdapter(push_service)
                if push_service is not None
                else None
            ),
            geocoder=geocoder,
        )
        if settings.phone.enabled
        else None
    )
    return AppRuntime(
        engine=engine,
        session_factory=session_factory,
        settings=settings,
        auth_service=auth_service,
        meeting_service=meeting_service,
        phone_service=phone_service,
        push_service=push_service,
    )
