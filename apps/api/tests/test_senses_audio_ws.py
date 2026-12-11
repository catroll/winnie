"""The phone's live-audio socket, against a stub room daemon."""

from __future__ import annotations

import asyncio
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from winnie_api.main import create_app
from winnie_api.settings import SensesConfig, Settings

FRAME = b"\x01\x00" * 320


class FakeRoomd:
    def __init__(self) -> None:
        self.talk = bytearray()
        self.talked = threading.Event()
        self.live_error: str | None = None

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/audio/live":
            if self.live_error:
                return httpx.Response(409, json={"error": self.live_error})

            async def body():
                # A real call has no last frame; it ends when the phone hangs
                # up.  Ending here would make the bridge finish before the
                # uplink frame under test is read.
                while True:
                    yield FRAME
                    await asyncio.sleep(0.01)

            return httpx.Response(
                200,
                content=body(),
                headers={"content-type": "audio/L16;rate=16000;channels=1"},
            )
        if request.url.path == "/audio/talk":
            async for chunk in request.stream:
                self.talk.extend(chunk)
                self.talked.set()
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": "not found"})


@pytest.fixture
def roomd() -> FakeRoomd:
    return FakeRoomd()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        log_root="/tmp/winnie-logs",
        routes={},
        senses=SensesConfig(enabled=True, base_url="http://roomd.local:8077"),
    )


@pytest.fixture
def client(settings: Settings, roomd: FakeRoomd):
    http = httpx.AsyncClient(transport=httpx.MockTransport(roomd), timeout=5.0)
    app = create_app(settings=settings, http=http)
    with TestClient(app) as test_client:
        yield test_client


def test_listen_forwards_raw_pcm(client: TestClient, roomd: FakeRoomd) -> None:
    with client.websocket_connect("/api/v1/senses/audio/ws?mode=listen") as websocket:
        assert websocket.receive_json() == {"type": "ready", "mode": "listen"}
        assert websocket.receive_bytes() == FRAME
        assert websocket.receive_bytes() == FRAME
        assert websocket.receive_bytes() == FRAME
    assert not roomd.talk


def test_a_paused_camera_reports_the_reason_and_closes(
    client: TestClient, roomd: FakeRoomd
) -> None:
    roomd.live_error = "monitoring is off"
    with client.websocket_connect("/api/v1/senses/audio/ws?mode=listen") as websocket:
        message = websocket.receive_json()
        assert message["type"] == "error"
        assert message["message"] == "monitoring is off"


def test_an_unknown_mode_is_listen_only(client: TestClient) -> None:
    with client.websocket_connect("/api/v1/senses/audio/ws?mode=recording") as websocket:
        assert websocket.receive_json() == {"type": "ready", "mode": "listen"}
