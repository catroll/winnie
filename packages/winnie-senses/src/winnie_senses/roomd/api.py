"""Loopback HTTP API for the room daemon.

Small on purpose: the daemon is the only process allowed to touch the camera,
so everything else — snapshot, state, segments, clips, release — goes through
here.  The API server in ``apps/api`` proxies these routes to the console and
the Android client, which is why nothing here needs its own login: it is bound
to 127.0.0.1 and only reachable from the same host.
"""

from __future__ import annotations

import json
import re
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import clips
from .audio import LIVE_RATE
from .service import AudioBusy, AudioUnavailable, RoomService

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SEGMENT = re.compile(r"^\d{4}(-\d+)?\.mkv$")
# A live view may be a few seconds old; a frame from before the camera went
# quiet is not a live view, and showing it is how an outage looks like a
# frozen picture with a "running" badge next to it.
_LIVE_FRAME_MAX_AGE = 5.0


class _Handler(BaseHTTPRequestHandler):
    service: RoomService  # set by `make_server`
    server_version = "winnie-roomd/0.2"

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - stdlib name
        return  # per-request noise belongs in the access log, not the daemon log

    # ---- helpers -------------------------------------------------------

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self) -> None:
        self._json({"error": "not found", "path": self.path}, status=404)

    def _snapshot(self) -> None:
        jpeg = self.service.snapshot(max_age=_LIVE_FRAME_MAX_AGE)
        if jpeg is None:
            self._json({"error": "no frame yet"}, status=503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(jpeg)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(jpeg)

    def _clip(self, day: str, name: str, *, body: bool = True) -> None:
        root = self.service.cfg.out_dir
        if not _DAY.match(day) or not _SEGMENT.match(name):
            self._json({"error": "clip needs a date (YYYY-MM-DD) and a name"}, status=400)
            return
        source = root / "segments" / day / name
        if not source.is_file():
            self._json({"error": "no such clip", "date": day, "name": name}, status=404)
            return
        try:
            mp4 = clips.remux(source, root, start=self.service.segment_start(day, name))
        except Exception as exc:  # a broken minute must not take the daemon down
            self._json({"error": f"cannot remux clip: {exc}"}, status=500)
            return
        self._file(mp4, "video/mp4", body=body)

    def _file(self, path: Path, content_type: str, *, body: bool = True) -> None:
        """Serve a file with Range support, which phone players require."""
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        spec = self.headers.get("Range", "")
        if spec.startswith("bytes=") and size > 0:
            first = spec[6:].split(",", 1)[0].strip()
            left, _, right = first.partition("-")
            try:
                if left:
                    start = int(left)
                    end = int(right) if right else size - 1
                elif right:  # suffix range: the last N bytes
                    start = max(0, size - int(right))
                    end = size - 1
            except ValueError:
                start, end = 0, size - 1
            start = max(0, start)
            end = min(size - 1, end)
            status = 206 if start <= end else 416

        if status == 416:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "private, max-age=600")
        self.end_headers()
        if not body:
            return
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            return  # the viewer closed the player mid-clip; not an error here

    def _live_audio(self) -> None:
        """Stream microphone PCM until the listener goes away.

        A call is not a request/response pair: the phone keeps this response
        open and reads 20 ms frames, so the body is chunked and flushed per
        read.  The process is closed in `finally` even when the phone vanishes
        without a FIN the kernel notices.
        """
        try:
            link = self.service.open_live_audio()
        except AudioUnavailable as exc:
            self._json({"error": str(exc)}, status=409)
            return
        except AudioBusy as exc:
            self._json({"error": str(exc)}, status=429)
            return

        self.send_response(200)
        self.send_header(
            "Content-Type",
            f"audio/L16;rate={LIVE_RATE};channels=1",
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                data = link.read(4096)
                if not data:
                    break
                # HTTP/1.0 close-delimited streaming: no length is known, so
                # the body ends when the socket closes.  This keeps the old
                # HTTP/1.0 daemon contract that the rest of the routes use, and
                # still lets a phone read 20 ms frames as they arrive.
                self.wfile.write(data)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.service.close_audio_link(link)

    def _talk_audio(self) -> None:
        """Play phone PCM into the camera speaker until the phone hangs up."""
        try:
            link = self.service.open_talk_audio()
        except AudioUnavailable as exc:
            self._json({"error": str(exc)}, status=409)
            return
        except AudioBusy as exc:
            self._json({"error": str(exc)}, status=429)
            return

        received = 0
        error: str | None = None
        try:
            for chunk in self._request_chunks():
                if not chunk:
                    continue
                link.write(chunk)
                received += len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (RuntimeError, ValueError) as exc:
            error = str(exc)
        finally:
            self.service.close_audio_link(link)

        with suppress(OSError):
            if error is not None:
                self._json({"error": error}, status=502)
            else:
                self._json({"ok": True, "bytes": received})

    def _request_chunks(self):
        """Yield the request body, whether it is chunked or length-delimited."""
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            yield from _iter_chunked(self.rfile)
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        while length > 0:
            data = self.rfile.read(min(length, 65536))
            if not data:
                return
            length -= len(data)
            yield data

    # ---- routes --------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        url = urlparse(self.path)
        params = parse_qs(url.query)
        if url.path == "/health":
            camera = self.service.state().get("camera")
            self._json({"ok": camera in {"running", "paused"}, "camera": camera})
        elif url.path == "/state":
            self._json(self.service.state())
        elif url.path == "/days":
            self._json({"days": self.service.days()})
        elif url.path == "/segments":
            limit = _int_param(url.query, "limit", 50, maximum=2000)
            day = (params.get("date") or [""])[0]
            if day and not _DAY.match(day):
                self._json({"error": "date must be YYYY-MM-DD"}, status=400)
                return
            self._json({"segments": self.service.segments(limit, day or None)})
        elif url.path == "/clip":
            self._clip((params.get("date") or [""])[0], (params.get("name") or [""])[0])
        elif url.path == "/snapshot":
            self._snapshot()
        elif url.path == "/audio/live":
            self._live_audio()
        elif url.path == "/audio":
            self._json(
                {
                    "service": "winnie-roomd",
                    "audio": self.service.state().get("audio"),
                }
            )
        elif url.path == "/":
            self._json(
                {
                    "service": "winnie-roomd",
                    "routes": [
                        "/health",
                        "/state",
                        "/snapshot",
                        "/days",
                        "/segments",
                        "/clip",
                        "/audio/live",
                        "/audio/talk",
                        "/audio",
                    ],
                }
            )
        else:
            self._not_found()

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib name
        url = urlparse(self.path)
        params = parse_qs(url.query)
        if url.path == "/clip":
            self._clip(
                (params.get("date") or [""])[0],
                (params.get("name") or [""])[0],
                body=False,
            )
        elif url.path == "/snapshot":
            jpeg = self.service.snapshot(max_age=_LIVE_FRAME_MAX_AGE)
            self.send_response(200 if jpeg else 503)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpeg) if jpeg else 0))
            self.end_headers()
        else:
            self._not_found()

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        url = urlparse(self.path)
        if url.path == "/release":
            seconds = _float_param(url.query, "seconds")
            self._json(self.service.release(seconds))
        elif url.path == "/resume":
            self._json(self.service.resume())
        elif url.path == "/audio":
            on = _bool_param(url.query, "on")
            if on is None:
                self._json({"error": "audio needs on=0 or on=1"}, status=400)
                return
            self._json(self.service.set_audio(on))
        elif url.path == "/audio/talk":
            self._talk_audio()
        else:
            self._not_found()


def _iter_chunked(reader):
    """Decode an HTTP/1.1 chunked request body.

    `BaseHTTPRequestHandler` leaves chunk framing in `rfile`; the phone's
    streaming request body is chunked because its length is unknown until the
    call ends.  Trailer headers are read and discarded.
    """
    while True:
        line = reader.readline(65536)
        if not line:
            return
        line = line.strip()
        if not line:
            continue
        try:
            size = int(line.split(b";", 1)[0], 16)
        except ValueError as exc:
            raise ValueError("invalid chunk size") from exc
        if size == 0:
            # The last chunk is followed by optional trailers and a blank line.
            while True:
                trailer = reader.readline(65536)
                if trailer in (b"", b"\r\n", b"\n"):
                    return
        remaining = size
        while remaining > 0:
            data = reader.read(min(remaining, 65536))
            if not data:
                raise ValueError("truncated chunk")
            remaining -= len(data)
            yield data
        reader.read(2)  # the CRLF after each chunk


def _float_param(query: str, name: str) -> float | None:
    values = parse_qs(query).get(name)
    if not values:
        return None
    try:
        return float(values[0])
    except ValueError:
        return None


def _bool_param(query: str, name: str) -> bool | None:
    values = parse_qs(query).get(name)
    if not values:
        return None
    return values[0].strip().lower() in {"1", "true", "on", "yes"}


def _int_param(query: str, name: str, default: int, maximum: int) -> int:
    values = parse_qs(query).get(name)
    if not values:
        return default
    try:
        return max(1, min(maximum, int(values[0])))
    except ValueError:
        return default


def make_server(service: RoomService, bind: str, port: int) -> ThreadingHTTPServer:
    handler = type("RoomHandler", (_Handler,), {"service": service})
    return ThreadingHTTPServer((bind, port), handler)
