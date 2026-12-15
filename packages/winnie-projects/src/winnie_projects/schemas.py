"""Request and response shapes for projects.

Dates travel as ``YYYY-MM-DD`` or an empty string. A missing field on an update
means "leave it"; an explicit null clears a date, moves a task to the backlog or
removes a project's key prefix.

A task carries two identifiers on purpose: ``id`` is the UUID a client stores,
and ``key`` is the human handle (``H-27``) that a person types and a comment
quotes. ``number`` is the half of the key that grows per project.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from winnie_projects.models import (
    GROUP_STATUSES,
    PROJECT_KINDS,
    PROJECT_STATUSES,
    TASK_PRIORITIES,
    TASK_STATUSES,
)

Kind = Literal["general", "software"]
ProjectStatus = Literal["active", "paused", "done", "archived"]
GroupStatus = Literal["open", "shipped", "dropped"]
TaskStatus = Literal["todo", "doing", "done", "dropped"]
Priority = Literal["P0", "P1", "P2", "P3", "none"]

# A key prefix is what a person types; keep it to letters and digits so it can
# never be confused with the separator, and short enough to stay scannable.
IDENTIFIER_PATTERN = re.compile(r"^[A-Z0-9]{1,8}$")
# The stem of a lesson file. The console shows ``<slug>.md``; the files in
# ~/.agents/lessons follow the same ASCII shape.
LESSON_SLUG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")


def _required_text(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise ValueError(f"{field} is required")
    return text


def _identifier(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().upper()
    if not text:
        return None
    if IDENTIFIER_PATTERN.fullmatch(text) is None:
        raise ValueError("identifier must be 1-8 letters or digits")
    return text


def _lesson_slug(value: str) -> str:
    text = value.strip()
    if text.lower().endswith(".md"):
        text = text[:-3]
    if LESSON_SLUG_PATTERN.fullmatch(text) is None:
        raise ValueError(
            "slug must be a file stem of letters, digits, dot, dash or "
            "underscore (at most 120)"
        )
    return text


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=20000)
    kind: Kind = "general"
    identifier: str | None = Field(default=None, max_length=8)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        return _required_text(value, "name")

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str) -> str:
        return value.strip()

    @field_validator("identifier")
    @classmethod
    def normalize_identifier(cls, value: str | None) -> str | None:
        return _identifier(value)


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=20000)
    kind: Kind | None = None
    status: ProjectStatus | None = None
    identifier: str | None = Field(default=None, max_length=8)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "name")

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()

    @field_validator("identifier")
    @classmethod
    def normalize_identifier(cls, value: str | None) -> str | None:
        return _identifier(value)


class DocumentUpdate(BaseModel):
    """A partial edit of the project's living documents.

    A missing field means "leave it"; an empty string clears it. The service
    refuses a body that names no document, so an accidental empty call is a 400
    rather than a silent success.
    """

    model_config = ConfigDict(extra="forbid")

    requirements: str | None = Field(default=None, max_length=50000)
    roadmap: str | None = Field(default=None, max_length=50000)

    @field_validator("requirements", "roadmap")
    @classmethod
    def strip_body(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class GroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    goal: str = Field(default="", max_length=500)
    target_on: date | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        return _required_text(value, "name")

    @field_validator("goal")
    @classmethod
    def strip_goal(cls, value: str) -> str:
        return value.strip()


class GroupUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    goal: str | None = Field(default=None, max_length=500)
    status: GroupStatus | None = None
    target_on: date | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "name")

    @field_validator("goal")
    @classmethod
    def strip_goal(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=8000)
    group_id: uuid.UUID | None = None
    priority: Priority = "none"
    due_on: date | None = None
    labels: list[str] = Field(default_factory=list, max_length=32)
    # Import path only: a task that was already finished elsewhere must keep
    # its real completion time instead of being stamped with the import time.
    status: Literal["todo", "done"] = "todo"
    completed_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return _required_text(value, "title")

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str) -> str:
        return value.strip()

    @field_validator("labels")
    @classmethod
    def strip_labels(cls, value: list[str]) -> list[str]:
        return _dedupe_labels(value)


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=8000)
    status: TaskStatus | None = None
    priority: Priority | None = None
    due_on: date | None = None
    group_id: uuid.UUID | None = None
    # Present means "make the task's labels exactly this list".
    labels: list[str] | None = Field(default=None, max_length=32)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "title")

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()

    @field_validator("labels")
    @classmethod
    def strip_labels(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _dedupe_labels(value)


def _dedupe_labels(names: list[str]) -> list[str]:
    """Trim, drop empties and fold case so one label is not added twice."""
    seen: dict[str, str] = {}
    for raw in names:
        text = raw.strip()
        if not text:
            continue
        seen.setdefault(text.casefold(), text)
    return list(seen.values())


class AliasCreate(BaseModel):
    """Record an id the task was known by before numbers were allocated."""

    model_config = ConfigDict(extra="forbid")

    alias: str = Field(min_length=1, max_length=24)

    @field_validator("alias")
    @classmethod
    def strip_alias(cls, value: str) -> str:
        return _required_text(value, "alias")


class LabelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=40)
    color: str = Field(default="", max_length=7)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        return _required_text(value, "name")

    @field_validator("color")
    @classmethod
    def strip_color(cls, value: str) -> str:
        return value.strip().lstrip("#").lower()


class LabelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=40)
    color: str | None = Field(default=None, max_length=7)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "name")

    @field_validator("color")
    @classmethod
    def strip_color(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip().lstrip("#").lower()


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=8000)

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        return _required_text(value, "body")


class Reorder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[uuid.UUID]


class TaskReorder(BaseModel):
    """``group_id`` null reorders the backlog. The list must be that bucket."""

    model_config = ConfigDict(extra="forbid")

    group_id: uuid.UUID | None
    ids: list[uuid.UUID]


class LabelView(BaseModel):
    id: str
    name: str
    color: str


class CommentView(BaseModel):
    id: str
    task_id: str
    body: str
    created_at: str


class EventView(BaseModel):
    """One recorded change. The field is ``kind``; the values are as displayed."""

    id: str
    task_id: str
    kind: str
    from_value: str
    to_value: str
    created_at: str


class ActivityEntry(BaseModel):
    """One line of the history beside a task: a change or a comment.

    Both are returned as one list, already in time order, because that is how
    the reader needs them (Tapd shows one stream, not two). A comment carries
    ``body``; a change carries ``from_value``/``to_value`` and is worded by the
    client in the reader's language.
    """

    id: str
    kind: str
    body: str = ""
    from_value: str = ""
    to_value: str = ""
    created_at: str


class TaskView(BaseModel):
    id: str
    project_id: str
    # Copied in so an aggregate list is readable on its own: a key (``H-27``)
    # is meaningless without knowing the project it belongs to.
    project_name: str = ""
    project_identifier: str = ""
    group_id: str | None
    number: int
    key: str
    title: str
    notes: str
    status: str
    priority: str
    due_on: str
    position: int
    labels: list[LabelView] = Field(default_factory=list)
    comment_count: int = 0
    created_at: str
    updated_at: str
    completed_at: str


class TaskDetail(TaskView):
    """One task with its evidence trail, for ``eqr-task show``."""

    comments: list[CommentView] = Field(default_factory=list)
    events: list[EventView] = Field(default_factory=list)
    # Comments and events merged and ordered by time; the console renders this
    # and the other two lists stay for callers that want one kind only.
    activity: list[ActivityEntry] = Field(default_factory=list)


class GroupView(BaseModel):
    id: str
    project_id: str
    name: str
    goal: str
    status: str
    target_on: str
    shipped_at: str
    position: int
    created_at: str
    updated_at: str
    tasks: list[TaskView] = Field(default_factory=list)


class ProjectView(BaseModel):
    id: str
    name: str
    description: str
    kind: str
    status: str
    identifier: str
    created_at: str
    updated_at: str
    content_updated_at: str


class ProjectListItem(ProjectView):
    open_tasks: int
    doing_tasks: int
    done_tasks: int
    open_groups: int


class ProjectList(BaseModel):
    projects: list[ProjectListItem]


class ProjectDocuments(BaseModel):
    """The two Markdown bodies beside the description.

    Requirements is the checklist (``- [ ]`` items), roadmap is the plan and
    the narrative of what has shipped. Lessons and memos travel separately as
    lists of their own documents.
    """

    requirements: str = ""
    roadmap: str = ""


class LessonCreate(BaseModel):
    """A new lesson file: a file stem, a title and the Markdown body."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=50000)

    @field_validator("slug")
    @classmethod
    def normalize_slug(cls, value: str) -> str:
        return _lesson_slug(value)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return _required_text(value, "title")

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        return value.strip()


class LessonUpdate(BaseModel):
    """Change a lesson's title or body. The slug (file name) is immutable."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=50000)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "title")

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class LessonSummary(BaseModel):
    """One row of a project's lesson list. The body is read on its own."""

    id: str
    project_id: str
    slug: str
    title: str
    created_at: str
    updated_at: str


class LessonView(LessonSummary):
    body: str


class MemoCreate(BaseModel):
    """A new memo document: a title plus its Markdown body."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=50000)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return _required_text(value, "title")

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        return value.strip()


class MemoUpdate(BaseModel):
    """Change a memo's title or body. A missing field is left alone."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=50000)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "title")

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class MemoSummary(BaseModel):
    """One row of a project's memo list. The body is read on its own."""

    id: str
    project_id: str
    title: str
    created_at: str
    updated_at: str


class MemoView(MemoSummary):
    body: str


class Board(BaseModel):
    project: ProjectView
    documents: ProjectDocuments
    lessons: list[LessonSummary] = Field(default_factory=list)
    memos: list[MemoSummary] = Field(default_factory=list)
    groups: list[GroupView]
    backlog: list[TaskView]
    trash_count: int = 0


class TaskPage(BaseModel):
    """A filtered slice across projects, sorted the way the caller asked."""

    tasks: list[TaskView]
    total: int


class LabelList(BaseModel):
    labels: list[LabelView]


class TrashPage(BaseModel):
    tasks: list[TaskView]
    retention_days: int


# Re-exported so a caller can check a value without importing the model module.
assert set(PROJECT_KINDS) == {"general", "software"}
assert set(PROJECT_STATUSES) == {"active", "paused", "done", "archived"}
assert set(GROUP_STATUSES) == {"open", "shipped", "dropped"}
assert set(TASK_STATUSES) == {"todo", "doing", "done", "dropped"}
assert set(TASK_PRIORITIES) == {"P0", "P1", "P2", "P3", "none"}
