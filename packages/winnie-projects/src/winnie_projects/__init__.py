"""Personal projects: several efforts, each with tasks and groups.

A group is an ordered bucket. A software project uses that bucket as a version;
a general project uses it as a phase or a theme. The data is the same either
way, so a project can change kind without a migration.

The package does not know FastAPI's process lifecycle. The host mounts
:func:`capability` and constructs :class:`ProjectService` with the application
session factory.
"""

from __future__ import annotations

from winnie_projects.capability import capability
from winnie_projects.config import ProjectsConfig
from winnie_projects.service import ProjectInvalid, ProjectNotFound, ProjectService

__all__ = [
    "ProjectInvalid",
    "ProjectNotFound",
    "ProjectService",
    "ProjectsConfig",
    "capability",
]
