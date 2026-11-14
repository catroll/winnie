"""Projects, the groups inside them, and the tasks in those groups.

A task always belongs to one project. ``group_id`` is null when it is still in
the backlog: deleting a group puts its tasks back there, because the plan is
not the work. Timestamps are naive UTC, as elsewhere, so SQLite and PostgreSQL
agree. ``user_id`` is copied onto every row so a query can enforce ownership
without a join.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from winnie_core.db import Base

PROJECT_STATUSES = ("active", "paused", "done", "archived")
PROJECT_KINDS = ("general", "software")
GROUP_STATUSES = ("open", "shipped", "dropped")
TASK_STATUSES = ("todo", "doing", "done", "dropped")
TASK_PRIORITIES = ("low", "normal", "high")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(value: datetime | None) -> str:
    """Serialise a stored naive-UTC datetime with an explicit zone."""
    if value is None:
        return ""
    return value.isoformat(timespec="seconds") + "Z"


def iso_date(value: date | None) -> str:
    if value is None:
        return ""
    return value.isoformat()


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        Index("ix_projects_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(120))
    summary: Mapped[str] = mapped_column(Text, default="")
    # general | software. Software is a label: groups are shown as versions.
    kind: Mapped[str] = mapped_column(String(16), default="general")
    # active | paused | done | archived
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskGroup(Base):
    """An ordered bucket of tasks. A software project treats one as a version."""

    __tablename__ = "project_groups"
    __table_args__ = (
        Index("ix_project_groups_project_position", "project_id", "position"),
        Index("ix_project_groups_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE")
    )
    user_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(80))
    goal: Mapped[str] = mapped_column(Text, default="")
    # open | shipped | dropped
    status: Mapped[str] = mapped_column(String(16), default="open")
    target_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    shipped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Task(Base):
    __tablename__ = "project_tasks"
    __table_args__ = (
        Index("ix_project_tasks_bucket", "project_id", "group_id", "position"),
        Index("ix_project_tasks_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE")
    )
    # Null is the backlog. SET NULL is the safety net if a group row disappears
    # without the service moving the tasks first.
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("project_groups.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[str] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str] = mapped_column(Text, default="")
    # todo | doing | done | dropped
    status: Mapped[str] = mapped_column(String(16), default="todo")
    # low | normal | high
    priority: Mapped[str] = mapped_column(String(16), default="normal")
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
