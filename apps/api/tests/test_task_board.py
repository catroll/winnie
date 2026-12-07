"""The task board: keys, labels, evidence, trash and machine tokens.

These cover the gaps named in ``docs/projects-vikunja-migration.md``. The
service-level ones go through ``ProjectService`` directly because they need to
write a row a client is not allowed to write (an alias, an old deletion stamp).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from winnie_api.main import create_app
from winnie_api.settings import DatabaseConfig, Settings
from winnie_core.auth.models import utcnow
from winnie_core.config import AuthConfig, JobsConfig
from winnie_core.db import create_all, create_engine, create_session_factory
from winnie_mail.config import MailConfig
from winnie_meetings.config import MeetingsConfig
from winnie_projects.config import ProjectsConfig
from winnie_projects.models import TaskAlias
from winnie_projects.service import ProjectService, TRASH_RETENTION_DAYS

PASSWORD = "correct horse battery"


def _settings(path: Path) -> Settings:
    return Settings(
        log_root=str(path / "logs"),
        routes={},
        mail=MailConfig(enabled=False),
        projects=ProjectsConfig(enabled=True),
        meetings=MeetingsConfig(
            enabled=True,
            local_root=str(path / "meetings"),
            notes_root=str(path / "notes"),
            max_upload_mb=1,
        ),
        auth=AuthConfig(enabled=True, allow_registration=True),
        database=DatabaseConfig(
            url=f"sqlite+aiosqlite:///{path / 'board.db'}",
            auto_create_tables=True,
        ),
        jobs=JobsConfig(backend="inline"),
    )


@pytest_asyncio.fixture
async def app(tmp_path: Path):
    application = create_app(settings=_settings(tmp_path))
    async with application.router.lifespan_context(application):
        yield application


@pytest_asyncio.fixture
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as test_client:
        yield test_client


@pytest_asyncio.fixture
async def auth(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"username": "woody", "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _project(
    client: httpx.AsyncClient, auth: dict[str, str], *, identifier: str = "H"
) -> str:
    response = await client.post(
        "/api/v1/projects",
        json={"name": "Board", "kind": "software", "identifier": identifier},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _task(
    client: httpx.AsyncClient,
    auth: dict[str, str],
    project_id: str,
    title: str,
    **extra,
) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": title, **extra},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    board = response.json()
    everything = [task for group in board["groups"] for task in group["tasks"]]
    everything += board["backlog"]
    return next(task for task in everything if task["title"] == title)


# -- G1: priority ---------------------------------------------------------


async def test_priority_is_p0_to_p3_or_none(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    project_id = await _project(client, auth)
    first = await _task(client, auth, project_id, "Urgent", priority="P0")
    second = await _task(client, auth, project_id, "Later", priority="P3")
    third = await _task(client, auth, project_id, "Unranked")
    assert first["priority"] == "P0"
    assert second["priority"] == "P3"
    # No priority is not the same as the least urgent one.
    assert third["priority"] == "none"

    rejected = await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Old vocabulary", "priority": "high"},
        headers=auth,
    )
    assert rejected.status_code == 422


# -- G4: keys -------------------------------------------------------------


async def test_task_keys_increment_and_are_not_reused(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    project_id = await _project(client, auth, identifier="WN")
    first = await _task(client, auth, project_id, "First")
    second = await _task(client, auth, project_id, "Second")
    assert first["key"] == "WN-1"
    assert second["key"] == "WN-2"

    deleted = await client.delete(
        f"/api/v1/projects/{project_id}/tasks/{second['id']}", headers=auth
    )
    assert deleted.status_code == 200, deleted.text
    third = await _task(client, auth, project_id, "Third")
    # A key that was quoted somewhere must keep naming the same task, so the
    # counter does not roll back over a delete.
    assert third["key"] == "WN-3"

    resolved = await client.get("/api/v1/tasks/WN-1", headers=auth)
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["title"] == "First"


async def test_two_projects_cannot_share_a_prefix(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    await _project(client, auth, identifier="H")
    clash = await client.post(
        "/api/v1/projects",
        json={"name": "Other", "identifier": "h"},
        headers=auth,
    )
    assert clash.status_code == 400
    assert "already in use" in clash.json()["detail"]


# -- G2: labels -----------------------------------------------------------


async def test_labels_attach_filter_and_dedupe(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    project_id = await _project(client, auth)
    tagged = await _task(
        client, auth, project_id, "Tagged", labels=["B20261207-vikunja", "user", "USER"]
    )
    plain = await _task(client, auth, project_id, "Plain")
    assert sorted(label["name"] for label in tagged["labels"]) == [
        "B20261207-vikunja",
        "user",
    ]
    assert plain["labels"] == []

    vocabulary = await client.get("/api/v1/labels", headers=auth)
    assert sorted(row["name"] for row in vocabulary.json()["labels"]) == [
        "B20261207-vikunja",
        "user",
    ]

    both = "B20261207-vikunja,user"
    filtered = await client.get(
        "/api/v1/tasks", params={"label": both.split(",")}, headers=auth
    )
    assert [task["key"] for task in filtered.json()["tasks"]] == [tagged["key"]]

    # An update replaces the whole set, which is what a CLI flag means.
    cleared = await client.patch(
        f"/api/v1/projects/{project_id}/tasks/{tagged['id']}",
        json={"labels": []},
        headers=auth,
    )
    assert cleared.status_code == 200
    board = cleared.json()
    row = next(task for task in board["backlog"] if task["id"] == tagged["id"])
    assert row["labels"] == []


# -- G3: comments ---------------------------------------------------------


async def test_comments_are_the_evidence_trail(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    project_id = await _project(client, auth)
    task = await _task(client, auth, project_id, "Needs evidence")
    added = await client.post(
        f"/api/v1/projects/{project_id}/tasks/{task['id']}/comments",
        json={"body": "2026-12-07: verified with make test"},
        headers=auth,
    )
    assert added.status_code == 201, added.text

    detail = await client.get(f"/api/v1/tasks/{task['key']}", headers=auth)
    body = detail.json()
    assert body["comment_count"] == 1
    assert body["comments"][0]["body"].startswith("2026-12-07")

    listed = await client.get(
        f"/api/v1/projects/{project_id}/tasks/{task['id']}/comments", headers=auth
    )
    assert len(listed.json()) == 1


# -- G5: search -----------------------------------------------------------


async def test_search_reads_titles_and_notes(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    project_id = await _project(client, auth)
    await _task(client, auth, project_id, "Alpha", notes="mentions watermelon")
    await _task(client, auth, project_id, "Watermelon in the title")
    await _task(client, auth, project_id, "Unrelated")

    found = await client.get(
        "/api/v1/tasks", params={"search": "watermelon"}, headers=auth
    )
    titles = sorted(task["title"] for task in found.json()["tasks"])
    assert titles == ["Alpha", "Watermelon in the title"]
    assert found.json()["total"] == 2


async def test_open_means_not_done_and_includes_dropped(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    project_id = await _project(client, auth)
    await _task(client, auth, project_id, "Todo")
    done = await _task(client, auth, project_id, "Done")
    dropped = await _task(client, auth, project_id, "Dropped")
    await client.patch(
        f"/api/v1/projects/{project_id}/tasks/{done['id']}",
        json={"status": "done"},
        headers=auth,
    )
    await client.patch(
        f"/api/v1/projects/{project_id}/tasks/{dropped['id']}",
        json={"status": "dropped"},
        headers=auth,
    )

    open_rows = await client.get(
        "/api/v1/tasks", params={"status": "open"}, headers=auth
    )
    assert sorted(task["title"] for task in open_rows.json()["tasks"]) == [
        "Dropped",
        "Todo",
    ]

    listed = await client.get("/api/v1/projects", headers=auth)
    row = listed.json()["projects"][0]
    assert row["open_tasks"] == 2
    assert row["done_tasks"] == 1


async def test_importing_a_done_task_does_not_invent_a_completion_time(
    client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    """102 of the source's done tasks had no date; "now" would be a lie."""
    project_id = await _project(client, auth)
    board = (
        await client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={"title": "Was done elsewhere", "status": "done"},
            headers=auth,
        )
    ).json()
    task = board["backlog"][0]
    assert task["status"] == "done"
    assert task["completed_at"] == ""

    dated = (
        await client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Was done on a known day",
                "status": "done",
                "completed_at": "2026-12-03T10:11:12Z",
            },
            headers=auth,
        )
    ).json()
    carried = next(t for t in dated["backlog"] if t["title"].startswith("Was done on"))
    assert carried["completed_at"] == "2026-12-03T10:11:12Z"


# -- G6: trash ------------------------------------------------------------


async def test_delete_is_recoverable(client: httpx.AsyncClient, auth: dict[str, str]) -> None:
    project_id = await _project(client, auth)
    task = await _task(client, auth, project_id, "Short-lived")

    deleted = await client.delete(
        f"/api/v1/projects/{project_id}/tasks/{task['id']}", headers=auth
    )
    assert deleted.status_code == 200
    board = deleted.json()
    assert board["trash_count"] == 1
    assert task["id"] not in [t["id"] for t in board["backlog"]]

    trash = await client.get(f"/api/v1/projects/{project_id}/trash", headers=auth)
    assert [row["id"] for row in trash.json()["tasks"]] == [task["id"]]
    assert trash.json()["retention_days"] == TRASH_RETENTION_DAYS

    restored = await client.post(
        f"/api/v1/projects/{project_id}/tasks/{task['id']}/restore", headers=auth
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["trash_count"] == 0
    assert restored.json()["backlog"][0]["id"] == task["id"]

    again = await client.post(
        f"/api/v1/projects/{project_id}/tasks/{task['id']}/restore", headers=auth
    )
    assert again.status_code == 400


# -- service-level: aliases and the restore window -----------------------


@pytest_asyncio.fixture
async def service(tmp_path: Path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'svc.db'}")
    await create_all(engine)
    yield ProjectService(create_session_factory(engine))
    await engine.dispose()


async def test_an_old_id_still_names_its_task(service: ProjectService) -> None:
    from winnie_projects.schemas import ProjectCreate

    from winnie_projects.schemas import TaskCreate

    project = await service.create_project(
        "owner", ProjectCreate(name="Staticize", identifier="ST")
    )
    project_id = uuid.UUID(project.id)
    board = await service.create_task(
        "owner", project_id, TaskCreate(title="Old id carrier")
    )
    task = board.backlog[0]
    async with service.session_factory() as session:
        session.add(
            TaskAlias(
                project_id=project_id,
                alias="ST-005",
                task_id=uuid.UUID(task.id),
            )
        )
        await session.commit()

    found = await service.resolve_task("owner", "ST-005")
    assert str(found.id) == task.id
    # The generated key resolves too, and to the same row.
    assert (await service.resolve_task("owner", task.key)).title == task.title


async def test_restore_is_refused_after_the_window(service: ProjectService) -> None:
    from winnie_projects.schemas import ProjectCreate, TaskCreate

    project = await service.create_project(
        "owner", ProjectCreate(name="Board", identifier="B")
    )
    project_id = uuid.UUID(project.id)
    board = await service.create_task("owner", project_id, TaskCreate(title="Old"))
    task_id = uuid.UUID(board.backlog[0].id)

    async with service.session_factory() as session:
        from winnie_projects.models import Task

        row = await session.get(Task, task_id)
        row.deleted_at = utcnow() - timedelta(days=TRASH_RETENTION_DAYS + 1)
        await session.commit()

    with pytest.raises(Exception) as raised:
        await service.restore_task("owner", project_id, task_id)
    assert "restore window" in str(raised.value)

    purged = await service.purge_expired_trash("owner")
    assert purged == 1


# -- G7: machine token ----------------------------------------------------


async def test_a_machine_token_reads_and_a_read_token_cannot_write(
    app, client: httpx.AsyncClient, auth: dict[str, str]
) -> None:
    project_id = await _project(client, auth)

    read_token, row = await app.state.auth_service.create_api_token(
        username="woody", name="eqr-task", scope="read"
    )
    assert read_token.startswith("wnt_")
    read_headers = {"Authorization": f"Bearer {read_token}"}

    listed = await client.get("/api/v1/tasks", headers=read_headers)
    assert listed.status_code == 200, listed.text

    refused = await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Should not exist"},
        headers=read_headers,
    )
    assert refused.status_code == 403
    assert "read-only" in refused.json()["detail"]

    write_token, _ = await app.state.auth_service.create_api_token(
        username="woody", name="writer", scope="write"
    )
    write_headers = {"Authorization": f"Bearer {write_token}"}
    created = await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Allowed"},
        headers=write_headers,
    )
    assert created.status_code == 201, created.text

    await app.state.auth_service.revoke_api_token(
        username="woody", token_id=row.id
    )
    gone = await client.get("/api/v1/tasks", headers=read_headers)
    assert gone.status_code == 401
