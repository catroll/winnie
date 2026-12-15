"""The project store.

Ownership is the user id on every row. A missing row and a row that belongs to
someone else are the same 404, so one account cannot probe another's ids.

Three rules are deliberate and easy to "simplify" wrongly:

* Deleting a group returns its tasks to the backlog, in their previous order.
  The group was a plan; the tasks are the work.
* Marking a group shipped records ``shipped_at`` and leaves every task as it
  was. Leftover tasks are what missed the version, and completing them would
  hide that.
* A task's ``number`` is allocated once and never reused, including after a
  delete. A key that has been quoted in a commit or a comment must keep naming
  the same task.

Deleting a task is reversible for :data:`TRASH_RETENTION_DAYS`; a delete only
sets ``deleted_at``, and a restore past the window is refused rather than
silently resurrecting a row nobody remembers.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from winnie_projects.models import (
    Label,
    Project,
    ProjectLesson,
    ProjectMemo,
    Task,
    TaskAlias,
    TaskComment,
    TaskEvent,
    TaskGroup,
    TaskLabel,
    iso_date,
    iso_utc,
    utcnow,
)
from winnie_projects.schemas import (
    ActivityEntry,
    Board,
    CommentView,
    DocumentUpdate,
    EventView,
    GroupCreate,
    GroupUpdate,
    GroupView,
    LabelCreate,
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
    ProjectDocuments,
    ProjectList,
    ProjectListItem,
    ProjectUpdate,
    ProjectView,
    TaskCreate,
    TaskDetail,
    TaskPage,
    TaskUpdate,
    TaskView,
    TrashPage,
)

TRASH_RETENTION_DAYS = 30

# A key as a person writes it: an optional prefix, a dash, and a number.
KEY_PATTERN = re.compile(r"^([A-Za-z][A-Za-z0-9]{0,7})-(\d{1,9})$")


class ProjectError(Exception):
    """An operation the caller can correct, or a row they cannot see."""


class ProjectNotFound(ProjectError):
    pass


class ProjectInvalid(ProjectError):
    pass


def task_key(identifier: str | None, number: int) -> str:
    """The human handle for a task. Without a prefix the number stands alone."""
    if identifier:
        return f"{identifier}-{number}"
    return f"#{number}"


def _project_view(row: Project) -> ProjectView:
    return ProjectView(
        id=str(row.id),
        name=row.name,
        description=row.description,
        kind=row.kind,
        status=row.status,
        identifier=row.identifier or "",
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
        content_updated_at=iso_utc(row.content_updated_at),
    )


def _documents_view(row: Project) -> ProjectDocuments:
    return ProjectDocuments(
        requirements=row.requirements,
        roadmap=row.roadmap,
    )


def _lesson_summary(row: ProjectLesson) -> LessonSummary:
    return LessonSummary(
        id=str(row.id),
        project_id=str(row.project_id),
        slug=row.slug,
        title=row.title,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
    )


def _lesson_view(row: ProjectLesson) -> LessonView:
    return LessonView(
        **_lesson_summary(row).model_dump(),
        body=row.body,
    )


def _memo_summary(row: ProjectMemo) -> MemoSummary:
    return MemoSummary(
        id=str(row.id),
        project_id=str(row.project_id),
        title=row.title,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
    )


def _memo_view(row: ProjectMemo) -> MemoView:
    return MemoView(
        **_memo_summary(row).model_dump(),
        body=row.body,
    )


def _label_view(row: Label) -> LabelView:
    return LabelView(id=str(row.id), name=row.name, color=row.color)


def _comment_view(row: TaskComment) -> CommentView:
    return CommentView(
        id=str(row.id),
        task_id=str(row.task_id),
        body=row.body,
        created_at=iso_utc(row.created_at),
    )


def _event_view(row: TaskEvent) -> EventView:
    return EventView(
        id=str(row.id),
        task_id=str(row.task_id),
        kind=row.kind,
        from_value=row.from_value,
        to_value=row.to_value,
        created_at=iso_utc(row.created_at),
    )


def _task_view(
    row: Task,
    *,
    project: Project,
    labels: list[LabelView] | None = None,
    comment_count: int = 0,
) -> TaskView:
    return TaskView(
        id=str(row.id),
        project_id=str(row.project_id),
        project_name=project.name,
        project_identifier=project.identifier or "",
        group_id=None if row.group_id is None else str(row.group_id),
        number=row.number,
        key=task_key(project.identifier, row.number),
        title=row.title,
        notes=row.notes,
        status=row.status,
        priority=row.priority,
        due_on=iso_date(row.due_on),
        position=row.position,
        labels=labels or [],
        comment_count=comment_count,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
        completed_at=iso_utc(row.completed_at),
    )


def _group_view(row: TaskGroup, tasks: list[TaskView]) -> GroupView:
    return GroupView(
        id=str(row.id),
        project_id=str(row.project_id),
        name=row.name,
        goal=row.goal,
        status=row.status,
        target_on=iso_date(row.target_on),
        shipped_at=iso_utc(row.shipped_at),
        position=row.position,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
        tasks=tasks,
    )


class ProjectService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    # -- projects ---------------------------------------------------------

    async def list_projects(
        self,
        user_id: str,
        *,
        status: str | None = None,
        include_archived: bool = False,
    ) -> ProjectList:
        async with self.session_factory() as session:
            # The list only needs the card fields. The three documents are
            # large Markdown bodies, so leave them on the table until a reader
            # opens the project.
            stmt = select(Project).options(
                defer(Project.requirements),
                defer(Project.roadmap),
            ).where(Project.user_id == user_id)
            if status:
                stmt = stmt.where(Project.status == status)
            elif not include_archived:
                stmt = stmt.where(Project.status != "archived")
            stmt = stmt.order_by(Project.updated_at.desc(), Project.name)
            projects = list(await session.scalars(stmt))
            ids = [row.id for row in projects]
            task_counts: dict[uuid.UUID, dict[str, int]] = defaultdict(dict)
            open_groups: dict[uuid.UUID, int] = {}
            if ids:
                task_rows = await session.execute(
                    select(Task.project_id, Task.status, func.count())
                    .where(
                        Task.user_id == user_id,
                        Task.project_id.in_(ids),
                        Task.deleted_at.is_(None),
                    )
                    .group_by(Task.project_id, Task.status)
                )
                for project_id, task_status, count in task_rows:
                    task_counts[project_id][task_status] = int(count)
                group_rows = await session.execute(
                    select(TaskGroup.project_id, func.count())
                    .where(
                        TaskGroup.user_id == user_id,
                        TaskGroup.project_id.in_(ids),
                        TaskGroup.status == "open",
                    )
                    .group_by(TaskGroup.project_id)
                )
                open_groups = {
                    project_id: int(count) for project_id, count in group_rows
                }
            items = []
            for row in projects:
                counts = task_counts.get(row.id, {})
                view = _project_view(row)
                done = counts.get("done", 0)
                # "Open" is every task that is not done, dropped included: a
                # dropped task is still unresolved work, not a finished one.
                total = sum(counts.values())
                items.append(
                    ProjectListItem(
                        **view.model_dump(),
                        open_tasks=total - done,
                        doing_tasks=counts.get("doing", 0),
                        done_tasks=done,
                        open_groups=open_groups.get(row.id, 0),
                    )
                )
            return ProjectList(projects=items)

    async def create_project(self, user_id: str, payload: ProjectCreate) -> ProjectView:
        async with self.session_factory() as session:
            await self._claim_identifier(session, user_id, payload.identifier, None)
            now = utcnow()
            row = Project(
                user_id=user_id,
                name=payload.name,
                description=payload.description,
                kind=payload.kind,
                status="active",
                identifier=payload.identifier,
                created_at=now,
                updated_at=now,
                content_updated_at=now if payload.description else None,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return _project_view(row)

    async def board(self, user_id: str, project_id: uuid.UUID) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            return await self._board(session, project)

    async def update_project(
        self, user_id: str, project_id: uuid.UUID, payload: ProjectUpdate
    ) -> ProjectView:
        async with self.session_factory() as session:
            row = await self._project(session, user_id, project_id)
            data = payload.model_dump(exclude_unset=True)
            if "identifier" in data:
                await self._claim_identifier(session, user_id, data["identifier"], row.id)
            if "description" in data and data["description"] != row.description:
                row.content_updated_at = utcnow()
            for field in ("name", "description", "kind", "status", "identifier"):
                if field in data:
                    setattr(row, field, data[field])
            row.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            return _project_view(row)

    async def update_documents(
        self, user_id: str, project_id: uuid.UUID, payload: DocumentUpdate
    ) -> Board:
        """Replace the named documents; a field left out keeps its body.

        A call that names no document is refused. Sending the body a document
        already has is fine: a console retry stays a no-op instead of an error.
        """
        async with self.session_factory() as session:
            row = await self._project(session, user_id, project_id)
            # An explicit null is not a clear; the empty string is.
            data = {
                key: value
                for key, value in payload.model_dump(exclude_unset=True).items()
                if value is not None
            }
            if not data:
                raise ProjectInvalid(
                    "nothing to update; send requirements or roadmap"
                )
            changed = False
            for field in ("requirements", "roadmap"):
                if field in data and getattr(row, field) != data[field]:
                    setattr(row, field, data[field])
                    changed = True
            if changed:
                now = utcnow()
                row.updated_at = now
                row.content_updated_at = now
                await session.commit()
                await session.refresh(row)
            return await self._board(session, row)

    async def delete_project(self, user_id: str, project_id: uuid.UUID) -> None:
        async with self.session_factory() as session:
            row = await self._project(session, user_id, project_id)
            # Children first: SQLite does not enforce the foreign keys unless
            # the connection pragma is on, and a project delete must not leave
            # tasks behind either way.
            task_ids = list(
                await session.scalars(select(Task.id).where(Task.project_id == row.id))
            )
            if task_ids:
                await session.execute(
                    delete(TaskComment).where(TaskComment.task_id.in_(task_ids))
                )
                await session.execute(
                    delete(TaskEvent).where(TaskEvent.task_id.in_(task_ids))
                )
                await session.execute(
                    delete(TaskLabel).where(TaskLabel.task_id.in_(task_ids))
                )
            await session.execute(
                delete(TaskAlias).where(TaskAlias.project_id == row.id)
            )
            await session.execute(delete(Task).where(Task.project_id == row.id))
            await session.execute(
                delete(TaskGroup).where(TaskGroup.project_id == row.id)
            )
            await session.execute(
                delete(ProjectMemo).where(ProjectMemo.project_id == row.id)
            )
            await session.execute(
                delete(ProjectLesson).where(ProjectLesson.project_id == row.id)
            )
            await session.delete(row)
            await session.commit()

    # -- lessons ----------------------------------------------------------

    async def list_lessons(
        self, user_id: str, project_id: uuid.UUID
    ) -> list[LessonSummary]:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            rows = await session.scalars(
                select(ProjectLesson)
                .where(
                    ProjectLesson.project_id == project.id,
                    ProjectLesson.user_id == user_id,
                )
                .order_by(ProjectLesson.slug.desc())
            )
            return [_lesson_summary(row) for row in rows]

    async def lesson(
        self, user_id: str, project_id: uuid.UUID, lesson_id: uuid.UUID
    ) -> LessonView:
        async with self.session_factory() as session:
            return _lesson_view(
                await self._lesson(session, user_id, project_id, lesson_id)
            )

    async def create_lesson(
        self, user_id: str, project_id: uuid.UUID, payload: LessonCreate
    ) -> LessonView:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            existing = await session.scalar(
                select(ProjectLesson.id).where(
                    ProjectLesson.project_id == project.id,
                    func.lower(ProjectLesson.slug) == payload.slug.lower(),
                )
            )
            if existing is not None:
                raise ProjectInvalid(
                    f"a lesson with slug {payload.slug!r} already exists"
                )
            now = utcnow()
            row = ProjectLesson(
                project_id=project.id,
                user_id=user_id,
                slug=payload.slug,
                title=payload.title,
                body=payload.body,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return _lesson_view(row)

    async def update_lesson(
        self,
        user_id: str,
        project_id: uuid.UUID,
        lesson_id: uuid.UUID,
        payload: LessonUpdate,
    ) -> LessonView:
        async with self.session_factory() as session:
            row = await self._lesson(session, user_id, project_id, lesson_id)
            data = {
                key: value
                for key, value in payload.model_dump(exclude_unset=True).items()
                if value is not None
            }
            if not data:
                raise ProjectInvalid("nothing to update; send a title or a body")
            changed = False
            for field in ("title", "body"):
                if field in data and getattr(row, field) != data[field]:
                    setattr(row, field, data[field])
                    changed = True
            if changed:
                row.updated_at = utcnow()
                await session.commit()
                await session.refresh(row)
            return _lesson_view(row)

    async def delete_lesson(
        self, user_id: str, project_id: uuid.UUID, lesson_id: uuid.UUID
    ) -> None:
        async with self.session_factory() as session:
            row = await self._lesson(session, user_id, project_id, lesson_id)
            await session.delete(row)
            await session.commit()

    # -- memos ------------------------------------------------------------

    async def list_memos(
        self, user_id: str, project_id: uuid.UUID
    ) -> list[MemoSummary]:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            rows = await session.scalars(
                select(ProjectMemo)
                .where(
                    ProjectMemo.project_id == project.id,
                    ProjectMemo.user_id == user_id,
                )
                .order_by(
                    ProjectMemo.updated_at.desc(), ProjectMemo.created_at.desc()
                )
            )
            return [_memo_summary(row) for row in rows]

    async def memo(
        self, user_id: str, project_id: uuid.UUID, memo_id: uuid.UUID
    ) -> MemoView:
        async with self.session_factory() as session:
            return _memo_view(
                await self._memo(session, user_id, project_id, memo_id)
            )

    async def create_memo(
        self, user_id: str, project_id: uuid.UUID, payload: MemoCreate
    ) -> MemoView:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            now = utcnow()
            row = ProjectMemo(
                project_id=project.id,
                user_id=user_id,
                title=payload.title,
                body=payload.body,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return _memo_view(row)

    async def update_memo(
        self,
        user_id: str,
        project_id: uuid.UUID,
        memo_id: uuid.UUID,
        payload: MemoUpdate,
    ) -> MemoView:
        async with self.session_factory() as session:
            row = await self._memo(session, user_id, project_id, memo_id)
            data = {
                key: value
                for key, value in payload.model_dump(exclude_unset=True).items()
                if value is not None
            }
            if not data:
                raise ProjectInvalid("nothing to update; send a title or a body")
            changed = False
            for field in ("title", "body"):
                if field in data and getattr(row, field) != data[field]:
                    setattr(row, field, data[field])
                    changed = True
            if changed:
                row.updated_at = utcnow()
                await session.commit()
                await session.refresh(row)
            return _memo_view(row)

    async def delete_memo(
        self, user_id: str, project_id: uuid.UUID, memo_id: uuid.UUID
    ) -> None:
        async with self.session_factory() as session:
            row = await self._memo(session, user_id, project_id, memo_id)
            await session.delete(row)
            await session.commit()

    # -- groups -----------------------------------------------------------

    async def create_group(
        self, user_id: str, project_id: uuid.UUID, payload: GroupCreate
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            now = utcnow()
            row = TaskGroup(
                project_id=project.id,
                user_id=user_id,
                name=payload.name,
                goal=payload.goal,
                target_on=payload.target_on,
                position=await self._next_group_position(session, project.id),
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def update_group(
        self,
        user_id: str,
        project_id: uuid.UUID,
        group_id: uuid.UUID,
        payload: GroupUpdate,
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            row = await self._group(session, user_id, project.id, group_id)
            data = payload.model_dump(exclude_unset=True)
            for field in ("name", "goal", "target_on"):
                if field in data:
                    setattr(row, field, data[field])
            if "status" in data:
                self._apply_group_status(row, data["status"])
            now = utcnow()
            row.updated_at = now
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def delete_group(
        self, user_id: str, project_id: uuid.UUID, group_id: uuid.UUID
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            row = await self._group(session, user_id, project.id, group_id)
            tasks = list(
                await session.scalars(
                    select(Task)
                    .where(Task.group_id == row.id, Task.user_id == user_id)
                    .order_by(Task.position, Task.created_at)
                )
            )
            start = await self._next_task_position(session, project.id, None)
            now = utcnow()
            for offset, task in enumerate(tasks):
                task.group_id = None
                task.position = start + offset
                task.updated_at = now
            await session.delete(row)
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def reorder_groups(
        self, user_id: str, project_id: uuid.UUID, ids: list[uuid.UUID]
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            groups = list(
                await session.scalars(
                    select(TaskGroup).where(
                        TaskGroup.project_id == project.id,
                        TaskGroup.user_id == user_id,
                    )
                )
            )
            self._require_exact([row.id for row in groups], ids, "group")
            order = {group_id: index for index, group_id in enumerate(ids)}
            now = utcnow()
            for row in groups:
                row.position = order[row.id]
                row.updated_at = now
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    # -- tasks ------------------------------------------------------------

    async def create_task(
        self, user_id: str, project_id: uuid.UUID, payload: TaskCreate
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            if payload.group_id is not None:
                await self._group(session, user_id, project.id, payload.group_id)
            now = utcnow()
            done = payload.status == "done"
            row = Task(
                project_id=project.id,
                group_id=payload.group_id,
                user_id=user_id,
                title=payload.title,
                notes=payload.notes,
                status=payload.status,
                priority=payload.priority,
                due_on=payload.due_on,
                # Only an explicit time is kept. A task imported as done
                # without one stays null: inventing "now" would claim it
                # finished at import time, which is a fabricated fact.
                completed_at=self._naive_utc(payload.completed_at) if done else None,
                number=await self._next_task_number(session, project.id),
                position=await self._next_task_position(
                    session, project.id, payload.group_id
                ),
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.flush()
            await self._set_task_labels(session, user_id, row, payload.labels)
            self._record_event(session, user_id, row, "created")
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def update_task(
        self,
        user_id: str,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
        payload: TaskUpdate,
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            row = await self._task(session, user_id, project.id, task_id)
            data = payload.model_dump(exclude_unset=True)
            # Every change is recorded before it is applied, with the value
            # the field had; the history is what the next reader needs, and
            # only the row's old value can describe it.
            if "title" in data and data["title"] != row.title:
                self._record_event(session, user_id, row, "title", row.title, data["title"])
                row.title = data["title"]
            if "notes" in data and data["notes"] != row.notes:
                # The description is up to 8000 characters; the event says it
                # changed rather than keeping a second copy of both versions.
                self._record_event(session, user_id, row, "notes")
                row.notes = data["notes"]
            if "priority" in data and data["priority"] != row.priority:
                self._record_event(
                    session, user_id, row, "priority", row.priority, data["priority"]
                )
                row.priority = data["priority"]
            if "due_on" in data and data["due_on"] != row.due_on:
                self._record_event(
                    session, user_id, row, "due", iso_date(row.due_on), iso_date(data["due_on"])
                )
                row.due_on = data["due_on"]
            if "status" in data:
                before = row.status
                if self._apply_task_status(row, data["status"]):
                    self._record_event(
                        session, user_id, row, "status", before, data["status"]
                    )
            if "group_id" in data and data["group_id"] != row.group_id:
                new_group = data["group_id"]
                if new_group is not None:
                    await self._group(session, user_id, project.id, new_group)
                # Position is computed before the row changes bucket, so the
                # max query cannot count this task as already there.
                row.position = await self._next_task_position(
                    session, project.id, new_group
                )
                names = await self._group_names(
                    session, user_id, project.id, [row.group_id, new_group]
                )
                self._record_event(
                    session,
                    user_id,
                    row,
                    "group",
                    names.get(row.group_id, "") if row.group_id else "",
                    names.get(new_group, "") if new_group else "",
                )
                row.group_id = new_group
            if "labels" in data and data["labels"] is not None:
                before = await self._labels_for_tasks(session, user_id, [row.id])
                old_names = [label.name for label in before.get(row.id, [])]
                await self._set_task_labels(session, user_id, row, data["labels"])
                # The stored order is by name, so compare the sets: sending the
                # same labels in a different order is not a change.
                if {name.casefold() for name in old_names} != {
                    name.casefold() for name in data["labels"]
                }:
                    self._record_event(
                        session,
                        user_id,
                        row,
                        "labels",
                        ", ".join(old_names),
                        ", ".join(data["labels"]),
                    )
            now = utcnow()
            row.updated_at = now
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def delete_task(
        self, user_id: str, project_id: uuid.UUID, task_id: uuid.UUID
    ) -> Board:
        """Move a task to the trash. It stays restorable for the retention window."""
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            row = await self._task(session, user_id, project.id, task_id)
            now = utcnow()
            row.deleted_at = now
            row.updated_at = now
            self._record_event(session, user_id, row, "deleted")
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def restore_task(
        self, user_id: str, project_id: uuid.UUID, task_id: uuid.UUID
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            row = await self._task(
                session, user_id, project.id, task_id, include_deleted=True
            )
            if row.deleted_at is None:
                raise ProjectInvalid("task is not in the trash")
            self._require_restorable(row.deleted_at)
            now = utcnow()
            row.deleted_at = None
            row.updated_at = now
            self._record_event(session, user_id, row, "restored")
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def trash(self, user_id: str, project_id: uuid.UUID) -> TrashPage:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            rows = list(
                await session.scalars(
                    select(Task)
                    .where(
                        Task.project_id == project.id,
                        Task.user_id == user_id,
                        Task.deleted_at.is_not(None),
                    )
                    .order_by(Task.deleted_at.desc())
                )
            )
            return TrashPage(
                tasks=[
                    _task_view(row, project=project) for row in rows
                ],
                retention_days=TRASH_RETENTION_DAYS,
            )

    async def purge_expired_trash(self, user_id: str) -> int:
        """Delete tasks whose restore window has closed. Returns the row count."""
        cutoff = utcnow() - timedelta(days=TRASH_RETENTION_DAYS)
        async with self.session_factory() as session:
            rows = list(
                await session.scalars(
                    select(Task).where(
                        Task.user_id == user_id,
                        Task.deleted_at.is_not(None),
                        Task.deleted_at < cutoff,
                    )
                )
            )
            if not rows:
                return 0
            ids = [row.id for row in rows]
            await session.execute(delete(TaskLabel).where(TaskLabel.task_id.in_(ids)))
            await session.execute(
                delete(TaskComment).where(TaskComment.task_id.in_(ids))
            )
            await session.execute(
                delete(TaskEvent).where(TaskEvent.task_id.in_(ids))
            )
            await session.execute(delete(Task).where(Task.id.in_(ids)))
            await session.commit()
            return len(ids)

    async def reorder_tasks(
        self,
        user_id: str,
        project_id: uuid.UUID,
        group_id: uuid.UUID | None,
        ids: list[uuid.UUID],
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            if group_id is not None:
                await self._group(session, user_id, project.id, group_id)
            stmt = select(Task).where(
                Task.project_id == project.id,
                Task.user_id == user_id,
                Task.deleted_at.is_(None),
            )
            if group_id is None:
                stmt = stmt.where(Task.group_id.is_(None))
            else:
                stmt = stmt.where(Task.group_id == group_id)
            tasks = list(await session.scalars(stmt))
            self._require_exact([row.id for row in tasks], ids, "task")
            order = {task_id: index for index, task_id in enumerate(ids)}
            now = utcnow()
            for row in tasks:
                row.position = order[row.id]
                row.updated_at = now
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    # -- one task, addressed by key --------------------------------------

    async def resolve_task(self, user_id: str, ref: str) -> TaskDetail:
        """Find a task by UUID, key (``H-27``) or older alias (``H-038``)."""
        async with self.session_factory() as session:
            row = await self._resolve(session, user_id, ref)
            project = await self._project(session, user_id, row.project_id)
            return await self._task_detail(session, project, row)

    async def task_detail(
        self, user_id: str, project_id: uuid.UUID, task_id: uuid.UUID
    ) -> TaskDetail:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            row = await self._task(
                session, user_id, project.id, task_id, include_deleted=True
            )
            return await self._task_detail(session, project, row)

    async def _task_detail(
        self, session: AsyncSession, project: Project, row: Task
    ) -> TaskDetail:
        labels = await self._labels_for_tasks(session, project.user_id, [row.id])
        comments = list(
            await session.scalars(
                select(TaskComment)
                .where(TaskComment.task_id == row.id, TaskComment.user_id == project.user_id)
                .order_by(TaskComment.created_at)
            )
        )
        events = list(
            await session.scalars(
                select(TaskEvent)
                .where(TaskEvent.task_id == row.id, TaskEvent.user_id == project.user_id)
                .order_by(TaskEvent.created_at)
            )
        )
        return TaskDetail(
            **_task_view(
                row,
                project=project,
                labels=labels.get(row.id, []),
                comment_count=len(comments),
            ).model_dump(),
            comments=[_comment_view(comment) for comment in comments],
            events=[_event_view(event) for event in events],
            activity=self._activity(comments, events),
        )

    @staticmethod
    def _activity(
        comments: list[TaskComment], events: list[TaskEvent]
    ) -> list[ActivityEntry]:
        """Merge both trails into one stream, oldest first.

        A comment sorts after a change recorded in the same second: the change
        is what the comment usually explains.
        """
        rows: list[tuple[datetime, int, ActivityEntry]] = [
            (
                comment.created_at,
                1,
                ActivityEntry(
                    id=str(comment.id),
                    kind="comment",
                    body=comment.body,
                    created_at=iso_utc(comment.created_at),
                ),
            )
            for comment in comments
        ]
        for event in events:
            rows.append(
                (
                    event.created_at,
                    0,
                    ActivityEntry(
                        id=str(event.id),
                        kind=event.kind,
                        from_value=event.from_value,
                        to_value=event.to_value,
                        created_at=iso_utc(event.created_at),
                    ),
                )
            )
        rows.sort(key=lambda entry: (entry[0], entry[1]))
        return [entry for _, _, entry in rows]

    async def _resolve(self, session: AsyncSession, user_id: str, ref: str) -> Task:
        text = ref.strip()
        try:
            candidate = uuid.UUID(text)
        except ValueError:
            candidate = None
        if candidate is not None:
            row = await session.scalar(
                select(Task).where(Task.id == candidate, Task.user_id == user_id)
            )
            if row is not None:
                return row
            raise ProjectNotFound("task not found")

        match = KEY_PATTERN.fullmatch(text)
        if match is not None:
            prefix, number = match.group(1).upper(), int(match.group(2))
            row = await session.scalar(
                select(Task)
                .join(Project, Project.id == Task.project_id)
                .where(
                    Task.user_id == user_id,
                    Task.number == number,
                    func.upper(Project.identifier) == prefix,
                )
            )
            if row is not None:
                return row

        alias = await self._alias_target(session, user_id, text)
        if alias is not None:
            return alias
        raise ProjectNotFound(f"no task matches {ref!r}")

    async def _alias_target(
        self, session: AsyncSession, user_id: str, text: str
    ) -> Task | None:
        """Prefer the project named by the alias's prefix, as ``eqr-task`` did."""
        stmt = (
            select(Task, Project.identifier)
            .join(Project, Project.id == Task.project_id)
            .join(TaskAlias, TaskAlias.task_id == Task.id)
            .where(Task.user_id == user_id, func.lower(TaskAlias.alias) == text.lower())
        )
        rows = list((await session.execute(stmt)).all())
        if not rows:
            return None
        match = KEY_PATTERN.fullmatch(text)
        if match is not None:
            wanted = match.group(1).upper()
            for task, identifier in rows:
                if (identifier or "").upper() == wanted:
                    return task
        return rows[0][0]

    # -- search and filtering --------------------------------------------

    async def list_tasks(
        self,
        user_id: str,
        *,
        project_id: uuid.UUID | None = None,
        open_only: bool = False,
        done_only: bool = False,
        labels: list[str] | None = None,
        priority: str | None = None,
        due_before: date | None = None,
        search: str | None = None,
        limit: int | None = None,
    ) -> TaskPage:
        async with self.session_factory() as session:
            stmt = (
                select(Task, Project)
                .join(Project, Project.id == Task.project_id)
                .where(Task.user_id == user_id, Task.deleted_at.is_(None))
            )
            if project_id is not None:
                stmt = stmt.where(Task.project_id == project_id)
            if open_only and not done_only:
                stmt = stmt.where(Task.status != "done")
            if done_only:
                stmt = stmt.where(Task.status == "done")
            if priority:
                stmt = stmt.where(Task.priority == priority)
            if due_before is not None:
                stmt = stmt.where(
                    Task.due_on.is_not(None),
                    Task.due_on <= due_before,
                    Task.status != "done",
                )
            if search:
                pattern = f"%{search.strip()}%"
                stmt = stmt.where(
                    or_(Task.title.ilike(pattern), Task.notes.ilike(pattern))
                )
            stmt = stmt.order_by(Project.name, Task.number)
            rows = list((await session.execute(stmt)).all())

            wanted = [name.casefold() for name in (labels or []) if name.strip()]
            task_ids = [task.id for task, _ in rows]
            label_map = await self._labels_for_tasks(session, user_id, task_ids)
            counts = await self._comment_counts(session, task_ids)
            if wanted:
                rows = [
                    (task, project)
                    for task, project in rows
                    if all(
                        any(
                            label.name.casefold() == want
                            for label in label_map.get(task.id, [])
                        )
                        for want in wanted
                    )
                ]
            total = len(rows)
            if limit is not None:
                rows = rows[:limit]
            return TaskPage(
                tasks=[
                    _task_view(
                        task,
                        project=project,
                        labels=label_map.get(task.id, []),
                        comment_count=counts.get(task.id, 0),
                    )
                    for task, project in rows
                ],
                total=total,
            )

    # -- labels -----------------------------------------------------------

    async def list_labels(self, user_id: str) -> list[LabelView]:
        async with self.session_factory() as session:
            rows = list(
                await session.scalars(
                    select(Label)
                    .where(Label.user_id == user_id)
                    .order_by(func.lower(Label.name))
                )
            )
            return [_label_view(row) for row in rows]

    async def create_label(self, user_id: str, payload: LabelCreate) -> LabelView:
        async with self.session_factory() as session:
            row = await self._ensure_label(session, user_id, payload.name, payload.color)
            await session.commit()
            await session.refresh(row)
            return _label_view(row)

    async def update_label(
        self, user_id: str, label_id: uuid.UUID, payload: LabelUpdate
    ) -> LabelView:
        async with self.session_factory() as session:
            row = await session.scalar(
                select(Label).where(Label.id == label_id, Label.user_id == user_id)
            )
            if row is None:
                raise ProjectNotFound("label not found")
            data = payload.model_dump(exclude_unset=True)
            if "name" in data and data["name"] is not None:
                clash = await session.scalar(
                    select(Label).where(
                        Label.user_id == user_id,
                        func.lower(Label.name) == data["name"].lower(),
                        Label.id != row.id,
                    )
                )
                if clash is not None:
                    raise ProjectInvalid("a label with that name already exists")
                row.name = data["name"]
            if "color" in data and data["color"] is not None:
                row.color = data["color"]
            await session.commit()
            await session.refresh(row)
            return _label_view(row)

    async def delete_label(self, user_id: str, label_id: uuid.UUID) -> None:
        async with self.session_factory() as session:
            row = await session.scalar(
                select(Label).where(Label.id == label_id, Label.user_id == user_id)
            )
            if row is None:
                raise ProjectNotFound("label not found")
            await session.execute(delete(TaskLabel).where(TaskLabel.label_id == row.id))
            await session.delete(row)
            await session.commit()

    async def _ensure_label(
        self, session: AsyncSession, user_id: str, name: str, color: str = ""
    ) -> Label:
        """Find a label by name ignoring case, or create it."""
        row = await session.scalar(
            select(Label).where(
                Label.user_id == user_id, func.lower(Label.name) == name.lower()
            )
        )
        if row is not None:
            return row
        row = Label(user_id=user_id, name=name.strip(), color=color)
        session.add(row)
        await session.flush()
        return row

    async def _set_task_labels(
        self, session: AsyncSession, user_id: str, task: Task, names: list[str]
    ) -> None:
        await session.execute(delete(TaskLabel).where(TaskLabel.task_id == task.id))
        for name in names:
            label = await self._ensure_label(session, user_id, name)
            session.add(TaskLabel(task_id=task.id, label_id=label.id))

    async def _labels_for_tasks(
        self, session: AsyncSession, user_id: str, task_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[LabelView]]:
        if not task_ids:
            return {}
        rows = await session.execute(
            select(TaskLabel.task_id, Label)
            .join(Label, Label.id == TaskLabel.label_id)
            .where(TaskLabel.task_id.in_(task_ids), Label.user_id == user_id)
            .order_by(func.lower(Label.name))
        )
        grouped: dict[uuid.UUID, list[LabelView]] = defaultdict(list)
        for task_id, label in rows:
            grouped[task_id].append(_label_view(label))
        return grouped

    async def _comment_counts(
        self, session: AsyncSession, task_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        if not task_ids:
            return {}
        rows = await session.execute(
            select(TaskComment.task_id, func.count())
            .where(TaskComment.task_id.in_(task_ids))
            .group_by(TaskComment.task_id)
        )
        return {task_id: int(count) for task_id, count in rows}

    # -- comments ---------------------------------------------------------

    async def add_comment(
        self, user_id: str, project_id: uuid.UUID, task_id: uuid.UUID, body: str
    ) -> CommentView:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            task = await self._task(
                session, user_id, project.id, task_id, include_deleted=True
            )
            row = TaskComment(
                task_id=task.id,
                user_id=user_id,
                body=body,
                created_at=utcnow(),
            )
            session.add(row)
            task.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            return _comment_view(row)

    async def list_comments(
        self, user_id: str, project_id: uuid.UUID, task_id: uuid.UUID
    ) -> list[CommentView]:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            task = await self._task(
                session, user_id, project.id, task_id, include_deleted=True
            )
            rows = list(
                await session.scalars(
                    select(TaskComment)
                    .where(TaskComment.task_id == task.id)
                    .order_by(TaskComment.created_at)
                )
            )
            return [_comment_view(row) for row in rows]

    # -- internals --------------------------------------------------------

    async def _board(self, session: AsyncSession, project: Project) -> Board:
        groups = list(
            await session.scalars(
                select(TaskGroup)
                .where(
                    TaskGroup.project_id == project.id,
                    TaskGroup.user_id == project.user_id,
                )
                .order_by(TaskGroup.position, TaskGroup.created_at)
            )
        )
        tasks = list(
            await session.scalars(
                select(Task)
                .where(
                    Task.project_id == project.id,
                    Task.user_id == project.user_id,
                    Task.deleted_at.is_(None),
                )
                .order_by(Task.position, Task.created_at)
            )
        )
        task_ids = [task.id for task in tasks]
        label_map = await self._labels_for_tasks(session, project.user_id, task_ids)
        counts = await self._comment_counts(session, task_ids)
        by_group: dict[uuid.UUID, list[TaskView]] = defaultdict(list)
        backlog: list[TaskView] = []
        for task in tasks:
            view = _task_view(
                task,
                project=project,
                labels=label_map.get(task.id, []),
                comment_count=counts.get(task.id, 0),
            )
            if task.group_id is None:
                backlog.append(view)
            else:
                by_group[task.group_id].append(view)
        trash_count = await session.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.project_id == project.id,
                Task.user_id == project.user_id,
                Task.deleted_at.is_not(None),
            )
        )
        memo_rows = list(
            await session.scalars(
                select(ProjectMemo)
                .where(
                    ProjectMemo.project_id == project.id,
                    ProjectMemo.user_id == project.user_id,
                )
                .order_by(
                    ProjectMemo.updated_at.desc(), ProjectMemo.created_at.desc()
                )
            )
        )
        lesson_rows = list(
            await session.scalars(
                select(ProjectLesson)
                .where(
                    ProjectLesson.project_id == project.id,
                    ProjectLesson.user_id == project.user_id,
                )
                .order_by(ProjectLesson.slug.desc())
            )
        )
        return Board(
            project=_project_view(project),
            documents=_documents_view(project),
            lessons=[_lesson_summary(row) for row in lesson_rows],
            memos=[_memo_summary(row) for row in memo_rows],
            groups=[_group_view(group, by_group.get(group.id, [])) for group in groups],
            backlog=backlog,
            trash_count=int(trash_count or 0),
        )

    async def _project(
        self, session: AsyncSession, user_id: str, project_id: uuid.UUID
    ) -> Project:
        row = await session.scalar(
            select(Project).where(Project.id == project_id, Project.user_id == user_id)
        )
        if row is None:
            raise ProjectNotFound("project not found")
        return row

    async def _group(
        self,
        session: AsyncSession,
        user_id: str,
        project_id: uuid.UUID,
        group_id: uuid.UUID,
    ) -> TaskGroup:
        row = await session.scalar(
            select(TaskGroup).where(
                TaskGroup.id == group_id,
                TaskGroup.project_id == project_id,
                TaskGroup.user_id == user_id,
            )
        )
        if row is None:
            raise ProjectNotFound("group not found")
        return row

    async def _memo(
        self,
        session: AsyncSession,
        user_id: str,
        project_id: uuid.UUID,
        memo_id: uuid.UUID,
    ) -> ProjectMemo:
        row = await session.scalar(
            select(ProjectMemo).where(
                ProjectMemo.id == memo_id,
                ProjectMemo.project_id == project_id,
                ProjectMemo.user_id == user_id,
            )
        )
        if row is None:
            raise ProjectNotFound("memo not found")
        return row

    async def _lesson(
        self,
        session: AsyncSession,
        user_id: str,
        project_id: uuid.UUID,
        lesson_id: uuid.UUID,
    ) -> ProjectLesson:
        row = await session.scalar(
            select(ProjectLesson).where(
                ProjectLesson.id == lesson_id,
                ProjectLesson.project_id == project_id,
                ProjectLesson.user_id == user_id,
            )
        )
        if row is None:
            raise ProjectNotFound("lesson not found")
        return row

    async def _task(
        self,
        session: AsyncSession,
        user_id: str,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
        *,
        include_deleted: bool = False,
    ) -> Task:
        stmt = select(Task).where(
            Task.id == task_id,
            Task.project_id == project_id,
            Task.user_id == user_id,
        )
        if not include_deleted:
            stmt = stmt.where(Task.deleted_at.is_(None))
        row = await session.scalar(stmt)
        if row is None:
            raise ProjectNotFound("task not found")
        return row

    async def _claim_identifier(
        self,
        session: AsyncSession,
        user_id: str,
        identifier: str | None,
        project_id: uuid.UUID | None,
    ) -> None:
        if identifier is None:
            return
        stmt = select(Project).where(
            Project.user_id == user_id,
            func.upper(Project.identifier) == identifier.upper(),
        )
        if project_id is not None:
            stmt = stmt.where(Project.id != project_id)
        if await session.scalar(stmt) is not None:
            raise ProjectInvalid(f"identifier {identifier} is already in use")

    async def _next_group_position(
        self, session: AsyncSession, project_id: uuid.UUID
    ) -> int:
        current = await session.scalar(
            select(func.max(TaskGroup.position)).where(
                TaskGroup.project_id == project_id
            )
        )
        return 0 if current is None else int(current) + 1

    async def _next_task_number(
        self, session: AsyncSession, project_id: uuid.UUID
    ) -> int:
        """The next key number. Never reused, so a quoted key stays unique."""
        current = await session.scalar(
            select(func.max(Task.number)).where(Task.project_id == project_id)
        )
        return 1 if current is None else int(current) + 1

    async def _next_task_position(
        self,
        session: AsyncSession,
        project_id: uuid.UUID,
        group_id: uuid.UUID | None,
    ) -> int:
        stmt = select(func.max(Task.position)).where(
            Task.project_id == project_id, Task.deleted_at.is_(None)
        )
        if group_id is None:
            stmt = stmt.where(Task.group_id.is_(None))
        else:
            stmt = stmt.where(Task.group_id == group_id)
        current = await session.scalar(stmt)
        return 0 if current is None else int(current) + 1

    @staticmethod
    def _naive_utc(value: datetime | None) -> datetime | None:
        """Stored timestamps are naive UTC, as everywhere else in this store."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value
        from datetime import timezone

        return value.astimezone(timezone.utc).replace(tzinfo=None)

    async def add_alias(
        self,
        user_id: str,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
        alias: str,
    ) -> str:
        """Make an older id resolve to this task. Adding one twice is a no-op."""
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            task = await self._task(
                session, user_id, project.id, task_id, include_deleted=True
            )
            existing = await session.scalar(
                select(TaskAlias).where(
                    TaskAlias.project_id == project.id,
                    func.lower(TaskAlias.alias) == alias.lower(),
                )
            )
            if existing is not None:
                if existing.task_id != task.id:
                    raise ProjectInvalid("that alias already names another task")
                return existing.alias
            row = TaskAlias(project_id=project.id, alias=alias, task_id=task.id)
            session.add(row)
            await session.commit()
            return alias

    @staticmethod
    def _require_restorable(deleted_at: datetime) -> None:
        moment = deleted_at
        if moment.tzinfo is not None:
            moment = moment.astimezone(tz=None).replace(tzinfo=None)
        if utcnow() - moment > timedelta(days=TRASH_RETENTION_DAYS):
            raise ProjectInvalid(
                f"the {TRASH_RETENTION_DAYS}-day restore window has closed"
            )

    @staticmethod
    def _apply_group_status(row: TaskGroup, status: str) -> None:
        if status == row.status:
            return
        row.status = status
        if status == "shipped":
            row.shipped_at = row.shipped_at or utcnow()
        else:
            # Leaving "shipped" forgets the release instant. A later ship is a
            # new one, not a continuation of the timestamp that was cleared.
            row.shipped_at = None

    @staticmethod
    def _apply_task_status(row: Task, status: str) -> bool:
        """Apply a status change and say whether it was one."""
        if status == row.status:
            return False
        row.status = status
        if status == "done":
            row.completed_at = row.completed_at or utcnow()
        else:
            row.completed_at = None
        return True

    @staticmethod
    def _record_event(
        session: AsyncSession,
        user_id: str,
        task: Task,
        kind: str,
        from_value: str = "",
        to_value: str = "",
    ) -> None:
        """Stage one history row. The caller commits; nothing here talks to IO."""
        session.add(
            TaskEvent(
                task_id=task.id,
                user_id=user_id,
                kind=kind,
                from_value=from_value or "",
                to_value=to_value or "",
                # A fresh instant per row keeps a multi-field edit ordered the
                # way it happened; one shared ``now`` would tie every row.
                created_at=utcnow(),
            )
        )

    async def _group_names(
        self,
        session: AsyncSession,
        user_id: str,
        project_id: uuid.UUID,
        group_ids: list[uuid.UUID | None],
    ) -> dict[uuid.UUID, str]:
        """Names for the groups a task is leaving or entering, for the history."""
        wanted = [group_id for group_id in dict.fromkeys(group_ids) if group_id]
        if not wanted:
            return {}
        rows = await session.execute(
            select(TaskGroup.id, TaskGroup.name).where(
                TaskGroup.id.in_(wanted),
                TaskGroup.project_id == project_id,
                TaskGroup.user_id == user_id,
            )
        )
        return {group_id: name for group_id, name in rows}

    @staticmethod
    def _require_exact(
        current: list[uuid.UUID], ids: list[uuid.UUID], noun: str
    ) -> None:
        if len(ids) != len(set(ids)) or set(ids) != set(current):
            raise ProjectInvalid(
                f"reorder must list every {noun} in this bucket once"
            )
