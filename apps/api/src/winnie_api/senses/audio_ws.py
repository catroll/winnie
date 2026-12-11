"""Live room audio, bridged between a phone and the room daemon.

The daemon speaks two plain HTTP/1.0 streams: one endless PCM response from the
camera microphone, and one PCM request that it plays on the camera speaker.
Neither survives a reverse proxy well as a bare HTTP request, and a call needs
both directions at once, so this module terminates one WebSocket and keeps the
two daemon streams behind it.

The protocol is deliberately tiny:

* server -> phone: binary 16 kHz mono s16le frames, plus JSON status;
* phone -> server: binary microphone frames, sent only while the talk button is
  held.  Silence is not uploaded; an idle uplink is an idle stream.

The route is separate from `router.py` because that router carries a
request-shaped auth dependency.  A WebSocket authenticates from the same bearer
header (or ``?token=`` for a browser) and then owns its own lifecycle.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import suppress

import httpx
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter(prefix="/senses", tags=["senses"])

# A 20 ms frame is 640 bytes.  The queue holds about four seconds: if the phone
# stops reading, dropping old room audio is better than playing a growing
# backlog that no longer describes the room.
_QUEUE_FRAMES = 200
_MAX_FRAME_BYTES = 1024 * 1024


class AudioDaemonError(RuntimeError):
    """The daemon refused or lost one side of the bridge."""


async def _websocket_user_id(websocket: WebSocket) -> str | None:
    """The session's user, from the bearer header or ``?token=``.

    Browsers cannot set headers on a WebSocket handshake; the Android client
    uses the header.  A deployment without an auth service is the single-user
    local case, the same fallback the meeting stream uses.
    """
    app = websocket.scope["app"]
    service = getattr(app.state, "auth_service", None)
    if service is None:
        return str(getattr(app.state, "default_user_id", "local") or "local")

    authorization = websocket.headers.get("authorization", "")
    scheme, _, header_token = authorization.partition(" ")
    token = header_token.strip() if scheme.lower() == "bearer" else ""
    if not token:
        token = websocket.query_params.get("token", "").strip()
    if not token:
        return None
    user = await service.authenticate(token)
    return str(user.id) if user is not None else None


async def _response_detail(response: httpx.Response) -> str:
    """Read a streaming error body once, then name the reason."""
    raw = await response.aread()
    with suppress(ValueError):
        payload = json.loads(raw)
        if isinstance(payload, dict):
            detail = payload.get("error") or payload.get("detail")
            if detail:
                return str(detail)
    text = raw.decode("utf-8", "replace").strip()
    return text[:300] or "audio request failed"


async def _open_downlink(client: httpx.AsyncClient, base: str) -> httpx.Response:
    request = client.build_request("GET", base + "/audio/live", timeout=None)
    response = await client.send(request, stream=True)
    if response.status_code >= 400:
        detail = await _response_detail(response)
        await response.aclose()
        raise AudioDaemonError(detail)
    return response


async def _bridge(
    websocket: WebSocket,
    client: httpx.AsyncClient,
    base: str,
    mode: str,
) -> None:
    downlink = await _open_downlink(client, base)
    await websocket.send_json({"type": "ready", "mode": mode})

    stop = asyncio.Event()
    errors: list[str] = []
    tasks: list[asyncio.Task[None]] = []

    async def forward_audio() -> None:
        try:
            async for chunk in downlink.aiter_raw():
                if stop.is_set():
                    break
                if chunk:
                    await websocket.send_bytes(chunk)
        except (WebSocketDisconnect, RuntimeError):
            pass
        except Exception as exc:  # a dead daemon must become one visible error
            errors.append(str(exc))
        finally:
            stop.set()

    tasks.append(asyncio.create_task(forward_audio()))

    if mode == "call":
        queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=_QUEUE_FRAMES)

        async def upload_body() -> AsyncIterator[bytes]:
            while True:
                chunk = await queue.get()
                if chunk is None:
                    return
                yield chunk

        async def forward_talk() -> None:
            try:
                request = client.build_request(
                    "POST",
                    base + "/audio/talk",
                    content=upload_body(),
                    headers={"content-type": "application/octet-stream"},
                    timeout=None,
                )
                response = await client.send(request, stream=True)
                if response.status_code >= 400:
                    errors.append(await _response_detail(response))
                    stop.set()
                else:
                    await response.aread()
            except (WebSocketDisconnect, RuntimeError):
                pass
            except Exception as exc:
                errors.append(str(exc))
                stop.set()

        tasks.append(asyncio.create_task(forward_talk()))

        async def receive_talk() -> None:
            try:
                while not stop.is_set():
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    data = message.get("bytes")
                    if data:
                        if len(data) > _MAX_FRAME_BYTES:
                            continue
                        if queue.full():
                            with suppress(asyncio.QueueEmpty):
                                queue.get_nowait()
                        await queue.put(data)
                        continue
                    text = message.get("text")
                    if text:
                        with suppress(json.JSONDecodeError):
                            if json.loads(text).get("type") == "stop":
                                return
            except WebSocketDisconnect:
                return
            finally:
                # Ending the request body is what tells `pacat` the call is
                # over; cancelling the task alone could leave the pipe open.
                with suppress(asyncio.QueueFull):
                    queue.put_nowait(None)

        tasks.append(asyncio.create_task(receive_talk()))
    else:

        async def receive_until_close() -> None:
            try:
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
            except WebSocketDisconnect:
                return

        tasks.append(asyncio.create_task(receive_until_close()))

    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stop.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await downlink.aclose()

    if errors:
        raise AudioDaemonError(errors[0])


@router.websocket("/audio/ws")
async def senses_audio(websocket: WebSocket) -> None:
    """One live listener, or one call, for the lifetime of this socket."""
    app = websocket.scope["app"]
    base = str(getattr(app.state, "senses_base_url", "") or "").rstrip("/")
    if not base:
        await websocket.close(code=1013, reason="the room camera is disabled")
        return

    user_id = await _websocket_user_id(websocket)
    if user_id is None:
        await websocket.close(code=4401, reason="invalid or expired session")
        return

    client = getattr(app.state, "http", None)
    if client is None:
        await websocket.close(code=1013, reason="the room camera is not reachable")
        return

    mode = websocket.query_params.get("mode", "listen")
    if mode not in {"listen", "call"}:
        mode = "listen"

    await websocket.accept()
    try:
        await _bridge(websocket, client, base, mode)
    except AudioDaemonError as exc:
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.send_json({"type": "error", "message": str(exc)})
        with suppress(RuntimeError):
            await websocket.close(code=1011, reason="audio stream failed")
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.send_json({"type": "error", "message": str(exc)})
        with suppress(RuntimeError):
            await websocket.close(code=1011, reason="audio stream failed")
    finally:
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close()
