from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio

from winnie_api.main import create_app
from winnie_api.settings import SensesConfig, Settings

JPEG = b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9"


class FakeRoomd:
    """Answers the daemon's routes and records what it was sent."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.failure: Exception | None = None
        self.clip = b"fake-mp4" * 10

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failure is not None:
            raise self.failure
        path = request.url.path
        if path == "/state":
            return httpx.Response(200, json={"camera": "running", "people": 1})
        if path == "/days":
            return httpx.Response(
                200, json={"days": [{"date": "2026-11-08", "segments": 7}]}
            )
        if path == "/segments":
            return httpx.Response(
                200,
                json={
                    "segments": [
                        {
                            "file": "segments/2026-11-08/0010.mkv",
                            "start": "2026-11-08T00:10:00",
                            "static": False,
                        }
                    ],
                    "date": request.url.params.get("date"),
                },
            )
        if path == "/release":
            return httpx.Response(200, json={"camera": "paused", "people": None})
        if path == "/resume":
            return httpx.Response(200, json={"camera": "starting", "people": None})
        if path == "/snapshot":
            return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
        if path == "/clip":
            body = self.clip
            if request.headers.get("range") == "bytes=0-7":
                return httpx.Response(
                    206,
                    stream=httpx.ByteStream(body[:8]),
                    headers={
                        "content-type": "video/mp4",
                        "content-range": f"bytes 0-7/{len(body)}",
                        "accept-ranges": "bytes",
                    },
                )
            return httpx.Response(
                200,
                stream=httpx.ByteStream(body),
                headers={"content-type": "video/mp4", "accept-ranges": "bytes"},
            )
        if path == "/clip-missing":
            return httpx.Response(404, json={"error": "no such clip"})
        return httpx.Response(404, json={"error": "not found"})


@pytest.fixture
def fake_roomd() -> FakeRoomd:
    return FakeRoomd()


@pytest.fixture
def senses_settings() -> Settings:
    return Settings(
        log_root="/tmp/winnie-logs",
        routes={},
        senses=SensesConfig(enabled=True, base_url="http://roomd.local:8077"),
    )


@pytest_asyncio.fixture
async def senses_client(
    senses_settings: Settings, fake_roomd: FakeRoomd
) -> AsyncIterator[httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake_roomd), timeout=5.0)
    app = create_app(settings=senses_settings, http=http)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    await http.aclose()


async def test_status_is_the_state_plus_ok(senses_client: httpx.AsyncClient) -> None:
    response = await senses_client.get("/api/v1/senses/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["people"] == 1


async def test_days_and_segments_are_proxied(senses_client: httpx.AsyncClient) -> None:
    days = await senses_client.get("/api/v1/senses/days")
    assert days.json()["days"][0]["date"] == "2026-11-08"

    segments = await senses_client.get("/api/v1/senses/segments", params={"date": "2026-11-08"})
    assert segments.status_code == 200
    assert segments.json()["date"] == "2026-11-08"


async def test_snapshot_is_the_daemons_jpeg(senses_client: httpx.AsyncClient) -> None:
    response = await senses_client.get("/api/v1/senses/snapshot")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == JPEG
    assert response.headers["cache-control"] == "no-store"


async def test_clip_is_streamed(senses_client: httpx.AsyncClient) -> None:
    response = await senses_client.get(
        "/api/v1/senses/clip",
        params={"date": "2026-11-08", "name": "0010.mkv"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.content == b"fake-mp4" * 10


async def test_range_is_forwarded_and_relayed(
    senses_client: httpx.AsyncClient, fake_roomd: FakeRoomd
) -> None:
    response = await senses_client.get(
        "/api/v1/senses/clip",
        params={"date": "2026-11-08", "name": "0010.mkv"},
        headers={"Range": "bytes=0-7"},
    )
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 0-7/80"
    assert response.content == b"fake-mp4"
    clip_request = [r for r in fake_roomd.requests if r.url.path == "/clip"][-1]
    assert clip_request.headers["range"] == "bytes=0-7"


async def test_pause_releases_the_camera(
    senses_client: httpx.AsyncClient, fake_roomd: FakeRoomd
) -> None:
    response = await senses_client.post("/api/v1/senses/pause")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["camera"] == "paused"
    release = [r for r in fake_roomd.requests if r.url.path == "/release"]
    assert len(release) == 1
    assert release[0].method == "POST"
    # No timeout: turning monitoring off must not resume on its own.
    assert release[0].url.params.get("seconds") is None


async def test_resume_takes_the_camera_back(senses_client: httpx.AsyncClient) -> None:
    response = await senses_client.post("/api/v1/senses/resume")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["camera"] == "starting"


async def test_daemon_down_becomes_503(
    senses_client: httpx.AsyncClient, fake_roomd: FakeRoomd
) -> None:
    fake_roomd.failure = httpx.ConnectError("connection refused")
    response = await senses_client.get("/api/v1/senses/status")
    assert response.status_code == 503
    assert "not reachable" in response.json()["detail"]


async def test_missing_clip_is_a_404_with_the_daemons_detail(
    senses_settings: Settings,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/clip":
            return httpx.Response(404, json={"error": "no such clip"})
        return httpx.Response(200, json={})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0)
    app = create_app(settings=senses_settings, http=http)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/v1/senses/clip", params={"date": "2026-11-08", "name": "0010.mkv"}
            )
    await http.aclose()
    assert response.status_code == 404
    assert response.json()["detail"] == "no such clip"


async def test_disabled_senses_is_not_mounted() -> None:
    settings = Settings(
        log_root="/tmp/winnie-logs",
        routes={},
        senses=SensesConfig(enabled=False),
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    app = create_app(settings=settings, http=http)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/senses/status")
            assert response.status_code == 404
    await http.aclose()
