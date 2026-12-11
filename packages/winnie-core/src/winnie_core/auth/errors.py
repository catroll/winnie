"""Auth domain errors mapped to HTTP responses by the router."""

from __future__ import annotations


class AuthError(Exception):
    pass


class RegistrationClosed(AuthError):
    pass


class UsernameTaken(AuthError):
    pass


class InvalidCredentials(AuthError):
    pass


class LoginLocked(AuthError):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("too many failed login attempts")
        self.retry_after_seconds = retry_after_seconds


class RateLimited(AuthError):
    """The caller's address exhausted its budget or is serving a backoff.

    The router turns this into ``429`` with ``Retry-After``. The message is
    deliberately the same for both cases so a client cannot tell a rate cap
    from a wrong password.
    """

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("too many authentication attempts from this address")
        self.retry_after_seconds = retry_after_seconds


class UserNotFound(AuthError):
    pass


class LastActiveAdmin(AuthError):
    """Refused because the change would leave no active administrator."""


class SelfDeactivation(AuthError):
    """Refused because an administrator may not deactivate their own account."""
