"""Account and session HTTP API, mounted under /api/v1/auth."""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from winnie_core.auth.client import ClientContext, client_context
from winnie_core.auth.dependencies import bearer_token, get_current_user, map_identity
from winnie_core.auth.errors import (
    InvalidCredentials,
    LoginLocked,
    RateLimited,
    RegistrationClosed,
    UsernameTaken,
)
from winnie_core.auth.models import User
from winnie_core.auth.oidc import OidcRejected, OidcUnavailable, exchange_code
from winnie_core.auth.schemas import (
    LoginRequest,
    OidcExchangeRequest,
    PasswordChangeRequest,
    RegisterRequest,
    TokenRead,
    UserRead,
)
from winnie_core.auth.service import AuthService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def get_service(request: Request) -> AuthService:
    service = getattr(request.app.state, "auth_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="authentication is disabled")
    return service


def _token_response(
    user: User,
    token: str,
    expires_at: datetime,
) -> TokenRead:
    return TokenRead(
        access_token=token,
        expires_at=expires_at,
        user=UserRead.model_validate(user),
    )


async def _guard(service: AuthService, request: Request) -> ClientContext:
    """Spend one request from this address before touching a credential.

    It runs at the top of each credential route, so a refused caller never
    reaches password hashing or the tinyauth round trip.
    """
    client = client_context(request)
    try:
        await service.check_rate_limit(client)
    except RateLimited as exc:
        raise _rate_limited(exc) from exc
    return client


def _rate_limited(exc: RateLimited) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=str(exc),
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


@router.post("/register", response_model=TokenRead, status_code=201)
async def register(
    payload: RegisterRequest,
    request: Request,
    service: AuthService = Depends(get_service),
) -> TokenRead:
    client = await _guard(service, request)
    try:
        user, token, expires_at = await service.register(
            username=payload.username,
            password=payload.password,
            display_name=payload.display_name,
            client=client,
        )
    except RegistrationClosed as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except UsernameTaken as exc:
        raise HTTPException(status_code=409, detail="username is already taken") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _token_response(user, token, expires_at)


@router.post("/login", response_model=TokenRead)
async def login(
    payload: LoginRequest,
    request: Request,
    service: AuthService = Depends(get_service),
) -> TokenRead:
    if not getattr(service.config, "local_login", True):
        raise HTTPException(
            status_code=403,
            detail="local sign-in is disabled; sign in through https://auth.eqr.hosts.d3v.cn/",
        )
    client = await _guard(service, request)
    try:
        user, token, expires_at = await service.login(
            username=payload.username,
            password=payload.password,
            client=client,
        )
    except InvalidCredentials as exc:
        raise HTTPException(
            status_code=401,
            detail="invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except LoginLocked as exc:
        raise HTTPException(
            status_code=429,
            detail="too many failed login attempts",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    return _token_response(user, token, expires_at)


@router.post("/oidc/exchange", response_model=TokenRead)
async def oidc_exchange(
    payload: OidcExchangeRequest,
    request: Request,
    service: AuthService = Depends(get_service),
) -> TokenRead:
    """Turn a tinyauth authorization code into a normal Winnie session.

    The app never holds the OIDC client secret: it sends the one-time code and
    this endpoint redeems it over loopback. The tinyauth user is mapped through
    ``auth.proxy_user_map`` exactly like a ``Remote-User`` header, so one person
    keeps one Winnie account whichever way they sign in.
    """
    settings = getattr(service.config, "oidc", None)
    if settings is None:
        raise HTTPException(status_code=503, detail="OIDC sign-in is not configured")
    http = getattr(request.app.state, "http", None)
    if http is None:
        raise HTTPException(status_code=503, detail="OIDC sign-in is not available")
    client = await _guard(service, request)
    registered = settings.redirect_uris
    redirect_uri = payload.redirect_uri or (registered[0] if registered else None)
    if redirect_uri is None or redirect_uri not in registered:
        raise HTTPException(status_code=401, detail="unregistered redirect_uri")
    try:
        edge_name = await exchange_code(
            http,
            settings,
            code=payload.code,
            redirect_uri=redirect_uri,
            code_verifier=payload.code_verifier,
        )
    except OidcRejected as exc:
        raise HTTPException(status_code=401, detail="tinyauth rejected this sign-in") from exc
    except OidcUnavailable as exc:
        raise HTTPException(status_code=502, detail="tinyauth is unreachable") from exc

    issued = await service.issue_session_for_identity(
        map_identity(service.config, edge_name), client
    )
    if issued is None:
        logger.info("oidc sign-in refused: no active account for %r", edge_name)
        raise HTTPException(
            status_code=403,
            detail="no Winnie account for this tinyauth user",
        )
    user, token, expires_at = issued
    logger.info("oidc sign-in: edge=%s account=%s", edge_name, user.username)
    return _token_response(user, token, expires_at)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    _user: User = Depends(get_current_user),
    service: AuthService = Depends(get_service),
) -> Response:
    await service.logout(bearer_token(request))
    return Response(status_code=204)


@router.post("/password", status_code=204)
async def change_password(
    payload: PasswordChangeRequest,
    user: User = Depends(get_current_user),
    service: AuthService = Depends(get_service),
) -> Response:
    try:
        await service.change_password(
            user_id=user.id,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except InvalidCredentials as exc:
        raise HTTPException(
            status_code=401,
            detail="current password is incorrect",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(status_code=204)


@router.get("/me", response_model=UserRead)
async def me(user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(user)
