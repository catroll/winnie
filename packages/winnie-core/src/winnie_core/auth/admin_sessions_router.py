"""Operator-only HTTP API for the signed-in session list.

Mounted at ``/api/v1/admin/sessions``. The route depends on ``admin_required``,
so a normal account gets 403 even before the list is read. It is read-only:
ending a session belongs to its owner (logout) or to a password reset, both of
which already revoke the right rows.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from winnie_core.auth.admin_sessions import AdminSessionService
from winnie_core.auth.dependencies import Principal, admin_required
from winnie_core.auth.schemas import AdminSessionListRead, AdminSessionRead

router = APIRouter(prefix="/admin/sessions", tags=["admin"])


def get_service(request: Request) -> AdminSessionService:
    service = getattr(request.app.state, "admin_session_service", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="the session list requires a database-backed runtime",
        )
    return service


@router.get("", response_model=AdminSessionListRead)
async def list_sessions(
    q: str = Query(default="", max_length=128),
    user_id: uuid.UUID | None = Query(default=None),
    include_expired: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: Principal = Depends(admin_required),
    service: AdminSessionService = Depends(get_service),
) -> AdminSessionListRead:
    """Signed-in sessions, newest activity first, with a total.

    ``q`` matches the account's username or display name. Expired rows are
    hidden unless ``include_expired`` is true, because the page answers "who is
    signed in now" by default.
    """
    sessions, total = await service.list_sessions(
        query=q,
        user_id=user_id,
        include_expired=include_expired,
        limit=limit,
        offset=offset,
    )
    return AdminSessionListRead(
        items=[AdminSessionRead.model_validate(view) for view in sessions],
        total=total,
        limit=limit,
        offset=offset,
    )
