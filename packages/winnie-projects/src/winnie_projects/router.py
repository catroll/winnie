"""HTTP surface for the owner's projects.

Every route is scoped to the authenticated account. A missing row and another
account's row are both 404. Validation failures are 400. The capability answers
503 when the host has no database to store the rows in.

Three routers share one capability because the CLI addresses three things:

* ``/projects`` — the board: projects, groups, tasks, trash.
* ``/tasks`` — one task by key anywhere, and a filtered slice across projects.
* ``/labels`` — the tag vocabulary.

A machine token may be read-only. That is enforced once, in the shared auth
dependency, so a route added later cannot forget it.
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from winnie_core.auth.dependencies import get_user_id
from winnie_projects.schemas import (
    Board,
    AliasCreate,
    CommentCreate,
    CommentView,
    DocumentUpdate,
    GroupCreate,
    GroupUpdate,
    LabelCreate,
    LabelList,
    LabelUpdate,
    LabelView,
    LessonCreate,
    LessonSummary,
    LessonUpdate,
    LessonView,
    MemoCreate,
    MemoSummary,
    MemoUpdate,
    MemoView,
    ProjectCreate,
    ProjectList,
    ProjectUpdate,
    ProjectView,
    Reorder,
    TaskCreate,
    TaskDetail,
    TaskPage,
    TaskReorder,
    TaskUpdate,
    TrashPage,
)
from winnie_projects.service import (
    ProjectError,
    ProjectNotFound,
    ProjectService,
    TRASH_RETENTION_DAYS,
)

router = APIRouter()
projects = APIRouter(prefix="/projects", tags=["projects"])
tasks = APIRouter(prefix="/tasks", tags=["tasks"])
labels = APIRouter(prefix="/labels", tags=["labels"])


def get_service(request: Request) -> ProjectService:
    service = getattr(request.app.state, "project_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="projects are disabled")
    return service


def _http_error(exc: ProjectError) -> HTTPException:
    status = 404 if isinstance(exc, ProjectNotFound) else 400
    return HTTPException(status_code=status, detail=str(exc))



# -- projects -------------------------------------------------------------


@projects.get("")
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


@projects.post("", status_code=201)
async def create_project(
    request: Request,
    payload: ProjectCreate,
    user_id: str = Depends(get_user_id),
) -> ProjectView:
    try:
        return await get_service(request).create_project(user_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.get("/{project_id}")
async def read_project(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).board(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.patch("/{project_id}")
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


@projects.delete("/{project_id}", status_code=204)
async def delete_project(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> None:
    try:
        await get_service(request).delete_project(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.patch("/{project_id}/documents")
async def update_project_documents(
    request: Request,
    project_id: uuid.UUID,
    payload: DocumentUpdate,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).update_documents(
            user_id, project_id, payload
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


# -- lessons --------------------------------------------------------------


@projects.get("/{project_id}/lessons")
async def list_lessons(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> list[LessonSummary]:
    try:
        return await get_service(request).list_lessons(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.post("/{project_id}/lessons", status_code=201)
async def create_lesson(
    request: Request,
    project_id: uuid.UUID,
    payload: LessonCreate,
    user_id: str = Depends(get_user_id),
) -> LessonView:
    try:
        return await get_service(request).create_lesson(user_id, project_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.get("/{project_id}/lessons/{lesson_id}")
async def read_lesson(
    request: Request,
    project_id: uuid.UUID,
    lesson_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> LessonView:
    try:
        return await get_service(request).lesson(user_id, project_id, lesson_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.patch("/{project_id}/lessons/{lesson_id}")
async def update_lesson(
    request: Request,
    project_id: uuid.UUID,
    lesson_id: uuid.UUID,
    payload: LessonUpdate,
    user_id: str = Depends(get_user_id),
) -> LessonView:
    try:
        return await get_service(request).update_lesson(
            user_id, project_id, lesson_id, payload
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.delete("/{project_id}/lessons/{lesson_id}", status_code=204)
async def delete_lesson(
    request: Request,
    project_id: uuid.UUID,
    lesson_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> None:
    try:
        await get_service(request).delete_lesson(user_id, project_id, lesson_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


# -- memos ----------------------------------------------------------------


@projects.get("/{project_id}/memos")
async def list_memos(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> list[MemoSummary]:
    try:
        return await get_service(request).list_memos(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.post("/{project_id}/memos", status_code=201)
async def create_memo(
    request: Request,
    project_id: uuid.UUID,
    payload: MemoCreate,
    user_id: str = Depends(get_user_id),
) -> MemoView:
    try:
        return await get_service(request).create_memo(user_id, project_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.get("/{project_id}/memos/{memo_id}")
async def read_memo(
    request: Request,
    project_id: uuid.UUID,
    memo_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> MemoView:
    try:
        return await get_service(request).memo(user_id, project_id, memo_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.patch("/{project_id}/memos/{memo_id}")
async def update_memo(
    request: Request,
    project_id: uuid.UUID,
    memo_id: uuid.UUID,
    payload: MemoUpdate,
    user_id: str = Depends(get_user_id),
) -> MemoView:
    try:
        return await get_service(request).update_memo(
            user_id, project_id, memo_id, payload
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.delete("/{project_id}/memos/{memo_id}", status_code=204)
async def delete_memo(
    request: Request,
    project_id: uuid.UUID,
    memo_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> None:
    try:
        await get_service(request).delete_memo(user_id, project_id, memo_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


# -- groups ---------------------------------------------------------------


@projects.post("/{project_id}/groups", status_code=201)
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


@projects.post("/{project_id}/groups/reorder")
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


@projects.patch("/{project_id}/groups/{group_id}")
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


@projects.delete("/{project_id}/groups/{group_id}")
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


# -- tasks inside a project ----------------------------------------------


@projects.post("/{project_id}/tasks", status_code=201)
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


@projects.post("/{project_id}/tasks/reorder")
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


@projects.get("/{project_id}/tasks/{task_id}")
async def read_task(
    request: Request,
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> TaskDetail:
    try:
        return await get_service(request).task_detail(user_id, project_id, task_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.patch("/{project_id}/tasks/{task_id}")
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


@projects.delete("/{project_id}/tasks/{task_id}")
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


@projects.post("/{project_id}/tasks/{task_id}/restore")
async def restore_task(
    request: Request,
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> Board:
    try:
        return await get_service(request).restore_task(user_id, project_id, task_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.post("/{project_id}/tasks/{task_id}/aliases", status_code=201)
async def add_task_alias(
    request: Request,
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    payload: AliasCreate,
    user_id: str = Depends(get_user_id),
) -> dict[str, str]:
    try:
        alias = await get_service(request).add_alias(
            user_id, project_id, task_id, payload.alias
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return {"alias": alias}


@projects.get("/{project_id}/trash")
async def read_trash(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> TrashPage:
    try:
        return await get_service(request).trash(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.post("/{project_id}/trash/purge")
async def purge_trash(
    request: Request,
    project_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> dict[str, int]:
    try:
        await get_service(request).board(user_id, project_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc
    removed = await get_service(request).purge_expired_trash(user_id)
    return {"purged": removed, "retention_days": TRASH_RETENTION_DAYS}


@projects.get("/{project_id}/tasks/{task_id}/comments")
async def list_comments(
    request: Request,
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> list[CommentView]:
    try:
        return await get_service(request).list_comments(user_id, project_id, task_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@projects.post(
    "/{project_id}/tasks/{task_id}/comments", status_code=201
)
async def add_comment(
    request: Request,
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    payload: CommentCreate,
    user_id: str = Depends(get_user_id),
) -> CommentView:
    try:
        return await get_service(request).add_comment(
            user_id, project_id, task_id, payload.body
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc


# -- tasks anywhere -------------------------------------------------------


@tasks.get("")
async def list_tasks(
    request: Request,
    project_id: uuid.UUID | None = Query(default=None, alias="project"),
    status: str = Query(default="all", pattern="^(open|done|all)$"),
    label: list[str] = Query(default=[]),
    priority: str | None = Query(default=None),
    due_before: date | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=1000),
    user_id: str = Depends(get_user_id),
) -> TaskPage:
    if priority is not None and priority not in {"P0", "P1", "P2", "P3", "none"}:
        raise HTTPException(status_code=400, detail="unknown priority")
    return await get_service(request).list_tasks(
        user_id,
        project_id=project_id,
        open_only=status == "open",
        done_only=status == "done",
        labels=label,
        priority=priority,
        due_before=due_before,
        search=search,
        limit=limit,
    )


@tasks.get("/{ref}")
async def read_task_by_ref(
    request: Request,
    ref: str,
    user_id: str = Depends(get_user_id),
) -> TaskDetail:
    try:
        return await get_service(request).resolve_task(user_id, ref)
    except ProjectError as exc:
        raise _http_error(exc) from exc


# -- labels ---------------------------------------------------------------


@labels.get("")
async def list_labels(
    request: Request,
    user_id: str = Depends(get_user_id),
) -> LabelList:
    return LabelList(labels=await get_service(request).list_labels(user_id))


@labels.post("", status_code=201)
async def create_label(
    request: Request,
    payload: LabelCreate,
    user_id: str = Depends(get_user_id),
) -> LabelView:
    try:
        return await get_service(request).create_label(user_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@labels.patch("/{label_id}")
async def update_label(
    request: Request,
    label_id: uuid.UUID,
    payload: LabelUpdate,
    user_id: str = Depends(get_user_id),
) -> LabelView:
    try:
        return await get_service(request).update_label(user_id, label_id, payload)
    except ProjectError as exc:
        raise _http_error(exc) from exc


@labels.delete("/{label_id}", status_code=204)
async def delete_label(
    request: Request,
    label_id: uuid.UUID,
    user_id: str = Depends(get_user_id),
) -> None:
    try:
        await get_service(request).delete_label(user_id, label_id)
    except ProjectError as exc:
        raise _http_error(exc) from exc


router.include_router(projects)
router.include_router(tasks)
router.include_router(labels)
