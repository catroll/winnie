"""The read-only GitPIM comparison: selection, mapping and diff."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from winnie_calendar_sync.canonical import Item
from winnie_calendar_sync.gitpim import GitPimClient, PimEvent, observe, select_items

from .conftest import write_week


def test_selection_keeps_calendar_and_marked_items_and_reports_unpaired(tmp_path: Path) -> None:
    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(
        root,
        monday,
        {
            0: [
                f"- [ ] `{monday:%m/%d}` [日程] 评审 <!-- winnie:uid=11111111-1111-4111-8111-111111111111 -->",
                f"- [ ] `{monday:%m/%d}` ![重点] 未配对的重点 <!-- winnie:uid=22222222-2222-4222-8222-222222222222 -->",
                f"- [ ] `{monday:%m/%d}` ![重点] 还没配对的重点",
                f"- [x] `{monday:%m/%d}` ![重点] 已完成的历史重点",
                f"- [ ] `{monday:%m/%d}` 普通任务",
            ]
        },
    )

    selection = select_items(
        root, since=monday - timedelta(days=1), until=monday + timedelta(days=7)
    )

    assert {item.uid for item in selection.items} == {"11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"}
    assert len(selection.unpaired) == 2
    assert any("还没配对的重点" in line for line in selection.unpaired)
    assert any("普通任务" in line for line in selection.unpaired)


def test_observation_reports_both_directions() -> None:
    item = Item(uid="11111111-1111-4111-8111-111111111111", date=date(2026, 12, 26), summary="本地标题", all_day=True)
    event = PimEvent(
        id="evt_1",
        title="GitPIM 标题",
        date=date(2026, 12, 26),
        all_day=True,
        start="",
        end="",
        timezone="Asia/Shanghai",
        body="",
        tags=("winnie-uid:11111111-1111-4111-8111-111111111111",),
        calendar="work",
    )
    other = PimEvent(
        id="evt_2",
        title="GitPIM 新建",
        date=date(2026, 12, 27),
        all_day=True,
        start="",
        end="",
        timezone="Asia/Shanghai",
        body="",
        tags=("winnie-uid:22222222-2222-4222-8222-222222222222",),
        calendar="work",
    )

    report = observe((item,), [event, other])

    assert [row["uid"] for row in report["would_update"]] == ["11111111-1111-4111-8111-111111111111"]
    assert report["would_update"][0]["fields"]["title"] == ["本地标题", "GitPIM 标题"]
    assert [row["uid"] for row in report["would_import"]] == ["22222222-2222-4222-8222-222222222222"]
    assert report["would_create"] == []


def test_pim_event_reads_all_day_and_timed_starts() -> None:
    all_day = PimEvent.from_api(
        {"id": "a", "title": "全天", "start": "2026-12-26", "end": "2026-12-27", "all_day": True}
    )
    assert all_day.date == date(2026, 12, 26)
    assert all_day.all_day is True and all_day.start == ""

    timed = PimEvent.from_api(
        {
            "id": "b",
            "title": "评审",
            "start": "2026-12-26T15:00:00+08:00",
            "end": "2026-12-26T15:30:00+08:00",
            "all_day": False,
            "tags": ["winnie-uid:u3"],
        }
    )
    assert timed.date == date(2026, 12, 26)
    assert (timed.start, timed.end) == ("15:00", "15:30")
    assert timed.uid == "u3"


class FakeGitPim:
    """The small slice of the GitPIM events API the exporter uses."""

    def __init__(self, token: str = "test-token") -> None:
        import base64
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.token = token
        self.events: dict[str, dict] = {}
        self.counter = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:
                return

            def _send(self, status: int, payload=None) -> None:
                body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _body(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(length) or b"{}")

            def _authorized(self) -> bool:
                return self.headers.get("Authorization") == f"Bearer {fake.token}"

            def do_GET(self) -> None:
                if not self._authorized():
                    self._send(401, {"error": "auth"})
                    return
                self._send(200, list(fake.events.values()))

            def do_POST(self) -> None:
                if not self._authorized():
                    self._send(401, {"error": "auth"})
                    return
                fake.counter += 1
                payload = self._body()
                payload["id"] = f"evt_{fake.counter}"
                fake.events[payload["id"]] = payload
                self._send(201, payload)

            def do_PUT(self) -> None:
                if not self._authorized():
                    self._send(401, {"error": "auth"})
                    return
                event_id = self.path.rsplit("/", 1)[-1]
                payload = self._body()
                payload["id"] = event_id
                fake.events[event_id] = payload
                self._send(200, payload)

            def do_DELETE(self) -> None:
                if not self._authorized():
                    self._send(401, {"error": "auth"})
                    return
                event_id = self.path.rsplit("/", 1)[-1]
                fake.events.pop(event_id, None)
                self._send(204)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _export_config(tmp_path: Path, fake: FakeGitPim, root: Path, **kwargs):
    from winnie_calendar_sync.gitpim import GitPimClient

    return dict(
        root=root,
        client=GitPimClient(fake.url, fake.token),
        since=date.today() - timedelta(days=7),
        until=date.today() + timedelta(days=7),
        state_path=tmp_path / "state.sqlite3",
        apply=True,
        **kwargs,
    )


def test_export_creates_updates_and_deletes(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        u1 = "11111111-1111-4111-8111-111111111111"
        u2 = "22222222-2222-4222-8222-222222222222"
        write_week(
            root,
            monday,
            {
                0: [f"- [ ] `{monday:%m/%d}` [15:00] [日程] 评审 <!-- winnie:uid={u1} -->"],
                1: [f"- [ ] `{monday + timedelta(days=1):%m/%d}` [日程] 例会 <!-- winnie:uid={u2} -->"],
            },
        )
        config = _export_config(tmp_path, fake, root)

        first = export(**config)
        assert first.ok, first.errors
        assert len(first.created) == 2
        assert len(fake.events) == 2
        assert all(any(tag.startswith("winnie-uid:") for tag in e["tags"]) for e in fake.events.values())

        second = export(**config)
        assert second.created == [] and second.updated == [] and second.deleted == []

        path = next((root / "work").rglob("*.md"))
        path.write_text(path.read_text().replace("评审", "评审（改）"), encoding="utf-8")
        third = export(**config)
        assert len(third.updated) == 1
        assert any("评审（改）" == e["title"] for e in fake.events.values())

        path.write_text(
            "\n".join(line for line in path.read_text().splitlines() if "例会" not in line),
            encoding="utf-8",
        )
        fourth = export(**config)
        assert len(fourth.deleted) == 1
        assert len(fake.events) == 1
    finally:
        fake.close()


def test_export_refuses_to_delete_everything_when_selection_is_empty(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export

    fake = FakeGitPim()
    try:
        fake.events = {
            f"evt_{n}": {
                "id": f"evt_{n}",
                "title": f"事件 {n}",
                "start": "2026-12-20",
                "end": "2026-12-21",
                "all_day": True,
                "tags": [f"winnie-uid:0000000{n}-0000-4000-8000-00000000000{n}"],
            }
            for n in range(5)
        }
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
        config = _export_config(tmp_path, fake, root)

        report = export(**config)

        assert report.held
        assert not report.ok
        assert len(fake.events) == 5
    finally:
        fake.close()


def test_export_keeps_the_priority_marker_as_metadata(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        uid = "33333333-3333-4333-8333-333333333333"
        write_week(
            root,
            monday,
            {0: [f"- [ ] `{monday:%m/%d}` ![重点] 补贴申请 <!-- winnie:uid={uid} -->"]},
        )
        report = export(**_export_config(tmp_path, fake, root))

        assert report.ok, report.errors
        event = next(iter(fake.events.values()))
        assert "winnie-priority" in event["tags"]
        assert "winnie-uid:" + uid in event["tags"]
        assert "![重点]" not in event["title"]
    finally:
        fake.close()


def test_import_adopts_an_untagged_gitpim_event(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import import_from_gitpim

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
        fake.events = {
            "evt_1": {
                "id": "evt_1",
                "title": "GitPIM 新建",
                "start": monday.isoformat(),
                "end": (monday + timedelta(days=1)).isoformat(),
                "all_day": True,
                "calendar": "work",
                "tags": [],
            }
        }
        report = import_from_gitpim(
            root=root,
            client=GitPimClient(fake.url, fake.token),
            since=monday - timedelta(days=1),
            until=monday + timedelta(days=7),
            state_path=tmp_path / "state.sqlite3",
            apply=True,
        )
        assert report.ok, report.errors
        assert len(report.adopted) == 1
        text = next((root / "work").rglob("*.md")).read_text(encoding="utf-8")
        assert "GitPIM 新建" in text and "winnie:uid=" in text
        event = fake.events["evt_1"]
        assert any(tag.startswith("winnie-uid:") for tag in event["tags"])
    finally:
        fake.close()


def test_import_applies_a_remote_edit_only_when_local_is_unchanged(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export, import_from_gitpim

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        uid = "44444444-4444-4444-8444-444444444444"
        write_week(
            root,
            monday,
            {0: [f"- [ ] `{monday:%m/%d}` [10:00] [日程] 原标题 <!-- winnie:uid={uid} -->"]},
        )
        config = _export_config(tmp_path, fake, root)
        export(**config)
        fake.events["evt_1"]["title"] = "GitPIM 改名"
        report = import_from_gitpim(
            root=root,
            client=GitPimClient(fake.url, fake.token),
            since=config["since"],
            until=config["until"],
            state_path=config["state_path"],
            apply=True,
        )
        assert report.ok, report.errors
        assert report.updated == [uid]
        assert "GitPIM 改名" in next((root / "work").rglob("*.md")).read_text(encoding="utf-8")
    finally:
        fake.close()


def test_import_holds_a_date_move(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export, import_from_gitpim

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        uid = "55555555-5555-4555-8555-555555555555"
        write_week(
            root,
            monday,
            {0: [f"- [ ] `{monday:%m/%d}` [日程] 固定日期 <!-- winnie:uid={uid} -->"]},
        )
        config = _export_config(tmp_path, fake, root)
        export(**config)
        fake.events["evt_1"]["start"] = (monday + timedelta(days=2)).isoformat()
        fake.events["evt_1"]["end"] = (monday + timedelta(days=3)).isoformat()
        report = import_from_gitpim(
            root=root,
            client=GitPimClient(fake.url, fake.token),
            since=config["since"],
            until=config["until"],
            state_path=config["state_path"],
            apply=True,
        )
        assert report.held == [uid]
        assert "固定日期" in next((root / "work").rglob("*.md")).read_text(encoding="utf-8")
    finally:
        fake.close()


def test_export_does_not_resurrect_an_event_deleted_in_gitpim(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        uid = "66666666-6666-4666-8666-666666666666"
        write_week(
            root,
            monday,
            {0: [f"- [ ] `{monday:%m/%d}` [日程] 不要复活 <!-- winnie:uid={uid} -->"]},
        )
        config = _export_config(tmp_path, fake, root)
        export(**config)
        fake.events.clear()

        report = export(**config)

        assert report.skipped >= 1
        assert not report.created
        assert fake.events == {}
        assert "不要复活" in next((root / "work").rglob("*.md")).read_text(encoding="utf-8")
    finally:
        fake.close()


def test_import_adopts_an_untagged_event_from_any_calendar(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import import_from_gitpim

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        write_week(root, monday, {0: [f"- [ ] `{monday:%m/%d}` 普通任务"]})
        fake.events = {
            "evt_personal": {
                "id": "evt_personal",
                "title": "私人事件",
                "start": monday.isoformat(),
                "end": (monday + timedelta(days=1)).isoformat(),
                "all_day": True,
                "calendar": "personal",
                "tags": [],
            }
        }
        report = import_from_gitpim(
            root=root,
            client=GitPimClient(fake.url, fake.token),
            since=monday - timedelta(days=1),
            until=monday + timedelta(days=7),
            state_path=tmp_path / "state.sqlite3",
            apply=True,
        )
        assert report.adopted
        text = next((root / "work").rglob("*.md")).read_text(encoding="utf-8")
        assert "私人事件" in text and "gitpim-personal" in text
        assert any(tag.startswith("winnie-uid:") for tag in fake.events["evt_personal"]["tags"])
    finally:
        fake.close()


def test_export_uses_the_gitpim_calendar_tag(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        uid = "77777777-7777-4777-8777-777777777777"
        write_week(
            root,
            monday,
            {0: [f"- [ ] `{monday:%m/%d}` [日程] [gitpim-family] 家庭事 <!-- winnie:uid={uid} -->"]},
        )
        report = export(**_export_config(tmp_path, fake, root))

        assert report.ok, report.errors
        assert next(iter(fake.events.values()))["calendar"] == "family"
    finally:
        fake.close()


def test_gitpim_uses_the_same_priority_title_and_tag(tmp_path: Path) -> None:
    from winnie_calendar_sync.pim_sync import export, item_from_event

    fake = FakeGitPim()
    try:
        root = tmp_path / "WLB"
        monday = date.today() - timedelta(days=date.today().weekday())
        uid = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        write_week(
            root,
            monday,
            {0: [f"- [ ] `{monday:%m/%d}` ![重点] 残联申请 <!-- winnie:uid={uid} -->"]},
        )
        report = export(**_export_config(tmp_path, fake, root))
        assert report.ok, report.errors
        event = next(iter(fake.events.values()))
        assert event["title"].startswith("【重点】")
        assert "重点" in event["tags"]

        item = item_from_event(PimEvent.from_api(event))
        assert item.priority is True
        assert item.summary == "残联申请"
    finally:
        fake.close()


def test_gitpim_selection_ignores_series_occurrences(tmp_path: Path) -> None:
    from winnie_calendar_sync.gitpim import select_items

    root = tmp_path / "WLB"
    monday = date.today() - timedelta(days=date.today().weekday())
    write_week(
        root,
        monday,
        {0: [f"- [ ] `{monday:%m/%d}` [手机] [系列实例] 系列实例行 <!-- winnie:uid=abababab-abab-4bab-8bab-abababababab -->"]},
    )
    selection = select_items(
        root, since=monday - timedelta(days=1), until=monday + timedelta(days=7)
    )
    assert selection.items == ()
