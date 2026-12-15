"""Projects: several efforts, tasks, and groups that a software project uses as versions."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest_asyncio

from winnie_api.main import create_app
from winnie_api.settings import DatabaseConfig, Settings
from winnie_core.config import AuthConfig, JobsConfig
from winnie_mail.config import MailConfig
from winnie_meetings.config import MeetingsConfig
from winnie_projects.config import ProjectsConfig

PASSWORD = "correct horse battery"


def _settings(tmp_path: Path, *, auth: bool) -> Settings:
    return Settings(
        log_root=str(tmp_path / "logs"),
        routes={},
        mail=MailConfig(enabled=False),
        projects=ProjectsConfig(enabled=True),
        meetings=MeetingsConfig(
            enabled=True,
            local_root=str(tmp_path / "meetings"),
            notes_root=str(tmp_path / "notes"),
            max_upload_mb=1,
        ),
        auth=AuthConfig(enabled=auth, allow_registration=True),
        database=DatabaseConfig(
            url=f"sqlite+aiosqlite:///{tmp_path / 'projects.db'}",
            auto_create_tables=True,
        ),
        jobs=JobsConfig(backend="inline"),
    )


@pytest_asyncio.fixture
async def client(tmp_path: Path):
    app = create_app(settings=_settings(tmp_path, auth=False))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as test_client:
            yield test_client


@pytest_asyncio.fixture
async def accounts(tmp_path: Path):
    app = create_app(settings=_settings(tmp_path, auth=True))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as test_client:
            yield test_client


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return _bearer(response.json()["access_token"])


async def test_a_project_holds_a_version_and_a_backlog(client: httpx.AsyncClient) -> None:
    created = await client.post(
        "/api/v1/projects",
        json={"name": "  Winnie  ", "description": "the assistant", "kind": "software"},
    )
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["name"] == "Winnie"
    assert project["description"] == "the assistant"
    assert project["kind"] == "software"
    assert project["status"] == "active"
    project_id = project["id"]

    version = await client.post(
        f"/api/v1/projects/{project_id}/groups",
        json={"name": "0.4", "goal": "projects", "target_on": "2026-11-20"},
    )
    assert version.status_code == 201, version.text
    board = version.json()
    assert board["groups"][0]["name"] == "0.4"
    assert board["groups"][0]["target_on"] == "2026-11-20"
    group_id = board["groups"][0]["id"]

    filed = await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Ship the page", "group_id": group_id, "priority": "P1"},
    )
    assert filed.status_code == 201, filed.text
    loose = await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Decide the name"},
    )
    assert loose.status_code == 201, loose.text
    board = loose.json()
    assert [task["title"] for task in board["groups"][0]["tasks"]] == ["Ship the page"]
    assert [task["title"] for task in board["backlog"]] == ["Decide the name"]

    listed = await client.get("/api/v1/projects")
    assert listed.status_code == 200
    row = listed.json()["projects"][0]
    assert row["open_tasks"] == 2
    assert row["open_groups"] == 1
    assert row["doing_tasks"] == 0


async def test_project_information_is_markdown_beside_the_board(
    client: httpx.AsyncClient,
) -> None:
    created = await client.post(
        "/api/v1/projects",
        json={"name": "Winnie", "description": "# Goals\n\nShip the board."},
    )
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["description"] == "# Goals\n\nShip the board."
    assert project["content_updated_at"]
    project_id = project["id"]

    board = (await client.get(f"/api/v1/projects/{project_id}")).json()
    assert board["documents"] == {
        "requirements": "",
        "roadmap": "",
    }

    updated = await client.patch(
        f"/api/v1/projects/{project_id}/documents",
        json={
            "requirements": "- [ ] R1: one\n- [x] R2: two",
            "roadmap": "## 0.4\n\n- ship the page",
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["documents"]["requirements"].startswith("- [ ] R1")
    assert body["documents"]["roadmap"].startswith("## 0.4")
    assert body["project"]["content_updated_at"]

    # The description is a project field; editing it does not touch the two
    # documents, and an empty documents call is a refusal rather than a no-op.
    patched = await client.patch(
        f"/api/v1/projects/{project_id}", json={"description": "Updated goals."}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["description"] == "Updated goals."
    empty = await client.patch(
        f"/api/v1/projects/{project_id}/documents", json={}
    )
    assert empty.status_code == 400
    assert "nothing to update" in empty.json()["detail"]


async def test_memos_are_a_list_of_documents(
    client: httpx.AsyncClient,
) -> None:
    project = (
        await client.post("/api/v1/projects", json={"name": "Winnie"})
    ).json()
    project_id = project["id"]
    assert (await client.get(f"/api/v1/projects/{project_id}")).json()["memos"] == []

    first = await client.post(
        f"/api/v1/projects/{project_id}/memos",
        json={
            "title": "当前上下文",
            "body": "- 共享目录在主机本地\n- 待确认 assistant 写入门控",
        },
    )
    assert first.status_code == 201, first.text
    first = first.json()
    assert first["title"] == "当前上下文"
    assert "待确认" in first["body"]

    second = await client.post(
        f"/api/v1/projects/{project_id}/memos",
        json={"title": "外部参考", "body": "见 docs/projects.md"},
    )
    assert second.status_code == 201
    second = second.json()

    board = (await client.get(f"/api/v1/projects/{project_id}")).json()
    assert {memo["title"] for memo in board["memos"]} == {
        "当前上下文",
        "外部参考",
    }
    assert "body" not in board["memos"][0]

    detail = await client.get(
        f"/api/v1/projects/{project_id}/memos/{first['id']}"
    )
    assert detail.status_code == 200
    assert "共享目录" in detail.json()["body"]

    patched = await client.patch(
        f"/api/v1/projects/{project_id}/memos/{first['id']}",
        json={"title": "当前上下文（更新）", "body": "新的上下文"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"].endswith("（更新）")
    assert patched.json()["body"] == "新的上下文"

    deleted = await client.delete(
        f"/api/v1/projects/{project_id}/memos/{second['id']}"
    )
    assert deleted.status_code == 204
    remaining = await client.get(f"/api/v1/projects/{project_id}/memos")
    assert [memo["title"] for memo in remaining.json()] == ["当前上下文（更新）"]

    # Deleting the project removes its memos too.
    assert (
        await client.delete(f"/api/v1/projects/{project_id}")
    ).status_code == 204
    missing = await client.get(
        f"/api/v1/projects/{project_id}/memos/{first['id']}"
    )
    assert missing.status_code == 404


async def test_lessons_are_files_with_a_stable_slug(
    client: httpx.AsyncClient,
) -> None:
    project = (
        await client.post("/api/v1/projects", json={"name": "Winnie"})
    ).json()
    project_id = project["id"]
    assert (await client.get(f"/api/v1/projects/{project_id}")).json()["lessons"] == []

    first = await client.post(
        f"/api/v1/projects/{project_id}/lessons",
        json={
            "slug": "20261215-test-lesson",
            "title": "A test lesson",
            "body": "# A test lesson\n\nSignal and procedure.",
        },
    )
    assert first.status_code == 201, first.text
    first = first.json()
    assert first["slug"] == "20261215-test-lesson"
    assert first["title"] == "A test lesson"
    assert first["body"].startswith("# A test lesson")

    duplicate = await client.post(
        f"/api/v1/projects/{project_id}/lessons",
        json={"slug": "20261215-test-lesson", "title": "Another"},
    )
    assert duplicate.status_code == 400
    assert "already exists" in duplicate.json()["detail"]

    # A trailing .md is normalised away, so the stored value is a file stem.
    second = await client.post(
        f"/api/v1/projects/{project_id}/lessons",
        json={"slug": "20261214-second.md", "title": "Second"},
    )
    assert second.status_code == 201, second.text
    assert second.json()["slug"] == "20261214-second"

    board = (await client.get(f"/api/v1/projects/{project_id}")).json()
    assert [lesson["slug"] for lesson in board["lessons"]] == [
        "20261215-test-lesson",
        "20261214-second",
    ]
    assert "body" not in board["lessons"][0]

    detail = await client.get(
        f"/api/v1/projects/{project_id}/lessons/{first['id']}"
    )
    assert detail.status_code == 200
    assert "Signal and procedure" in detail.json()["body"]

    patched = await client.patch(
        f"/api/v1/projects/{project_id}/lessons/{first['id']}",
        json={"title": "A test lesson (updated)", "body": "new body"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"].endswith("(updated)")
    assert patched.json()["body"] == "new body"

    assert (
        await client.delete(
            f"/api/v1/projects/{project_id}/lessons/{second.json()['id']}"
        )
    ).status_code == 204
    remaining = await client.get(f"/api/v1/projects/{project_id}/lessons")
    assert [lesson["slug"] for lesson in remaining.json()] == [
        "20261215-test-lesson"
    ]


async def test_shipping_a_version_leaves_unfinished_tasks(
    client: httpx.AsyncClient,
) -> None:
    project_id = (
        await client.post("/api/v1/projects", json={"name": "App", "kind": "software"})
    ).json()["id"]
    board = (
        await client.post(
            f"/api/v1/projects/{project_id}/groups", json={"name": "1.0"}
        )
    ).json()
    group_id = board["groups"][0]["id"]
    board = (
        await client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={"title": "Still open", "group_id": group_id},
        )
    ).json()
    task_id = board["groups"][0]["tasks"][0]["id"]

    shipped = await client.patch(
        f"/api/v1/projects/{project_id}/groups/{group_id}",
        json={"status": "shipped"},
    )
    assert shipped.status_code == 200, shipped.text
    group = shipped.json()["groups"][0]
    assert group["status"] == "shipped"
    assert group["shipped_at"]
    assert group["tasks"][0]["status"] == "todo"
    assert group["tasks"][0]["completed_at"] == ""

    done = await client.patch(
        f"/api/v1/projects/{project_id}/tasks/{task_id}",
        json={"status": "done"},
    )
    task = done.json()["groups"][0]["tasks"][0]
    assert task["status"] == "done"
    assert task["completed_at"]

    reopened = await client.patch(
        f"/api/v1/projects/{project_id}/tasks/{task_id}",
        json={"status": "doing"},
    )
    task = reopened.json()["groups"][0]["tasks"][0]
    assert task["status"] == "doing"
    assert task["completed_at"] == ""


async def test_deleting_a_group_returns_its_tasks_to_the_backlog(
    client: httpx.AsyncClient,
) -> None:
    project_id = (
        await client.post("/api/v1/projects", json={"name": "Notes"})
    ).json()["id"]
    board = (
        await client.post(
            f"/api/v1/projects/{project_id}/groups", json={"name": "Phase 1"}
        )
    ).json()
    group_id = board["groups"][0]["id"]
    await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "First", "group_id": group_id},
    )
    await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Second", "group_id": group_id},
    )
    await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Already loose"},
    )

    removed = await client.delete(f"/api/v1/projects/{project_id}/groups/{group_id}")
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["groups"] == []
    assert [task["title"] for task in body["backlog"]] == [
        "Already loose",
        "First",
        "Second",
    ]
    assert all(task["group_id"] is None for task in body["backlog"])


async def test_a_task_moves_between_groups_and_reorder_is_exact(
    client: httpx.AsyncClient,
) -> None:
    project_id = (
        await client.post("/api/v1/projects", json={"name": "Move"})
    ).json()["id"]
    first = (
        await client.post(
            f"/api/v1/projects/{project_id}/groups", json={"name": "A"}
        )
    ).json()
    second = (
        await client.post(
            f"/api/v1/projects/{project_id}/groups", json={"name": "B"}
        )
    ).json()
    group_a = second["groups"][0]["id"]
    group_b = second["groups"][1]["id"]
    assert [group["name"] for group in second["groups"]] == ["A", "B"]

    filed = await client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "Item", "group_id": group_a},
    )
    task_id = filed.json()["groups"][0]["tasks"][0]["id"]
    moved = await client.patch(
        f"/api/v1/projects/{project_id}/tasks/{task_id}",
        json={"group_id": group_b},
    )
    board = moved.json()
    assert board["groups"][0]["tasks"] == []
    assert [task["title"] for task in board["groups"][1]["tasks"]] == ["Item"]

    swapped = await client.post(
        f"/api/v1/projects/{project_id}/groups/reorder",
        json={"ids": [group_b, group_a]},
    )
    assert [group["name"] for group in swapped.json()["groups"]] == ["B", "A"]

    partial = await client.post(
        f"/api/v1/projects/{project_id}/groups/reorder",
        json={"ids": [group_a]},
    )
    assert partial.status_code == 400

    # The first response is unused beyond building the second group; keep the
    # name so a failure here points at creation rather than the move.
    assert first["groups"][0]["name"] == "A"


async def test_archived_projects_leave_the_default_list(
    client: httpx.AsyncClient,
) -> None:
    project_id = (
        await client.post("/api/v1/projects", json={"name": "Old"})
    ).json()["id"]
    updated = await client.patch(
        f"/api/v1/projects/{project_id}", json={"status": "archived"}
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "archived"

    hidden = await client.get("/api/v1/projects")
    assert hidden.json()["projects"] == []
    shown = await client.get("/api/v1/projects", params={"include_archived": True})
    assert [row["name"] for row in shown.json()["projects"]] == ["Old"]

    deleted = await client.delete(f"/api/v1/projects/{project_id}")
    assert deleted.status_code == 204
    missing = await client.get(f"/api/v1/projects/{project_id}")
    assert missing.status_code == 404


async def test_another_account_cannot_see_the_project(accounts: httpx.AsyncClient) -> None:
    alice = await _register(accounts, "alice")
    bob = await _register(accounts, "bob")
    created = await accounts.post(
        "/api/v1/projects", headers=alice, json={"name": "Alice only"}
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]

    denied = await accounts.get(f"/api/v1/projects/{project_id}", headers=bob)
    assert denied.status_code == 404
    own = await accounts.get("/api/v1/projects", headers=alice)
    assert [row["name"] for row in own.json()["projects"]] == ["Alice only"]
    theirs = await accounts.get("/api/v1/projects", headers=bob)
    assert theirs.json()["projects"] == []


async def test_a_blank_name_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/v1/projects", json={"name": "   "})
    assert response.status_code == 422


async def test_a_task_history_records_changes_beside_comments(
    client: httpx.AsyncClient,
) -> None:
    project = (
        await client.post("/api/v1/projects", json={"name": "History", "identifier": "HI"})
    ).json()
    project_id = project["id"]
    group = (
        await client.post(f"/api/v1/projects/{project_id}/groups", json={"name": "0.1"})
    ).json()["groups"][0]
    board = (
        await client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={"title": "Write it down", "priority": "P3"},
        )
    ).json()
    task = board["backlog"][0]
    task_id = task["id"]
    url = f"/api/v1/projects/{project_id}/tasks/{task_id}"

    changed = await client.patch(
        url,
        json={
            "status": "doing",
            "priority": "P1",
            "due_on": "2026-12-20",
            "group_id": group["id"],
            "labels": ["user", "blocked"],
            "title": "Write it down carefully",
        },
    )
    assert changed.status_code == 200, changed.text
    await client.post(
        f"{url}/comments", json={"body": "Picked this up; the copy needs a rewrite."}
    )

    detail = (await client.get(f"/api/v1/projects/{project_id}/tasks/{task_id}")).json()
    activity = detail["activity"]
    assert [entry["kind"] for entry in activity] == [
        "created",
        "title",
        "priority",
        "due",
        "status",
        "group",
        "labels",
        "comment",
    ], activity
    # The values are the field's before and after, in the order applied.
    by_kind = {entry["kind"]: entry for entry in activity}
    assert by_kind["status"]["from_value"] == "todo"
    assert by_kind["status"]["to_value"] == "doing"
    assert by_kind["priority"]["from_value"] == "P3"
    assert by_kind["group"]["to_value"] == "0.1"
    assert by_kind["due"]["from_value"] == ""
    assert by_kind["due"]["to_value"] == "2026-12-20"
    assert by_kind["comment"]["body"].startswith("Picked this up")
    # Comments keep their own list and count, so older clients still work.
    assert [comment["body"] for comment in detail["comments"]] == [
        "Picked this up; the copy needs a rewrite."
    ]
    assert detail["comment_count"] == 1

    # Re-sending the values a task already has is not a change.
    again = await client.patch(url, json={"status": "doing", "priority": "P1"})
    assert again.status_code == 200
    repeat = (
        await client.get(f"/api/v1/projects/{project_id}/tasks/{task_id}")
    ).json()["activity"]
    assert len(repeat) == len(activity)

    trashed = await client.delete(url)
    assert trashed.status_code == 200
    await client.post(f"{url}/restore")
    after = (await client.get(url)).json()["activity"]
    assert [entry["kind"] for entry in after][-2:] == ["deleted", "restored"]
