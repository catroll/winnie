"""The project store.

Ownership is the user id on every row. A missing row and a row that belongs to
someone else are the same 404, so one account cannot probe another's ids.

Two rules are deliberate and easy to "simplify" wrongly:

* Deleting a group returns its tasks to the backlog, in their previous order.
  The group was a plan; the tasks are the work.
* Marking a group shipped records ``shipped_at`` and leaves every task as it
  was. Leftover tasks are what missed the version, and completing them would
  hide that.
"""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from winnie_projects.models import (
    Project,
    Task,
    TaskGroup,
    iso_date,
    iso_utc,
    utcnow,
)
from winnie_projects.schemas import (
    Board,
    GroupCreate,
    GroupUpdate,
    GroupView,
    ProjectCreate,
    ProjectList,
    ProjectListItem,
    ProjectUpdate,
    ProjectView,
    TaskCreate,
    TaskUpdate,
    TaskView,
)


class ProjectError(Exception):
    """An operation the caller can correct, or a row they cannot see."""


class ProjectNotFound(ProjectError):
    pass


class ProjectInvalid(ProjectError):
    pass


def _project_view(row: Project) -> ProjectView:
    return ProjectView(
        id=str(row.id),
        name=row.name,
        summary=row.summary,
        kind=row.kind,
        status=row.status,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
    )


def _task_view(row: Task) -> TaskView:
    return TaskView(
        id=str(row.id),
        project_id=str(row.project_id),
        group_id=None if row.group_id is None else str(row.group_id),
        title=row.title,
        notes=row.notes,
        status=row.status,
        priority=row.priority,
        due_on=iso_date(row.due_on),
        position=row.position,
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

    async def list_projects(
        self,
        user_id: str,
        *,
        status: str | None = None,
        include_archived: bool = False,
    ) -> ProjectList:
        async with self.session_factory() as session:
            stmt = select(Project).where(Project.user_id == user_id)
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
                    .where(Task.user_id == user_id, Task.project_id.in_(ids))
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
                items.append(
                    ProjectListItem(
                        **view.model_dump(),
                        open_tasks=counts.get("todo", 0) + counts.get("doing", 0),
                        doing_tasks=counts.get("doing", 0),
                        done_tasks=counts.get("done", 0),
                        open_groups=open_groups.get(row.id, 0),
                    )
                )
            return ProjectList(projects=items)

    async def create_project(self, user_id: str, payload: ProjectCreate) -> ProjectView:
        async with self.session_factory() as session:
            now = utcnow()
            row = Project(
                user_id=user_id,
                name=payload.name,
                summary=payload.summary,
                kind=payload.kind,
                status="active",
                created_at=now,
                updated_at=now,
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
            for field in ("name", "summary", "kind", "status"):
                if field in data:
                    setattr(row, field, data[field])
            row.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            return _project_view(row)

    async def delete_project(self, user_id: str, project_id: uuid.UUID) -> None:
        async with self.session_factory() as session:
            row = await self._project(session, user_id, project_id)
            # Children first: SQLite does not enforce the foreign keys unless
            # the connection pragma is on, and a project delete must not leave
            # tasks behind either way.
            await session.execute(delete(Task).where(Task.project_id == row.id))
            await session.execute(
                delete(TaskGroup).where(TaskGroup.project_id == row.id)
            )
            await session.delete(row)
            await session.commit()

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
            self._require_exact(
                [row.id for row in groups], ids, "group"
            )
            order = {group_id: index for index, group_id in enumerate(ids)}
            now = utcnow()
            for row in groups:
                row.position = order[row.id]
                row.updated_at = now
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def create_task(
        self, user_id: str, project_id: uuid.UUID, payload: TaskCreate
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            if payload.group_id is not None:
                await self._group(session, user_id, project.id, payload.group_id)
            now = utcnow()
            row = Task(
                project_id=project.id,
                group_id=payload.group_id,
                user_id=user_id,
                title=payload.title,
                notes=payload.notes,
                priority=payload.priority,
                due_on=payload.due_on,
                position=await self._next_task_position(
                    session, project.id, payload.group_id
                ),
                created_at=now,
                updated_at=now,
            )
            session.add(row)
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
            for field in ("title", "notes", "priority", "due_on"):
                if field in data:
                    setattr(row, field, data[field])
            if "status" in data:
                self._apply_task_status(row, data["status"])
            if "group_id" in data and data["group_id"] != row.group_id:
                new_group = data["group_id"]
                if new_group is not None:
                    await self._group(session, user_id, project.id, new_group)
                # Position is computed before the row changes bucket, so the
                # max query cannot count this task as already there.
                row.position = await self._next_task_position(
                    session, project.id, new_group
                )
                row.group_id = new_group
            now = utcnow()
            row.updated_at = now
            project.updated_at = now
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

    async def delete_task(
        self, user_id: str, project_id: uuid.UUID, task_id: uuid.UUID
    ) -> Board:
        async with self.session_factory() as session:
            project = await self._project(session, user_id, project_id)
            row = await self._task(session, user_id, project.id, task_id)
            await session.delete(row)
            project.updated_at = utcnow()
            await session.commit()
            await session.refresh(project)
            return await self._board(session, project)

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
                Task.project_id == project.id, Task.user_id == user_id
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
                .where(Task.project_id == project.id, Task.user_id == project.user_id)
                .order_by(Task.position, Task.created_at)
            )
        )
        by_group: dict[uuid.UUID, list[TaskView]] = defaultdict(list)
        backlog: list[TaskView] = []
        for task in tasks:
            view = _task_view(task)
            if task.group_id is None:
                backlog.append(view)
            else:
                by_group[task.group_id].append(view)
        return Board(
            project=_project_view(project),
            groups=[_group_view(group, by_group.get(group.id, [])) for group in groups],
            backlog=backlog,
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

    async def _task(
        self,
        session: AsyncSession,
        user_id: str,
        project_id: uuid.UUID,
        task_id: uuid.UUID,
    ) -> Task:
        row = await session.scalar(
            select(Task).where(
                Task.id == task_id,
                Task.project_id == project_id,
                Task.user_id == user_id,
            )
        )
        if row is None:
            raise ProjectNotFound("task not found")
        return row

    async def _next_group_position(
        self, session: AsyncSession, project_id: uuid.UUID
    ) -> int:
        current = await session.scalar(
            select(func.max(TaskGroup.position)).where(
                TaskGroup.project_id == project_id
            )
        )
        return 0 if current is None else int(current) + 1

    async def _next_task_position(
        self,
        session: AsyncSession,
        project_id: uuid.UUID,
        group_id: uuid.UUID | None,
    ) -> int:
        stmt = select(func.max(Task.position)).where(Task.project_id == project_id)
        if group_id is None:
            stmt = stmt.where(Task.group_id.is_(None))
        else:
            stmt = stmt.where(Task.group_id == group_id)
        current = await session.scalar(stmt)
        return 0 if current is None else int(current) + 1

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
    def _apply_task_status(row: Task, status: str) -> None:
        if status == row.status:
            return
        row.status = status
        if status == "done":
            row.completed_at = row.completed_at or utcnow()
        else:
            row.completed_at = None

    @staticmethod
    def _require_exact(
        current: list[uuid.UUID], ids: list[uuid.UUID], noun: str
    ) -> None:
        if len(ids) != len(set(ids)) or set(ids) != set(current):
            raise ProjectInvalid(
                f"reorder must list every {noun} in this bucket once"
            )
