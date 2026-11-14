"""The projects capability, mounted by the host."""

from __future__ import annotations

from winnie_core.capability import Capability
from winnie_projects.router import router


def capability() -> Capability:
    return Capability(name="projects", router=router, prefix="/api/v1")
