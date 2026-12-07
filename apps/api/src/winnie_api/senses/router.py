"""Console- and phone-facing proxy to the room camera daemon.

The same shape as the document index: one origin, one session, and the daemon
stays on loopback where it can be the only process holding the camera.

Video is the one thing that must not be buffered into memory.  A clip is
streamed from the daemon, and a ``Range`` request is passed through unchanged —
a phone player seeks by asking for byte ranges, and answering with the whole
file makes the seek a download.
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from winnie_core.auth.dependencies import get_principal

router = APIRouter(
    prefix="/senses",
    tags=["senses"],
    dependencies=[Depends(get_principal)],
)

# Only these travel back; the rest of the daemon's headers are its own.
_RELAYED_HEADERS = (
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "cache-control",
)


def _client(request: Request) -> httpx.AsyncClient:
    client = getattr(request.app.state, "http", None)
    if client is None:
        raise HTTPException(status_code=503, detail="http client is not available")
    return client


def _base(request: Request) -> str:
    base = getattr(request.app.state, "senses_base_url", "")
    if not base:
        raise HTTPException(status_code=503, detail="the room camera is disabled")
    return base.rstrip("/")


def _timeout(request: Request) -> httpx.Timeout:
    configured = getattr(request.app.state, "senses_timeout", 30.0)
    return httpx.Timeout(configured, connect=5.0)


async def _get_json(
    request: Request, path: str, params: dict[str, Any] | None = None
) -> Any:
    try:
        response = await _client(request).get(
            _base(request) + path, params=params, timeout=_timeout(request)
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"the room camera is not reachable at {_base(request)}: {exc}",
        ) from exc

    if response.status_code >= 400:
        detail = "room camera request failed"
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            detail = str(body.get("error") or body.get("detail") or detail)
        raise HTTPException(status_code=response.status_code, detail=detail)
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="room camera returned invalid JSON") from exc


async def _post_json(request: Request, path: str) -> Any:
    try:
        response = await _client(request).post(
            _base(request) + path, timeout=_timeout(request)
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"the room camera is not reachable at {_base(request)}: {exc}",
        ) from exc

    if response.status_code >= 400:
        detail = "room camera request failed"
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            detail = str(body.get("error") or body.get("detail") or detail)
        raise HTTPException(status_code=response.status_code, detail=detail)
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="room camera returned invalid JSON") from exc


@router.get("/status")
async def senses_status(request: Request) -> dict[str, Any]:
    """The daemon's state, plus the one flag a client needs to show a palette."""
    state = await _get_json(request, "/state")
    camera = state.get("camera")
    return {"ok": camera in {"running", "paused"}, **state}


@router.post("/pause")
async def senses_pause(request: Request) -> dict[str, Any]:
    """Turn monitoring off: release the camera and record nothing until resume.

    This is the privacy switch, so it is deliberately a plain on/off: the
    daemon keeps its own short release window for ad-hoc viewers, while this
    route has no timeout and never resumes on its own.
    """
    state = await _post_json(request, "/release")
    return {"ok": state.get("camera") in {"running", "paused"}, **state}


@router.post("/resume")
async def senses_resume(request: Request) -> dict[str, Any]:
    """Turn monitoring back on and take the camera again."""
    state = await _post_json(request, "/resume")
    return {"ok": True, **state}


@router.post("/audio")
async def senses_audio(request: Request, on: bool = True) -> dict[str, Any]:
    """Turn continuous microphone recording on or off.

    Independent of monitoring: a camera can be off while the room is still
    listened to, and audio can be off while the camera records.  The choice is
    persisted by the daemon, so it survives a restart.
    """
    state = await _post_json(request, f"/audio?on={1 if on else 0}")
    return {"ok": True, **state}


@router.get("/days")
async def senses_days(request: Request) -> dict[str, Any]:
    return await _get_json(request, "/days")


@router.get("/segments")
async def senses_segments(
    request: Request, date: str | None = None, limit: int = 50
) -> dict[str, Any]:
    params: dict[str, Any] = {"limit": limit}
    if date:
        params["date"] = date
    return await _get_json(request, "/segments", params)


@router.get("/snapshot")
async def senses_snapshot(request: Request) -> Response:
    try:
        response = await _client(request).get(
            _base(request) + "/snapshot", timeout=_timeout(request)
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"the room camera is not reachable at {_base(request)}: {exc}",
        ) from exc
    if response.status_code == 503:
        raise HTTPException(status_code=503, detail="the camera has no frame yet")
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail="snapshot failed")
    return Response(
        content=response.content,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/clip")
async def senses_clip(request: Request, date: str, name: str) -> StreamingResponse:
    """One stored minute as MP4, streamed; a Range header is honoured."""
    url = _base(request) + "/clip"
    headers: dict[str, str] = {}
    requested_range = request.headers.get("range")
    if requested_range:
        headers["range"] = requested_range

    client = _client(request)
    upstream = client.build_request(
        "GET", url, params={"date": date, "name": name}, headers=headers,
        timeout=_timeout(request),
    )
    try:
        response = await client.send(upstream, stream=True)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"the room camera is not reachable at {_base(request)}: {exc}",
        ) from exc

    if response.status_code >= 400:
        detail = "clip request failed"
        try:
            body = response.json()
            if isinstance(body, dict):
                detail = str(body.get("error") or body.get("detail") or detail)
        except ValueError:
            pass
        await response.aclose()
        raise HTTPException(status_code=response.status_code, detail=detail)

    relayed = {name: response.headers[name] for name in _RELAYED_HEADERS if name in response.headers}
    relayed.setdefault("content-type", "video/mp4")

    async def body():
        try:
            async for chunk in response.aiter_raw():
                yield chunk
        finally:
            await response.aclose()

    return StreamingResponse(
        body(), status_code=response.status_code, headers=relayed
    )
