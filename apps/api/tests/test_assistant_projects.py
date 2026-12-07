"""The assistant's read-only view of the owner's task board.

The tools are thin: they format what ``ProjectService`` returns. What matters is
that a model asked "what is open" gets the keys, the counts and the description,
and that the tools are absent rather than broken when the board is disabled.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest_asyncio

from winnie_assistant.search import FakeSearchProvider
from winnie_assistant.skills import build_skills
from winnie_assistant.tools import ToolBox
from winnie_core.db import create_all, create_engine, create_session_factory
from winnie_projects import ProjectService
from winnie_projects.schemas import ProjectCreate, TaskCreate, TaskUpdate

TZ = ZoneInfo("Asia/Shanghai")
OWNER = "owner-1"


@pytest_asyncio.fixture
async def service(tmp_path: Path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'board.db'}")
    await create_all(engine)
    yield ProjectService(create_session_factory(engine))
    await engine.dispose()


def make_toolbox(service: ProjectService | None) -> ToolBox:
    return ToolBox(
        search=FakeSearchProvider(),
        index=None,
        memory=None,
        scheduler=None,
        http=httpx.AsyncClient(),
        projects=service,
        projects_owner=(_owner if service is not None else None),
        timezone=TZ,
        clock=lambda: datetime(2026, 12, 8, 1, 0, tzinfo=TZ),
    )


async def _owner() -> str:
    return OWNER


async def seed(service: ProjectService) -> None:
    """One finished task with a description and labels, one open P0 task."""
    project = await service.create_project(
        OWNER, ProjectCreate(name="WLB Homepage", kind="software", identifier="H")
    )
    project_id = uuid.UUID(project.id)
    board = await service.create_task(
        OWNER,
        project_id,
        TaskCreate(
            title="UFW 收口",
            notes="**Done when:** the port list matches.",
            priority="P1",
            labels=["user", "B-backlog"],
        ),
    )
    finished = uuid.UUID(board.backlog[0].id)
    await service.update_task(OWNER, project_id, finished, TaskUpdate(status="done"))
    await service.create_task(
        OWNER, project_id, TaskCreate(title="Still open", priority="P0")
    )
    second = await service.list_tasks(OWNER, search="Still open")
    await service.add_comment(
        OWNER, project_id, uuid.UUID(second.tasks[0].id), "2026-12-08: started"
    )


async def call(box: ToolBox, name: str, **arguments) -> str:
    return await box.execute(name, arguments, conversation_id="conv")


def schema_names(box: ToolBox) -> set[str]:
    return {schema["function"]["name"] for schema in box.schemas()}


def test_a_disabled_board_hides_the_schemas() -> None:
    assert "list_projects" not in schema_names(make_toolbox(None))
    # Any wired service enables them; the tools themselves fail closed if the
    # service is not the expected type.
    assert "list_projects" in schema_names(make_toolbox(object()))


async def test_list_projects_reports_keys_and_counts(service: ProjectService) -> None:
    await seed(service)
    text = await call(make_toolbox(service), "list_projects")
    assert "WLB Homepage" in text
    assert "open 1" in text
    assert "done 1" in text


async def test_list_project_tasks_is_open_by_default(service: ProjectService) -> None:
    await seed(service)
    text = await call(make_toolbox(service), "list_project_tasks")
    assert "Still open" in text
    assert "UFW 收口" not in text


async def test_list_project_tasks_filters_by_state_priority_and_label(
    service: ProjectService,
) -> None:
    await seed(service)
    box = make_toolbox(service)

    done = await call(box, "list_project_tasks", state="done", project="H")
    assert "UFW 收口" in done
    assert "Still open" not in done

    p0 = await call(box, "list_project_tasks", priority="P0")
    assert "Still open" in p0

    labelled = await call(box, "list_project_tasks", label=["user"], state="all")
    assert "UFW 收口" in labelled
    assert "Still open" not in labelled


async def test_read_project_task_returns_the_description_and_evidence(
    service: ProjectService,
) -> None:
    await seed(service)
    box = make_toolbox(service)

    described = await call(box, "read_project_task", ref="H-1")
    assert "**Done when:** the port list matches." in described
    assert "status: done" in described

    with_comment = await call(box, "read_project_task", ref="H-2")
    assert "Still open" in with_comment
    assert "2026-12-08: started" in with_comment


async def test_an_unknown_project_is_reported_with_the_known_ones(
    service: ProjectService,
) -> None:
    await seed(service)
    text = await call(make_toolbox(service), "list_project_tasks", project="ZZZ")
    assert text.startswith("ERROR:")
    assert "WLB Homepage" in text


def test_the_projects_skill_carries_the_tools() -> None:
    skills = build_skills(make_toolbox(object()))
    by_name = {skill.manifest.name: skill for skill in skills}
    assert "projects" in by_name
    assert set(by_name["projects"].manifest.tools) == {
        "list_projects",
        "list_project_tasks",
        "read_project_task",
    }
