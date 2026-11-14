"""Whether the projects capability is mounted.

There is nothing else to configure: the rows live in the application database,
and the limits on names and notes are part of the contract in ``schemas``.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ProjectsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
