"""Who is signed in, with the device each session came from.

Every session row is a bearer token that still works right now (or expires
later); this service turns those rows into the operator's answer to "which
accounts are logged in, and from which devices". It never returns a token or a
hash — the caller already owns the database if it needs those.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from winnie_core.auth.device import describe_device
from winnie_core.auth.models import AuthSession, User, utcnow
from winnie_core.auth.repository import AuthRepository


@dataclass(frozen=True)
class AdminSessionView:
    id: uuid.UUID
    user_id: uuid.UUID
    username: str
    display_name: str | None
    role: str
    ip: str | None
    user_agent: str | None
    device: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    is_expired: bool


class AdminSessionService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self.session_factory = session_factory

    async def list_sessions(
        self,
        *,
        query: str = "",
        user_id: uuid.UUID | None = None,
        include_expired: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AdminSessionView], int]:
        """Active sessions by default, most recently used first."""
        now = utcnow()
        async with self.session_factory() as session:
            rows, total = await AuthRepository(session).list_active_sessions(
                query=query,
                user_id=user_id,
                include_expired=include_expired,
                now=now,
                limit=limit,
                offset=offset,
            )
        return [_view(row, user, now) for row, user in rows], total


def _view(
    auth_session: AuthSession,
    user: User,
    now: datetime,
) -> AdminSessionView:
    expires_at = _as_utc(auth_session.expires_at)
    return AdminSessionView(
        id=auth_session.id,
        user_id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        ip=auth_session.ip,
        user_agent=auth_session.user_agent,
        device=describe_device(auth_session.user_agent),
        created_at=auth_session.created_at,
        last_used_at=auth_session.last_used_at,
        expires_at=auth_session.expires_at,
        is_expired=expires_at <= now,
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value
