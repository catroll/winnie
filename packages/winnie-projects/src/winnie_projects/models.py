"""Projects, the groups inside them, and the tasks in those groups.

A task always belongs to one project. ``group_id`` is null when it is still in
the backlog: deleting a group puts its tasks back there, because the plan is
not the work. Timestamps are naive UTC, as elsewhere, so SQLite and PostgreSQL
agree. ``user_id`` is copied onto every row so a query can enforce ownership
without a join.

A project also carries its own Markdown: a description, the requirements
checklist and the roadmap. They are columns rather than a document table because
the set is fixed; ``content_updated_at`` is separate from ``updated_at`` so a
task edit does not make a stale plan look current. Lessons and memos are
different: there can be many, each an independent document, so they live in
``project_lessons`` and ``project_memos`` and the console shows them as lists.

Three shapes exist so the board can replace a separate task server:

* ``identifier`` and ``number`` give a task a stable human key (``H-27``), and
  ``project_task_aliases`` keeps the older ids a title still carries (``H-038``)
  resolvable.
* ``project_labels``/``project_task_labels`` and ``project_task_comments`` hold
  the tag and evidence trail the workflow depends on.
* ``project_task_events`` records what changed on a task (status, priority,
  due date, group, labels, title, description) so the history a reader needs
  sits next to the comments instead of being overwritten by the next edit.
* ``deleted_at`` makes a delete recoverable for a while instead of immediate.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from winnie_core.db import Base

PROJECT_STATUSES = ("active", "paused", "done", "archived")
PROJECT_KINDS = ("general", "software")
GROUP_STATUSES = ("open", "shipped", "dropped")
TASK_STATUSES = ("todo", "doing", "done", "dropped")
# P0 is the most urgent. "none" is a task nobody ranked, which is different
# from "P3": the board's own convention is P0..P3, and a task with no priority
# must not silently become the least urgent one.
TASK_PRIORITIES = ("P0", "P1", "P2", "P3", "none")
# What the history beside a task's comments can record. ``comment`` is not
# here: comments keep their own table, and the service merges both into the
# timeline a reader sees.
TASK_EVENT_KINDS = (
    "created",
    "status",
    "priority",
    "due",
    "group",
    "title",
    "notes",
    "labels",
    "deleted",
    "restored",
)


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
        # Not every project needs a key prefix, but two may not share one: the
        # prefix is what makes H-27 unambiguous.
        Index("uq_projects_user_identifier", "user_id", "identifier", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(120))
    # The project's own Markdown. Rendered on the project page, never inserted
    # as HTML, so a tag in an imported description stays visible text.
    description: Mapped[str] = mapped_column(Text, default="")
    # The two living documents beside the description. Requirements holds the
    # checklist, roadmap the plan and progress narrative. Project-specific
    # lessons are separate files, like ~/.agents/lessons.
    requirements: Mapped[str] = mapped_column(Text, default="")
    roadmap: Mapped[str] = mapped_column(Text, default="")
    # general | software. Software is a label: groups are shown as versions.
    kind: Mapped[str] = mapped_column(String(16), default="general")
    # active | paused | done | archived
    status: Mapped[str] = mapped_column(String(16), default="active")
    # Uppercase short prefix used in task keys (H, WN, STD). Null when the
    # project does not want keys; NULL never collides with another NULL.
    identifier: Mapped[str | None] = mapped_column(String(8), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # When the description or one of the documents last changed. ``updated_at``
    # also moves on task edits, so it cannot answer "is the plan current?".
    content_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ProjectMemo(Base):
    """One memo document in a project. A project has a list of these.

    A memo is working memory an agent may write on its own: context that does
    not belong in the project repository, such as host-local paths, external
    links, open questions or what was tried. It is deliberately not a column on
    ``Project``: the list is open-ended, each memo is read and edited on its own,
    and one long memo must not bloat the board response.
    """

    __tablename__ = "project_memos"
    __table_args__ = (
        Index("ix_project_memos_project_updated", "project_id", "updated_at"),
        Index("ix_project_memos_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE")
    )
    user_id: Mapped[str] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProjectLesson(Base):
    """One project lesson file.

    The shape mirrors ``~/.agents/lessons``: one lesson per file, a filename
    (``YYYYMMDD-<slug>.md`` shown as ``slug`` + ``.md``) that does not change,
    a title, and the full Markdown body. Global lessons stay in
    ``~/.agents/lessons``; these are the ones that belong to one project.
    """

    __tablename__ = "project_lessons"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "slug", name="uq_project_lessons_project_slug"
        ),
        Index("ix_project_lessons_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE")
    )
    user_id: Mapped[str] = mapped_column(String(128))
    # The file stem; the displayed file name is ``<slug>.md``. Never reused
    # inside a project, because a lesson may be quoted by its file name.
    slug: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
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
        # The per-project counter that forms the human key. It is never reused,
        # so a key that has been quoted somewhere still names one task.
        Index("uq_project_tasks_number", "project_id", "number", unique=True),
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
    # P0 | P1 | P2 | P3 | none
    priority: Mapped[str] = mapped_column(String(16), default="none")
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    # Monotonic within the project; part of the human key.
    number: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Non-null means the task is in the trash: hidden from every board and
    # list, restorable for the retention window, purged afterwards.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Label(Base):
    """A tag the owner can put on tasks. Names are unique per owner, ignoring case."""

    __tablename__ = "project_labels"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_project_labels_user_name"),
        Index("ix_project_labels_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(40))
    # Six hex digits without '#', matching the console's swatch vocabulary.
    color: Mapped[str] = mapped_column(String(7), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskLabel(Base):
    """The link between a task and a label. Both sides are owned via the task."""

    __tablename__ = "project_task_labels"

    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("project_tasks.id", ondelete="CASCADE"), primary_key=True
    )
    label_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("project_labels.id", ondelete="CASCADE"), primary_key=True
    )


class TaskComment(Base):
    """Append-only evidence: what was done, when, and by whom."""

    __tablename__ = "project_task_comments"
    __table_args__ = (
        Index("ix_project_task_comments_task", "task_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("project_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[str] = mapped_column(String(128))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskEvent(Base):
    """One recorded change to a task, for the history beside its comments.

    The row stores the field and the two values, never a rendered sentence:
    the console is bilingual, so the wording belongs to the reader's language
    (``tr()`` in the console, plain English in ``eqr-task``). Values are the
    names the field had at the time — a group's name stays readable after the
    group is gone, which is the point of keeping history.
    """

    __tablename__ = "project_task_events"
    __table_args__ = (
        Index("ix_project_task_events_task", "task_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("project_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[str] = mapped_column(String(128))
    # One of TASK_EVENT_KINDS. The field is the kind, not a second column: a
    # status change and a title change have nothing in common but the wording.
    kind: Mapped[str] = mapped_column(String(16))
    # The value before and after, as displayed. Both are "" where the field
    # had no value; an empty to_value with a non-empty from_value is a clear.
    from_value: Mapped[str] = mapped_column(Text, default="")
    to_value: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskAlias(Base):
    """An older id a title still carries, resolvable to the task inside a project.

    Two projects may legitimately hold the same old id (the board has ST-005 in
    two of them), so uniqueness is per project and the caller's prefix picks the
    project.
    """

    __tablename__ = "project_task_aliases"
    __table_args__ = (
        UniqueConstraint("project_id", "alias", name="uq_project_task_aliases"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("projects.id", ondelete="CASCADE")
    )
    alias: Mapped[str] = mapped_column(String(24))
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("project_tasks.id", ondelete="CASCADE")
    )
