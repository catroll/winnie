"""FastAPI dependencies for bearer authentication and authorization."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from winnie_core.auth.models import User
from winnie_core.auth.roles import ROLE_ADMIN


@dataclass(frozen=True)
class Principal:
    """The authenticated caller of a request, with the role read from the store.

    ``is_local`` marks the synthetic operator used when accounts are disabled.
    The role is never cached across requests: a demotion takes effect on the
    caller's next request because ``AuthService.authenticate`` reloads the user.
    """

    user_id: str
    username: str
    role: str
    is_local: bool = False


TRUSTED_PROXY_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})

# Methods a read-only token is allowed to use.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# The peer address as accepted, before a proxy-header middleware rewrites
# ``scope["client"]`` from ``X-Forwarded-For``. ``winnie_api.proxy`` fills it in;
# it is the only evidence that a request reached the loopback-only API directly
# from the reverse proxy.
TRANSPORT_CLIENT_KEY = "winnie.transport_client"


def optional_bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def bearer_token(request: Request) -> str:
    token = optional_bearer_token(request)
    if token is None:
        raise HTTPException(
            status_code=401,
            detail="missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token


def proxy_username(request: Request, service) -> str | None:
    """The identity Caddy's forward_auth passes, when it is trustworthy.

    Only a direct loopback connection (Caddy connects there) may set
    ``Remote-User``. The port is loopback-only, so a network client cannot forge
    the header. The peer is read from the transport address, not from
    ``request.client``: the proxy-header middleware rewrites the latter to the
    ``X-Forwarded-For`` value, which is the browser's address, not Caddy's.
    """
    if not getattr(service.config, "trust_proxy", False):
        return None
    scope = request.scope
    peer = scope.get(TRANSPORT_CLIENT_KEY) or scope.get("client")
    host = (peer[0] if peer else "") or ""
    if host not in TRUSTED_PROXY_HOSTS:
        return None
    username = (request.headers.get("remote-user") or "").strip()
    if not username:
        return None
    return map_identity(service.config, username)


def map_identity(config, username: str) -> str:
    """Apply ``auth.proxy_user_map``: the gate's name to the local account name.

    Shared by the header path and the OIDC exchange so a person has one account
    whichever way they sign in.
    """
    aliases = getattr(config, "proxy_user_map", None) or {}
    return aliases.get(username, username)


async def get_current_user(request: Request) -> User:
    service = getattr(request.app.state, "auth_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="authentication is disabled")
    token = optional_bearer_token(request)
    if token is not None:
        user = await service.authenticate(token)
        if user is not None:
            return user
        # A machine credential is a different kind of bearer token: it is not a
        # browser session, it survives a restart and it may be read-only. The
        # scope check lives here, once, so no route can forget it.
        found = await service.authenticate_api_token(token)
        if found is not None:
            user, scope = found
            request.state.api_token_scope = scope
            if scope != "write" and request.method not in SAFE_METHODS:
                raise HTTPException(status_code=403, detail="this token is read-only")
            return user
    username = proxy_username(request, service)
    if username is not None:
        user = await service.user_by_username(username)
        if user is not None and user.is_active:
            return user
    raise HTTPException(
        status_code=401,
        detail="invalid or expired session",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_principal(request: Request) -> Principal:
    """Resolve the caller, or the local operator when accounts are disabled.

    An auth-disabled deployment is a single trusted operator on the host: the
    configured local user acts as an administrator so the console keeps working
    without a session. Enabling accounts switches this to the session's role.
    """
    service = getattr(request.app.state, "auth_service", None)
    if service is None:
        local_id = str(
            getattr(request.app.state, "default_user_id", "local") or "local"
        )
        return Principal(
            user_id=local_id,
            username=local_id,
            role=ROLE_ADMIN,
            is_local=True,
        )
    user = await get_current_user(request)
    return Principal(user_id=str(user.id), username=user.username, role=user.role)


async def admin_required(principal: Principal = Depends(get_principal)) -> Principal:
    """Reject callers that are not administrators.

    Used as a router-level dependency so an operator router cannot accidentally
    expose one route without the check. It must run before route-specific
    dependencies, otherwise a disabled feature would answer 503 instead of 403.
    """
    if principal.role != ROLE_ADMIN:
        raise HTTPException(
            status_code=403,
            detail="administrator role required",
        )
    return principal


async def get_user_id(request: Request) -> str:
    """Resolve the owner of a meeting.

    With accounts enabled this is the authenticated user's id. With auth
    disabled the API falls back to the configured local user so the file-first
    demo still works without a database-backed login.
    """
    if getattr(request.app.state, "auth_service", None) is None:
        return getattr(request.app.state, "default_user_id", "local")
    user = await get_current_user(request)
    return str(user.id)
