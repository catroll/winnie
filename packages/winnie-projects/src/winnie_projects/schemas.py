"""Request and response shapes for projects.

Dates travel as ``YYYY-MM-DD`` or an empty string. A missing field on an update
means "leave it"; an explicit null clears a date or moves a task to the backlog.
"""

from __future__ import annotations

import uuid
from datetime import date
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
Priority = Literal["low", "normal", "high"]


def _required_text(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise ValueError(f"{field} is required")
    return text


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    summary: str = Field(default="", max_length=2000)
    kind: Kind = "general"

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        return _required_text(value, "name")

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        return value.strip()


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    summary: str | None = Field(default=None, max_length=2000)
    kind: Kind | None = None
    status: ProjectStatus | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _required_text(value, "name")

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str | None) -> str | None:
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
    priority: Priority = "normal"
    due_on: date | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return _required_text(value, "title")

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str) -> str:
        return value.strip()


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=8000)
    status: TaskStatus | None = None
    priority: Priority | None = None
    due_on: date | None = None
    group_id: uuid.UUID | None = None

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


class Reorder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[uuid.UUID]


class TaskReorder(BaseModel):
    """``group_id`` null reorders the backlog. The list must be that bucket."""

    model_config = ConfigDict(extra="forbid")

    group_id: uuid.UUID | None
    ids: list[uuid.UUID]


class TaskView(BaseModel):
    id: str
    project_id: str
    group_id: str | None
    title: str
    notes: str
    status: str
    priority: str
    due_on: str
    position: int
    created_at: str
    updated_at: str
    completed_at: str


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
    summary: str
    kind: str
    status: str
    created_at: str
    updated_at: str


class ProjectListItem(ProjectView):
    open_tasks: int
    doing_tasks: int
    done_tasks: int
    open_groups: int


class ProjectList(BaseModel):
    projects: list[ProjectListItem]


class Board(BaseModel):
    project: ProjectView
    groups: list[GroupView]
    backlog: list[TaskView]


# Re-exported so a caller can check a value without importing the model module.
assert set(PROJECT_KINDS) == {"general", "software"}
assert set(PROJECT_STATUSES) == {"active", "paused", "done", "archived"}
assert set(GROUP_STATUSES) == {"open", "shipped", "dropped"}
assert set(TASK_STATUSES) == {"todo", "doing", "done", "dropped"}
assert set(TASK_PRIORITIES) == {"low", "normal", "high"}
