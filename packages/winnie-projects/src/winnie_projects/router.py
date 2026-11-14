"""HTTP surface for the owner's projects.

Every route is scoped to the authenticated account. A missing row and another
account's row are both 404. Validation failures are 400. The capability answers
503 when the host has no database to store the rows in.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from winnie_core.auth.dependencies import get_user_id
from winnie_projects.schemas import (
    Board,
    GroupCreate,
    GroupUpdate,
    ProjectCreate,
    ProjectList,
    ProjectUpdate,
    ProjectView,
    Reorder,
    TaskCreate,
    TaskReorder,
    TaskUpdate,
)
from winnie_projects.service import ProjectError, ProjectInvalid, ProjectNotFound, ProjectService

router = APIRouter(prefix="/projects", tags=["projects"])


def get_service(request: Request) -> ProjectService:
    service = getattr(request.app.state, "project_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="projects are disabled")
    return service


def _http_error(exc: ProjectError) -> HTTPException:
    status = 404 if isinstance(exc, ProjectNotFound) else 400
    if not isinstance(exc, (ProjectNotFound, ProjectInvalid)):
        status = 400
    return HTTPException(status_code=status, detail=str(exc))


@router.get("")
async def list_projects(
    request: Request,
    status: str | None = Query(default=None),
    include_archived: bool = Query(default=False),
    user_id: str = Depends(get_user_id),
) -> ProjectList:
    if status is not None and status not in {"active", "paused", "done", "archived"}:
        raise HTTPException(status_code=400, detail="unknown project status")
    return await get_service(request).list_projects(
        user_id, status=status, include_archived=include_archived
    )


@router.post("", status_code=201)
async def create_project(
    request: Request,
    payload: ProjectCreate,
    user_id: str = Depends(get_user_id),
) -> ProjectView:
    return await get_service(request).create_project(user_id, payload)


@router.get("/{project_id}")
async def read_project(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).board(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.patch("/{project_id}")
async def update_project(
    request: Request,
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    user_id: str = Depends(get_user_id),
) -> ProjectView:
    try:
        return await get_service(request).update_project(user_id, project_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.delete("/{project_id}", status_code=204)
async def delete_project(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> None:
    try:
        await get_service(request).delete_project(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.post("/{project_id}/groups", status_code=201)
async def create_group(
    request: Request,
    project_id: uuid.UUID,
    payload: GroupCreate,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).create_group(user_id, project_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.post("/{project_id}/groups/reorder")
async def reorder_groups(
    request: Request,
    project_id: uuid.UUID,
    payload: Reorder,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).reorder_groups(
            user_id, project_id, payload.ids
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.patch("/{project_id}/groups/{group_id}")
async def update_group(
    request: Request,
    project_id: uuid.UUID,
    group_id: uuid.UUID,
    payload: GroupUpdate,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).update_group(
            user_id, project_id, group_id, payload
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.delete("/{project_id}/groups/{group_id}")
async def delete_group(
    request: Request,
    project_id: uuid.UUID,
    group_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).delete_group(user_id, project_id, group_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.post("/{project_id}/tasks", status_code=201)
async def create_task(
    request: Request,
    project_id: uuid.UUID,
    payload: TaskCreate,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).create_task(user_id, project_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.post("/{project_id}/tasks/reorder")
async def reorder_tasks(
    request: Request,
    project_id: uuid.UUID,
    payload: TaskReorder,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).reorder_tasks(
            user_id, project_id, payload.group_id, payload.ids
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.patch("/{project_id}/tasks/{task_id}")
async def update_task(
    request: Request,
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    payload: TaskUpdate,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).update_task(
            user_id, project_id, task_id, payload
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


@router.delete("/{project_id}/tasks/{task_id}")
async def delete_task(
    request: Request,
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).delete_task(user_id, project_id, task_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc
