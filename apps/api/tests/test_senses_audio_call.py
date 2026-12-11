"""A real call through the API, against a socket-level fake room daemon.

The ASGI in-process transport buffers a streaming request body, so it cannot
show whether a talk frame reaches the daemon while the call is still open.
This test uses a real uvicorn port and a real HTTP daemon, which is the same
path the phone takes.
"""

from __future__ import annotations

import contextlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import uvicorn
from websockets.sync.client import connect

from winnie_api.main import create_app
from winnie_api.settings import SensesConfig, Settings

FRAME = b"\x01\x00" * 320
SPOKEN = b"\x02\x03" * 320


class FakeRoomd(BaseHTTPRequestHandler):
    """Streams PCM down and records PCM up, with no framework in between."""

    protocol_version = "HTTP/1.0"
    stop = threading.Event()
    spoken = bytearray()
    talked = threading.Event()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/audio/live":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/L16;rate=16000;channels=1")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            while not self.stop.is_set():
                self.wfile.write(FRAME)
                self.wfile.flush()
                time.sleep(0.01)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/audio/talk":
            self.send_error(404)
            return
        try:
            for chunk in self._body():
                self.spoken.extend(chunk)
                self.talked.set()
        except (BrokenPipeError, ConnectionResetError):
            return
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(body)

    def _body(self):
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            while True:
                line = self.rfile.readline(65536)
                if not line:
                    return
                size = int(line.strip().split(b";", 1)[0], 16)
                if size == 0:
                    self.rfile.readline(65536)
                    return
                data = self.rfile.read(size)
                self.rfile.read(2)
                yield data
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        while length > 0:
            data = self.rfile.read(min(length, 65536))
            if not data:
                return
            length -= len(data)
            yield data


def _start_api(base_url: str) -> tuple[uvicorn.Server, int]:
    settings = Settings(
        log_root="/tmp/winnie-logs",
        routes={},
        senses=SensesConfig(enabled=True, base_url=base_url),
    )
    config = uvicorn.Config(
        create_app(settings=settings),
        host="127.0.0.1",
        port=0,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.01)
    assert server.started, "uvicorn did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, port


def test_a_call_streams_both_directions_over_real_sockets() -> None:
    FakeRoomd.stop.clear()
    FakeRoomd.spoken.clear()
    FakeRoomd.talked.clear()
    daemon = ThreadingHTTPServer(("127.0.0.1", 0), FakeRoomd)
    daemon_thread = threading.Thread(target=daemon.serve_forever, daemon=True)
    daemon_thread.start()
    daemon_port = daemon.server_address[1]

    api, api_port = _start_api(f"http://127.0.0.1:{daemon_port}")
    try:
        with connect(
            f"ws://127.0.0.1:{api_port}/api/v1/senses/audio/ws?mode=call",
            open_timeout=5,
        ) as websocket:
            assert websocket.recv(timeout=5) == '{"type":"ready","mode":"call"}'
            # The downlink arrives before the phone says anything.
            assert isinstance(websocket.recv(timeout=5), bytes)

            websocket.send(SPOKEN)
            assert FakeRoomd.talked.wait(timeout=5), "the talk frame never reached the daemon"
            assert bytes(FakeRoomd.spoken) == SPOKEN
    finally:
        FakeRoomd.stop.set()
        api.should_exit = True
        daemon.shutdown()
        daemon.server_close()
        daemon_thread.join(timeout=5)
