"""Fixtures: a week tree and a small in-process CalDAV server."""

from __future__ import annotations

import base64
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

USER = "winnie"
PASSWORD = "test-password"
COLLECTION = "/winnie/wlb/"


def week_text(monday: date, items: dict[int, list[str]]) -> str:
    lines = [f"# 周安排 {monday:%d} - {monday + timedelta(days=6):%d}", "", "## 工作事项", ""]
    for offset in range(7):
        day = monday + timedelta(days=offset)
        lines.extend([f"### {day:%m/%d} 周{'一二三四五六日'[day.weekday()]}", ""])
        for item in items.get(offset, []):
            lines.append(item)
        lines.append("")
    return "\n".join(lines)


def write_week(root: Path, monday: date, items: dict[int, list[str]]) -> Path:
    directory = root / "work" / f"{monday:%Y}" / f"Q{(monday.month + 2) // 3}" / f"{monday:%m}"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{monday:%Y%m}-{monday:%d}-{monday + timedelta(days=6):%d}.md"
    path.write_text(week_text(monday, items), encoding="utf-8")
    return path


class FakeCalDAV:
    def __init__(self) -> None:
        self.items: dict[str, tuple[bytes, str]] = {}
        self.counter = 0
        self.requests: list[tuple[str, str]] = []
        self.put_headers: list[dict[str, str]] = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def put(self, uid: str, payload: bytes, etag: str | None = None) -> str:
        self.counter += 1
        value = etag or f"e{self.counter}"
        self.items[f"{COLLECTION}{uid}.ics"] = (payload, value)
        return value

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:
                return

            def _authorized(self) -> bool:
                expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
                return self.headers.get("Authorization") == expected

            def _send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _path(self) -> str:
                return unquote(urlsplit(self.path).path)

            def _read(self) -> bytes:
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def do_PROPFIND(self) -> None:
                fake.requests.append(("PROPFIND", self._path()))
                if not self._authorized():
                    self._send(401)
                    return
                self._read()
                path = self._path()
                if path != COLLECTION:
                    self._send(404)
                    return
                responses = [
                    '<d:response><d:href>%s</d:href><d:propstat><d:prop><d:resourcetype>'
                    "<d:collection/><c:calendar/></d:resourcetype></d:prop>"
                    "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>" % COLLECTION
                ]
                if self.headers.get("Depth") == "1":
                    for href, (_, etag) in fake.items.items():
                        responses.append(
                            f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>"
                            f"<d:getetag>\"{etag}\"</d:getetag><d:resourcetype/>"
                            f"</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
                        )
                body = (
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                    + "".join(responses)
                    + "</d:multistatus>"
                ).encode()
                self._send(207, body, {"Content-Type": "application/xml"})

            def do_MKCALENDAR(self) -> None:
                fake.requests.append(("MKCALENDAR", self._path()))
                self._read()
                self._send(201 if self._authorized() else 401)

            def do_GET(self) -> None:
                fake.requests.append(("GET", self._path()))
                if not self._authorized():
                    self._send(401)
                    return
                entry = fake.items.get(self._path())
                if entry is None:
                    self._send(404)
                    return
                body, etag = entry
                self._send(200, body, {"Content-Type": "text/calendar", "ETag": f'"{etag}"'})

            def do_PUT(self) -> None:
                fake.requests.append(("PUT", self._path()))
                if not self._authorized():
                    self._send(401)
                    return
                fake.put_headers.append(dict(self.headers))
                body = self._read()
                path = self._path()
                current = fake.items.get(path)
                if self.headers.get("If-None-Match") == "*" and current:
                    self._send(412)
                    return
                if self.headers.get("If-Match") and current:
                    # Compare the wire form exactly, like a real CalDAV server:
                    # stripping quotes here hid a doubly-quoted If-Match.
                    expected = f'"{current[1]}"'
                    if self.headers["If-Match"] != expected:
                        self._send(412)
                        return
                fake.counter += 1
                etag = f"e{fake.counter}"
                fake.items[path] = (body, etag)
                self._send(201 if current is None else 204, headers={"ETag": f'"{etag}"'})

            def do_DELETE(self) -> None:
                fake.requests.append(("DELETE", self._path()))
                if not self._authorized():
                    self._send(401)
                    return
                path = self._path()
                current = fake.items.get(path)
                if current is None:
                    self._send(404)
                    return
                if self.headers.get("If-Match"):
                    expected = f'"{current[1]}"'
                    if self.headers["If-Match"] != expected:
                        self._send(412)
                        return
                del fake.items[path]
                self._send(204)

        return Handler


@pytest.fixture
def calendar() -> FakeCalDAV:
    fake = FakeCalDAV()
    yield fake
    fake.close()


@pytest.fixture
def schedule(tmp_path: Path) -> Path:
    root = tmp_path / "WLB"
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    write_week(
        root,
        monday,
        {
            0: ["- [ ] `%s` [09:30~10:30] [日程] 周会" % f"{monday:%m/%d}"],
            1: [
                "- [ ] `%s` 普通任务" % f"{monday + timedelta(days=1):%m/%d}",
                "- [ ] `%s` [14:00] [日程] 评审" % f"{monday + timedelta(days=1):%m/%d}",
            ],
        },
    )
    return root
