"""Account registration, login and bearer-session authentication."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from winnie_core.auth.client import ClientContext
from winnie_core.auth.errors import (
    InvalidCredentials,
    LoginLocked,
    RateLimited,
    RegistrationClosed,
    UserNotFound,
    UsernameTaken,
)
from winnie_core.auth.models import (
    TOKEN_PREFIX,
    TOKEN_SCOPES,
    AuthToken,
    User,
    utcnow,
)
from winnie_core.auth.repository import AuthRepository
from winnie_core.auth.roles import ROLE_ADMIN, ROLE_USER
from winnie_core.config import AuthConfig

MIN_PASSWORD_LENGTH = 8
USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,64}$")


def retry_delay_seconds(failures: int, *, maximum: int) -> int:
    """1, 4, 9, 16, 25 ... seconds, capped.

    The square of the consecutive-failure count is the sequence the owner asked
    for: a typo costs a second, a scripted run costs minutes. A cap is still
    needed — an address that fails all day must not be locked out forever by an
    unbounded exponent.
    """
    if failures < 1:
        return 0
    return min(failures * failures, maximum)


def normalize_username(username: str) -> str:
    return username.strip().lower()


def validate_username(username: str) -> str:
    """Normalize and validate an account name for both register and admin create."""
    normalized = normalize_username(username)
    if USERNAME_PATTERN.fullmatch(normalized) is None:
        raise ValueError(
            "username must be 3-64 characters of letters, digits, '.', '_' or '-'"
        )
    return normalized


def generate_temporary_password() -> str:
    """A one-time password for admin create/reset; shown once, never stored."""
    return secrets.token_urlsafe(12)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        config: AuthConfig,
    ) -> None:
        self.session_factory = session_factory
        self.config = config
        self.hasher = PasswordHasher()
        # Serializes the first-user check within this process. Multi-process
        # deployments should enforce the same rule in the database.
        self._registration_lock = asyncio.Lock()

    async def register(
        self,
        *,
        username: str,
        password: str,
        display_name: str | None = None,
        client: ClientContext | None = None,
    ) -> tuple[User, str, datetime]:
        normalized = validate_username(username)
        _validate_password(password)

        async with self._registration_lock:
            async with self.session_factory() as session:
                repository = AuthRepository(session)
                existing = await repository.count_users()
                if not self.config.allow_registration and existing > 0:
                    raise RegistrationClosed(
                        "registration is closed; an account already exists"
                    )
                if await repository.get_user_by_username(normalized) is not None:
                    raise UsernameTaken(normalized)
                password_hash = await asyncio.to_thread(self.hasher.hash, password)
                user = await repository.create_user(
                    username=normalized,
                    password_hash=password_hash,
                    display_name=display_name,
                    # Bootstrap: whoever registers on an empty table owns the
                    # operator surface. Later registrations are ordinary users;
                    # an administrator can promote them explicitly.
                    role=ROLE_ADMIN if existing == 0 else ROLE_USER,
                )

            token, expires_at = await self._issue_session(user.id, client)
        return user, token, expires_at

    async def login(
        self,
        *,
        username: str,
        password: str,
        client: ClientContext | None = None,
    ) -> tuple[User, str, datetime]:
        normalized = normalize_username(username)
        await self._raise_if_login_locked(normalized)

        try:
            async with self.session_factory() as session:
                repository = AuthRepository(session)
                user = await repository.get_user_by_username(normalized)
                if user is None or not user.is_active:
                    raise InvalidCredentials("invalid username or password")
                if not await self._verify_password(user.password_hash, password):
                    raise InvalidCredentials("invalid username or password")
                if self.hasher.check_needs_rehash(user.password_hash):
                    new_hash = await asyncio.to_thread(self.hasher.hash, password)
                    await repository.update_password_hash(user.id, new_hash)
        except InvalidCredentials:
            await self._record_login_failure(normalized)
            if client is not None:
                await self._record_ip_failure(client)
            raise

        await self._clear_login_throttle(normalized)
        if client is not None:
            await self._clear_ip_failure(client)
        token, expires_at = await self._issue_session(user.id, client)
        return user, token, expires_at

    async def user_by_username(self, username: str) -> User | None:
        """Look up an active-or-not user by name, for proxy identity mapping."""
        normalized = normalize_username(username)

        async with self.session_factory() as session:
            return await AuthRepository(session).get_user_by_username(normalized)

    async def check_rate_limit(self, client: ClientContext) -> None:
        """Spend one request from the address's bucket, or refuse it.

        A blocked address is refused before spending, so retrying during a
        freeze cannot extend the freeze. The row is created on first use and
        pruned by ``cleanup_expired_sessions``; the whole credential surface
        calls this, so a script cannot get a free run by choosing a different
        endpoint.
        """
        config = self.config
        capacity = float(config.ip_rate_limit_burst)
        rate = config.ip_rate_limit_requests / config.ip_rate_limit_window_seconds
        now = utcnow()

        # Two concurrent first requests can both try to insert the row. The
        # loser retries and updates the winner's row instead of answering 500.
        for attempt in range(2):
            async with self.session_factory() as session:
                repository = AuthRepository(session)
                throttle = await repository.get_auth_throttle(
                    client.ip, for_update=True
                )
                if throttle is None:
                    try:
                        await repository.add_auth_throttle(
                            client.ip,
                            now=now,
                            tokens=max(0.0, capacity - 1.0),
                        )
                    except IntegrityError:
                        await session.rollback()
                        if attempt == 0:
                            continue
                        raise
                    return

                blocked_until = throttle.blocked_until
                if blocked_until is not None:
                    blocked_until = _as_utc(blocked_until)
                    if blocked_until > now:
                        raise RateLimited(_seconds_until(blocked_until, now))
                    throttle.blocked_until = None

                elapsed = max(
                    0.0, (now - _as_utc(throttle.tokens_updated_at)).total_seconds()
                )
                tokens = min(capacity, throttle.tokens + elapsed * rate)
                if tokens < 1.0:
                    raise RateLimited(max(1, math.ceil((1.0 - tokens) / rate)))
                throttle.tokens = tokens - 1.0
                throttle.tokens_updated_at = now
                throttle.updated_at = now
                await session.commit()
                return
        raise RateLimited(1)

    async def issue_session_for_identity(
        self,
        username: str,
        client: ClientContext | None = None,
    ) -> tuple[User, str, datetime] | None:
        """Issue a session for an identity already proven upstream.

        The OIDC exchange calls this after tinyauth vouched for the person, so no
        password is checked here. Returns ``None`` when the mapped name has no
        active account, which keeps unknown tinyauth users failing closed.
        """
        try:
            normalized = normalize_username(username)
        except ValueError:
            return None

        async with self.session_factory() as session:
            user = await AuthRepository(session).get_user_by_username(normalized)
        if user is None or not user.is_active:
            return None
        token, expires_at = await self._issue_session(user.id, client)
        return user, token, expires_at

    async def authenticate(self, token: str) -> User | None:
        token_hash = hash_token(token)
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            row = await repository.get_session_with_user(token_hash)
            if row is None:
                return None
            auth_session, user = row
            if not user.is_active:
                return None
            expires_at = auth_session.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= utcnow():
                await repository.delete_session(auth_session.id)
                return None
            await repository.touch_session(auth_session.id, utcnow())
            return user

    async def create_api_token(
        self,
        *,
        username: str,
        name: str,
        scope: str = "write",
        expires_days: int | None = None,
    ) -> tuple[str, AuthToken]:
        """Mint a machine credential. The plaintext is returned once, never stored."""
        if scope not in TOKEN_SCOPES:
            raise ValueError("scope must be 'read' or 'write'")
        normalized = normalize_username(username)
        plaintext = TOKEN_PREFIX + secrets.token_urlsafe(32)
        expires_at = (
            None if expires_days is None else utcnow() + timedelta(days=expires_days)
        )
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            user = await repository.get_user_by_username(normalized)
            if user is None:
                raise UserNotFound(normalized)
            row = await repository.create_token(
                user_id=user.id,
                name=name.strip() or "token",
                token_hash=hash_token(plaintext),
                scope=scope,
                expires_at=expires_at,
            )
            return plaintext, row

    async def authenticate_api_token(self, token: str) -> tuple[User, str] | None:
        """Resolve a machine token to its owner and scope, touching last use."""
        if not token.startswith(TOKEN_PREFIX):
            return None
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            row = await repository.get_token_with_user(hash_token(token))
            if row is None:
                return None
            token_row, user = row
            if not user.is_active:
                return None
            if token_row.expires_at is not None:
                expires_at = token_row.expires_at
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at <= utcnow():
                    await repository.delete_token(token_row.id)
                    return None
            await repository.touch_token(token_row.id, utcnow())
            return user, token_row.scope

    async def list_api_tokens(self, username: str) -> list[AuthToken]:
        normalized = normalize_username(username)
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            user = await repository.get_user_by_username(normalized)
            if user is None:
                raise UserNotFound(normalized)
            return await repository.list_tokens(user.id)

    async def revoke_api_token(self, *, username: str, token_id: uuid.UUID) -> None:
        normalized = normalize_username(username)
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            user = await repository.get_user_by_username(normalized)
            if user is None:
                raise UserNotFound(normalized)
            row = await repository.get_token(token_id)
            if row is None or row.user_id != user.id:
                raise UserNotFound("token")
            await repository.delete_token(token_id)

    async def reset_password(
        self,
        *,
        username: str,
        new_password: str,
    ) -> None:
        """Operator-only reset: no current password, all sessions revoked."""
        _validate_password(new_password)
        normalized = normalize_username(username)
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            user = await repository.get_user_by_username(normalized)
            if user is None:
                raise UserNotFound(f"no account named {normalized!r}")
            new_hash = await asyncio.to_thread(self.hasher.hash, new_password)
            await repository.update_password_hash(user.id, new_hash)
            await repository.delete_sessions_for_user(user.id)

    async def logout(self, token: str) -> None:
        async with self.session_factory() as session:
            await AuthRepository(session).delete_session_by_hash(hash_token(token))

    async def change_password(
        self,
        *,
        user_id: uuid.UUID,
        current_password: str,
        new_password: str,
    ) -> None:
        """Change the password and invalidate every session, including this one."""
        _validate_password(new_password)
        if current_password == new_password:
            raise ValueError("new password must differ from the current password")

        async with self.session_factory() as session:
            repository = AuthRepository(session)
            user = await repository.get_user(user_id)
            if (
                user is None
                or not user.is_active
                or not await self._verify_password(
                    user.password_hash, current_password
                )
            ):
                raise InvalidCredentials("current password is incorrect")
            new_hash = await asyncio.to_thread(self.hasher.hash, new_password)
            await repository.update_password_hash(user.id, new_hash)
            await repository.delete_sessions_for_user(user.id)

    async def cleanup_expired_sessions(self, *, before: datetime | None = None) -> int:
        """Delete sessions that can no longer authenticate.

        Expired sessions are already rejected by ``authenticate``; this only
        reclaims rows so the table does not grow without bound.
        """
        cutoff = before or utcnow()
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            deleted = await repository.delete_expired_sessions(cutoff)
            # An address row is two timestamps and a float; seven quiet days is
            # long enough that pruning can never forget an active offender.
            await repository.delete_stale_auth_throttles(
                utcnow() - timedelta(days=7)
            )
            return deleted

    async def _record_ip_failure(self, client: ClientContext) -> None:
        """Freeze the address for 1, 4, 9, 16, 25 ... seconds."""
        config = self.config
        now = utcnow()
        for attempt in range(2):
            async with self.session_factory() as session:
                repository = AuthRepository(session)
                throttle = await repository.get_auth_throttle(
                    client.ip, for_update=True
                )
                if throttle is None:
                    try:
                        throttle = await repository.add_auth_throttle(
                            client.ip,
                            now=now,
                            tokens=float(config.ip_rate_limit_burst),
                        )
                    except IntegrityError:
                        await session.rollback()
                        if attempt == 0:
                            continue
                        raise
                last_failure = throttle.last_failure_at
                if last_failure is not None and (
                    now - _as_utc(last_failure)
                ) > timedelta(seconds=config.ip_failure_reset_seconds):
                    throttle.failures = 0
                if throttle.failures is None:
                    throttle.failures = 0
                throttle.failures += 1
                throttle.last_failure_at = now
                delay = retry_delay_seconds(
                    throttle.failures,
                    maximum=config.ip_failure_backoff_max_seconds,
                )
                throttle.blocked_until = now + timedelta(seconds=delay)
                throttle.updated_at = now
                await session.commit()
                return
        raise RateLimited(1)

    async def _clear_ip_failure(self, client: ClientContext) -> None:
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            throttle = await repository.get_auth_throttle(
                client.ip, for_update=True
            )
            if throttle is None or (
                throttle.failures == 0 and throttle.blocked_until is None
            ):
                return
            throttle.failures = 0
            throttle.last_failure_at = None
            throttle.blocked_until = None
            throttle.updated_at = utcnow()
            await session.commit()

    async def _raise_if_login_locked(self, key: str) -> None:
        now = utcnow()
        async with self.session_factory() as session:
            repository = AuthRepository(session)
            throttle = await repository.get_login_throttle(key)
            if throttle is None or throttle.locked_until is None:
                return
            locked_until = throttle.locked_until
            if locked_until.tzinfo is None:
                locked_until = locked_until.replace(tzinfo=timezone.utc)
            if locked_until > now:
                retry_after = max(1, int((locked_until - now).total_seconds()) + 1)
                raise LoginLocked(retry_after)
            await repository.clear_login_throttle(key)

    async def _record_login_failure(self, key: str) -> None:
        config = self.config
        async with self.session_factory() as session:
            await AuthRepository(session).record_login_failure(
                key,
                now=utcnow(),
                max_attempts=config.login_max_attempts,
                window_seconds=config.login_window_seconds,
                lockout_seconds=config.login_lockout_seconds,
            )

    async def _clear_login_throttle(self, key: str) -> None:
        async with self.session_factory() as session:
            await AuthRepository(session).clear_login_throttle(key)

    async def _issue_session(
        self,
        user_id: uuid.UUID,
        client: ClientContext | None = None,
    ) -> tuple[str, datetime]:
        token = secrets.token_urlsafe(32)
        expires_at = utcnow() + timedelta(days=self.config.session_ttl_days)
        async with self.session_factory() as session:
            await AuthRepository(session).create_session(
                user_id=user_id,
                token_hash=hash_token(token),
                expires_at=expires_at,
                ip=client.ip if client is not None else None,
                user_agent=client.user_agent if client is not None else None,
            )
        return token, expires_at

    async def _verify_password(self, password_hash: str, password: str) -> bool:
        try:
            return await asyncio.to_thread(
                self.hasher.verify, password_hash, password
            )
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False


def _validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"password must be at least {MIN_PASSWORD_LENGTH} characters"
        )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _seconds_until(when: datetime, now: datetime) -> int:
    return max(1, math.ceil((when - now).total_seconds()))
