"""The ``eqr-task`` client: argument handling, formatting and the calls it makes.

The transport is replaced with a recorder, so these assert the contract an agent
depends on — which endpoint, which flags, what the line looks like — without a
running server. The live path is exercised separately against the real API.
"""

from __future__ import annotations

import pytest

from winnie_projects import cli


def task(**overrides) -> dict:
    base = {
        "id": "00000000-0000-0000-0000-000000000001",
        "project_id": "00000000-0000-0000-0000-0000000000aa",
        "group_id": None,
        "number": 1,
        "key": "H-1",
        "title": "Ship it",
        "notes": "",
        "status": "todo",
        "priority": "none",
        "due_on": "",
        "position": 0,
        "labels": [],
        "comment_count": 0,
        "created_at": "2026-12-08T00:00:00Z",
        "updated_at": "2026-12-08T00:00:00Z",
        "completed_at": "",
    }
    base.update(overrides)
    return base


class Recorder:
    """Stands in for the HTTP layer and records what the command asked for."""

    def __init__(self, responses: dict[tuple[str, str], object] | None = None) -> None:
        self.calls: list[tuple[str, str, object, object]] = []
        self.responses = responses or {}

    def __call__(self, method, path, body=None, params=None):
        self.calls.append((method, path, body, params))
        matches = [
            (prefix, payload)
            for (wanted_method, prefix), payload in self.responses.items()
            if method == wanted_method and path.startswith(prefix)
        ]
        if matches:
            # Longest prefix wins: the project list and one project share a
            # prefix, and the more specific answer is the one being asked for.
            return max(matches, key=lambda match: len(match[0]))[1]
        if path.startswith("/api/v1/tasks/"):
            return task()
        # Writes inside a project answer with the task (comment) or the board;
        # these tests only care that the call was made.
        if method in {"PATCH", "POST"} and path.startswith("/api/v1/projects/"):
            return task()
        raise AssertionError(f"unexpected call: {method} {path}")

    @property
    def last(self):
        return self.calls[-1]


def run(monkeypatch, argv: list[str], recorder: Recorder) -> int:
    monkeypatch.setattr(cli, "api_ok", recorder)
    return cli.main(argv)


# -- vocabulary -----------------------------------------------------------


def test_priority_vocabulary() -> None:
    assert cli.priority_value("p0") == "P0"
    assert cli.priority_value("none") == "none"
    assert cli.priority_value(None) is None
    with pytest.raises(cli.TaskError):
        cli.priority_value("high")


def test_short_task_shows_the_handle_and_the_state() -> None:
    line = cli.short_task(
        task(
            priority="P1",
            labels=[{"id": "x", "name": "user", "color": ""}],
            comment_count=2,
        )
    )
    assert line.startswith("H-1  [P1]  Ship it")
    assert "+user" in line
    assert "(2 comments)" in line

    done = cli.short_task(task(status="done"))
    assert "[x] Ship it" in done

    dropped = cli.short_task(task(status="dropped"))
    assert "(dropped)" in dropped

    unranked = cli.short_task(task(priority="none"))
    assert "[none]" not in unranked


# -- project resolution ---------------------------------------------------


def project(name: str, identifier: str) -> dict:
    return {
        "id": identifier or name,
        "name": name,
        "identifier": identifier,
        "open_tasks": 0,
        "done_tasks": 0,
    }


def project_board(**overrides) -> dict:
    project_row = {
        "id": "WN",
        "name": "Winnie",
        "identifier": "WN",
        "kind": "software",
        "status": "active",
        "description": "# Goals\n\nShip it.",
        "created_at": "2026-12-08T00:00:00Z",
        "updated_at": "2026-12-08T00:00:00Z",
        "content_updated_at": "2026-12-14T00:00:00Z",
    }
    board = {
        "project": project_row,
        "documents": {
            "requirements": "- [ ] R1: one\n- [x] R2: two",
            "roadmap": "## 0.4\n\n- ship",
        },
        "lessons": [
            {
                "id": "22222222-2222-4222-8222-222222222222",
                "project_id": "WN",
                "slug": "20261212-compound-reset-beats-component-class",
                "title": "A compound reset beats the component class",
                "created_at": "2026-12-15T00:00:00Z",
                "updated_at": "2026-12-15T00:00:00Z",
            }
        ],
        "memos": [
            {
                "id": "11111111-1111-4111-8111-111111111111",
                "project_id": "WN",
                "title": "Working context",
                "created_at": "2026-12-15T00:00:00Z",
                "updated_at": "2026-12-15T00:00:00Z",
            }
        ],
        "groups": [],
        "backlog": [task()],
        "trash_count": 0,
    }
    board.update(overrides)
    return board


def test_find_project_prefers_identifier_then_name_then_substring(monkeypatch) -> None:
    rows = [project("Winnie", "WN"), project("WLB Homepage", "H")]
    monkeypatch.setattr(cli, "api_ok", lambda *a, **k: {"projects": rows})
    assert cli.find_project("wn")["name"] == "Winnie"
    assert cli.find_project("wlb homepage")["identifier"] == "H"
    assert cli.find_project("wlb")["identifier"] == "H"


def test_find_project_refuses_an_ambiguous_substring(monkeypatch) -> None:
    rows = [project("Winnie", "WN"), project("Winnie Admin", "WA")]
    monkeypatch.setattr(cli, "api_ok", lambda *a, **k: {"projects": rows})
    with pytest.raises(cli.TaskError) as raised:
        cli.find_project("win")
    assert "ambiguous" in str(raised.value)


# -- commands -------------------------------------------------------------


def test_list_translates_flags_into_query_parameters(monkeypatch, capsys) -> None:
    recorder = Recorder(
        {("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
         ("GET", "/api/v1/tasks"): {"tasks": [task()], "total": 1}}
    )
    code = run(
        monkeypatch,
        ["list", "--project", "WN", "--open", "--label", "user", "--priority", "P1"],
        recorder,
    )
    assert code == 0
    method, path, body, params = recorder.last
    assert (method, path) == ("GET", "/api/v1/tasks")
    assert params["status"] == "open"
    assert params["project"] == "WN"
    assert params["label"] == ["user"]
    assert params["priority"] == "P1"
    assert "H-1" in capsys.readouterr().out


def test_add_sends_labels_and_a_first_comment(monkeypatch) -> None:
    created = task(key="WN-4", number=4, title="New")
    board = {"groups": [], "backlog": [created]}
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("POST", "/api/v1/projects/WN/tasks"): board,
            ("POST", "/api/v1/projects/WN/tasks/"): {"id": "c"},
            ("GET", "/api/v1/tasks/"): task(key="WN-4", title="New"),
        }
    )
    code = run(
        monkeypatch,
        ["add", "--project", "WN", "--title", "New", "--priority", "P2",
         "--label", "user", "--desc", "note", "--note", "hello"],
        recorder,
    )
    assert code == 0
    posted = recorder.calls[1]
    assert posted[1] == "/api/v1/projects/WN/tasks"
    assert posted[2]["labels"] == ["user"]
    assert posted[2]["priority"] == "P2"
    assert posted[2]["notes"] == "note"
    assert recorder.calls[2][1].endswith("/comments")


def test_update_replaces_the_label_set_and_reports_nothing_to_do(monkeypatch) -> None:
    current = task(labels=[{"id": "1", "name": "user", "color": ""}])
    recorder = Recorder({("GET", "/api/v1/tasks/"): current})
    run(monkeypatch, ["update", "H-1", "--label-add", "blocked",
                      "--label-remove", "user"], recorder)
    patch = next(call for call in recorder.calls if call[0] == "PATCH")
    assert patch[2]["labels"] == ["blocked"]

    # main() reports a user error and exits 1; it never raises at the caller.
    code = run(monkeypatch, ["update", "H-1"], Recorder({("GET", "/api/v1/tasks/"): current}))
    assert code == 1


def test_show_prints_notes_and_the_comment_trail(monkeypatch, capsys) -> None:
    detail = task(
        notes="Done when: it works",
        comments=[
            {"id": "c", "task_id": "t", "body": "evidence", "created_at": "2026-12-08T00:00:00Z"}
        ],
    )
    run(monkeypatch, ["show", "H-1"], Recorder({("GET", "/api/v1/tasks/"): detail}))
    printed = capsys.readouterr().out
    assert "Done when: it works" in printed
    assert "--- 2026-12-08T00:00:00Z" in printed
    assert "evidence" in printed


def test_done_marks_it_and_attaches_the_evidence(monkeypatch) -> None:
    recorder = Recorder({("GET", "/api/v1/tasks/"): task()})
    run(monkeypatch, ["done", "H-1", "--note", "tested"], recorder)
    paths = [call[1] for call in recorder.calls]
    assert any(path.endswith("/tasks/00000000-0000-0000-0000-000000000001") for path in paths)
    assert any(path.endswith("/comments") for path in paths)


def test_project_show_prints_every_document(monkeypatch, capsys) -> None:
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("GET", "/api/v1/projects/WN"): project_board(),
        }
    )
    code = run(monkeypatch, ["project", "show", "WN"], recorder)
    assert code == 0
    printed = capsys.readouterr().out
    assert "WN  Winnie  [software, active]" in printed
    assert "tasks: 0/1 done" in printed
    for heading in ("Description", "Requirements", "Roadmap", "Lessons", "Memos"):
        assert f"## {heading}" in printed
    assert "- [x] R2" in printed
    assert "20261212-compound-reset-beats-component-class.md" in printed
    assert "A compound reset beats the component class" in printed
    assert "Working context" in printed


def test_project_create_posts_then_writes_the_documents(
    monkeypatch, tmp_path, capsys
) -> None:
    requirements = tmp_path / "requirements.md"
    requirements.write_text("- [ ] R1: one\n", encoding="utf-8")
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("POST", "/api/v1/projects"): project("New system", "NW"),
            ("PATCH", "/api/v1/projects/NW/documents"): project_board(),
        }
    )
    code = run(
        monkeypatch,
        [
            "project",
            "create",
            "--name",
            "New system",
            "--identifier",
            "nw",
            "--kind",
            "software",
            "--description",
            "What it is for.",
            "--requirements-file",
            str(requirements),
        ],
        recorder,
    )
    assert code == 0
    created = next(call for call in recorder.calls if call[0] == "POST")
    assert created[1] == "/api/v1/projects"
    assert created[2] == {
        "name": "New system",
        "kind": "software",
        "identifier": "NW",
        "description": "What it is for.",
    }
    documents = next(call for call in recorder.calls if call[1].endswith("/documents"))
    assert documents[2] == {"requirements": "- [ ] R1: one\n"}
    assert "created NW  New system  (requirements)" in capsys.readouterr().out


def test_project_create_refuses_an_existing_name_or_prefix(
    monkeypatch, capsys
) -> None:
    recorder = Recorder(
        {("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]}}
    )
    code = run(monkeypatch, ["project", "create", "--name", "Winnie"], recorder)
    assert code == 1
    assert "already exists" in capsys.readouterr().err
    assert all(call[0] != "POST" for call in recorder.calls)

    code = run(
        monkeypatch,
        ["project", "create", "--name", "Another", "--identifier", "wn"],
        Recorder({("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]}}),
    )
    assert code == 1
    assert "identifier WN" in capsys.readouterr().err


def test_project_update_reads_files_and_sends_both_endpoints(
    monkeypatch, tmp_path, capsys
) -> None:
    requirements = tmp_path / "requirements.md"
    requirements.write_text("- [ ] R1: one\n", encoding="utf-8")
    roadmap = tmp_path / "roadmap.md"
    roadmap.write_text("## 0.4\n\n- ship\n", encoding="utf-8")
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("GET", "/api/v1/projects/WN"): project_board(),
            ("PATCH", "/api/v1/projects/WN/documents"): project_board(),
        }
    )
    code = run(
        monkeypatch,
        [
            "project",
            "update",
            "WN",
            "--description",
            "new description",
            "--requirements-file",
            str(requirements),
            "--roadmap-file",
            str(roadmap),
        ],
        recorder,
    )
    assert code == 0
    documents = next(call for call in recorder.calls if call[1].endswith("/documents"))
    assert documents[2] == {
        "requirements": "- [ ] R1: one\n",
        "roadmap": "## 0.4\n\n- ship\n",
    }
    description = next(
        call
        for call in recorder.calls
        if call[0] == "PATCH" and not call[1].endswith("/documents")
    )
    assert description[2] == {"description": "new description"}
    assert "updated WN  Winnie" in capsys.readouterr().out


def memo(**overrides) -> dict:
    base = {
        "id": "11111111-1111-4111-8111-111111111111",
        "project_id": "WN",
        "title": "Working context",
        "created_at": "2026-12-15T00:00:00Z",
        "updated_at": "2026-12-15T00:00:00Z",
    }
    base.update(overrides)
    return base


def lesson(**overrides) -> dict:
    base = {
        "id": "22222222-2222-4222-8222-222222222222",
        "project_id": "WN",
        "slug": "20261212-compound-reset-beats-component-class",
        "title": "A compound reset beats the component class",
        "created_at": "2026-12-15T00:00:00Z",
        "updated_at": "2026-12-15T00:00:00Z",
    }
    base.update(overrides)
    return base


def test_lesson_list_and_show(monkeypatch, capsys) -> None:
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("GET", "/api/v1/projects/WN/lessons"): [lesson()],
            (
                "GET",
                "/api/v1/projects/WN/lessons/22222222-2222-4222-8222-222222222222",
            ): lesson(body="# A compound reset\n\nSignal and procedure."),
        }
    )
    assert run(monkeypatch, ["lesson", "list", "--project", "WN"], recorder) == 0
    assert "20261212-compound-reset-beats-component-class.md" in capsys.readouterr().out

    assert (
        run(
            monkeypatch,
            ["lesson", "show", "--project", "WN", "20261212-compound-reset"],
            recorder,
        )
        == 0
    )
    printed = capsys.readouterr().out
    assert "A compound reset" in printed
    assert "Signal and procedure" in printed


def test_lesson_add_update_and_delete(monkeypatch, tmp_path, capsys) -> None:
    body = tmp_path / "lesson.md"
    body.write_text("# New lesson\n\nProcedure.\n", encoding="utf-8")
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("GET", "/api/v1/projects/WN/lessons"): [lesson()],
            ("POST", "/api/v1/projects/WN/lessons"): lesson(
                slug="20261215-new-lesson", title="New lesson"
            ),
            ("PATCH", "/api/v1/projects/WN/lessons/"): lesson(title="Edited"),
            ("DELETE", "/api/v1/projects/WN/lessons/"): None,
        }
    )

    assert (
        run(
            monkeypatch,
            [
                "lesson",
                "add",
                "--project",
                "WN",
                "--slug",
                "20261215-new-lesson",
                "--title",
                "New lesson",
                "--body-file",
                str(body),
            ],
            recorder,
        )
        == 0
    )
    created = next(call for call in recorder.calls if call[0] == "POST")
    assert created[2] == {
        "slug": "20261215-new-lesson",
        "title": "New lesson",
        "body": "# New lesson\n\nProcedure.\n",
    }

    assert (
        run(
            monkeypatch,
            [
                "lesson",
                "update",
                "--project",
                "WN",
                "20261212-compound-reset",
                "--title",
                "Edited",
            ],
            recorder,
        )
        == 0
    )
    patched = next(call for call in recorder.calls if call[0] == "PATCH")
    assert patched[2] == {"title": "Edited"}

    code = run(
        monkeypatch,
        ["lesson", "delete", "--project", "WN", "20261212-compound-reset"],
        recorder,
    )
    assert code == 1
    assert "pass --yes" in capsys.readouterr().err
    assert all(call[0] != "DELETE" for call in recorder.calls)

    assert (
        run(
            monkeypatch,
            [
                "lesson",
                "delete",
                "--project",
                "WN",
                "20261212-compound-reset",
                "--yes",
            ],
            recorder,
        )
        == 0
    )
    assert any(call[0] == "DELETE" for call in recorder.calls)


def test_memo_list_and_show(monkeypatch, capsys) -> None:
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("GET", "/api/v1/projects/WN/memos"): [memo()],
            (
                "GET",
                "/api/v1/projects/WN/memos/11111111-1111-4111-8111-111111111111",
            ): memo(body="- host-local note\n- open question"),
        }
    )
    assert run(monkeypatch, ["memo", "list", "--project", "WN"], recorder) == 0
    assert "Working context" in capsys.readouterr().out

    assert (
        run(
            monkeypatch,
            ["memo", "show", "--project", "WN", "11111111"],
            recorder,
        )
        == 0
    )
    printed = capsys.readouterr().out
    assert "host-local note" in printed
    assert "open question" in printed


def test_memo_add_update_and_delete(monkeypatch, tmp_path, capsys) -> None:
    body = tmp_path / "memo.md"
    body.write_text("- context\n", encoding="utf-8")
    recorder = Recorder(
        {
            ("GET", "/api/v1/projects"): {"projects": [project("Winnie", "WN")]},
            ("GET", "/api/v1/projects/WN/memos"): [memo()],
            ("POST", "/api/v1/projects/WN/memos"): memo(title="New memo"),
            ("PATCH", "/api/v1/projects/WN/memos/"): memo(title="Edited"),
            ("DELETE", "/api/v1/projects/WN/memos/"): None,
        }
    )

    assert (
        run(
            monkeypatch,
            [
                "memo",
                "add",
                "--project",
                "WN",
                "--title",
                "New memo",
                "--body-file",
                str(body),
            ],
            recorder,
        )
        == 0
    )
    created = next(call for call in recorder.calls if call[0] == "POST")
    assert created[2] == {"title": "New memo", "body": "- context\n"}

    assert (
        run(
            monkeypatch,
            ["memo", "update", "--project", "WN", "Working", "--title", "Edited"],
            recorder,
        )
        == 0
    )
    patched = next(call for call in recorder.calls if call[0] == "PATCH")
    assert patched[2] == {"title": "Edited"}

    code = run(
        monkeypatch, ["memo", "delete", "--project", "WN", "Working"], recorder
    )
    assert code == 1
    assert "pass --yes" in capsys.readouterr().err
    assert all(call[0] != "DELETE" for call in recorder.calls)

    assert (
        run(
            monkeypatch,
            ["memo", "delete", "--project", "WN", "Working", "--yes"],
            recorder,
        )
        == 0
    )
    assert any(call[0] == "DELETE" for call in recorder.calls)
