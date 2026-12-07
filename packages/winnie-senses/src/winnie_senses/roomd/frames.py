"""Read the camera as MJPEG and split the byte stream into JPEG frames.

The UVC device is exclusive: exactly one process may hold it.  This module is
that process's half — ffmpeg opens the device once and copies the already
compressed MJPEG frames to stdout, so no decoding happens here.  Decoding is
only needed for the frames the change detector actually looks at.
"""

from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from typing import BinaryIO

SOI = b"\xff\xd8"
EOI = b"\xff\xd9"

# A device that has produced no frame for this long is treated as gone, even
# though its ffmpeg process may still be alive: UVC cameras can stall after a
# bus error and never wake up, and a `read()` on the pipe would then block for
# hours while the daemon reports `camera: running`.
DEFAULT_FRAME_TIMEOUT = 10.0


class CaptureStalled(RuntimeError):
    """The process is alive but the device stopped delivering frames."""


class MjpegSplitter:
    """Incremental splitter for a concatenated MJPEG byte stream."""

    def __init__(self, max_buffer: int = 8 * 1024 * 1024) -> None:
        self._buf = bytearray()
        self._max_buffer = max_buffer

    def feed(self, data: bytes) -> list[bytes]:
        """Append a chunk and return every complete JPEG it completed."""
        self._buf.extend(data)
        frames: list[bytes] = []
        while True:
            start = self._buf.find(SOI)
            if start < 0:
                # A start marker can straddle the chunk boundary: keep one 0xFF.
                if self._buf[-1:] == b"\xff":
                    del self._buf[:-1]
                else:
                    self._buf.clear()
                break
            if start:
                del self._buf[:start]
            end = self._buf.find(EOI, 2)
            if end < 0:
                break
            frames.append(bytes(self._buf[: end + 2]))
            del self._buf[: end + 2]
        if len(self._buf) > self._max_buffer:
            # A corrupt stream must not grow without bound; resynchronise.
            self._buf.clear()
        return frames


def _copy_chunks(
    stream: BinaryIO,
    sink: queue.Queue[bytes | None],
    cancelled: threading.Event,
) -> None:
    """Drain a pipe into a queue so the consumer can wait with a timeout.

    `read()` on a pipe blocks until the writer produces bytes or closes, so the
    thread is abandoned by the consumer rather than joined: `cancelled` stops it
    from touching a stream that has been closed underneath it, and `stop()`
    closes that stream to wake the read up.
    """
    while not cancelled.is_set():
        try:
            chunk = stream.read(65536)
        except (OSError, ValueError):
            break
        if not chunk:
            break
        sink.put(chunk)
    sink.put(None)


def capture_command(device: str, width: int, height: int) -> list[str]:
    """ffmpeg command that copies MJPEG frames from the V4L2 device to stdout."""
    return [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-fflags",
        "nobuffer",
        "-f",
        "v4l2",
        "-input_format",
        "mjpeg",
        "-video_size",
        f"{width}x{height}",
        "-i",
        device,
        "-c",
        "copy",
        "-f",
        "mjpeg",
        "-",
    ]


def jpeg_size(jpeg: bytes) -> tuple[int, int] | None:
    """(width, height) from a JPEG's header, without decoding the pixels.

    Used to ask the device what it actually delivered: ffmpeg's `-video_size`
    is a request, and the V4L2 driver answers with the mode it likes best.
    """
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(jpeg)) as image:
            return image.size
    except Exception:  # a truncated or non-JPEG frame is not worth an error
        return None


class FfmpegCapture:
    """One ffmpeg process that owns the camera and yields `(ts, jpeg)`."""

    def __init__(
        self,
        device: str,
        width: int,
        height: int,
        frame_timeout: float = DEFAULT_FRAME_TIMEOUT,
    ) -> None:
        self.device = device
        self.width = width
        self.height = height
        self.frame_timeout = frame_timeout
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr: BinaryIO | None = None
        # Set by `stop()`: tells a reader left behind by a previous session to
        # give up, so it cannot consume frames of the device's next owner.
        self._cancelled = threading.Event()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.running:
            return
        self._cancelled = threading.Event()
        # A real file on disk (unlinked) is an unbounded stderr sink, so ffmpeg
        # can never block on a full pipe, and the text is still readable after
        # the process dies — which is exactly when it is needed.
        self._stderr = tempfile.TemporaryFile()
        try:
            self._proc = subprocess.Popen(
                capture_command(self.device, self.width, self.height),
                stdout=subprocess.PIPE,
                stderr=self._stderr,
                bufsize=0,
                # Its own session, so `stop()` can kill the whole tree even when
                # the camera driver is stuck in an uninterruptible ioctl and the
                # process ignores SIGTERM.
                start_new_session=True,
            )
        except BaseException:
            self._close_stderr()
            raise

    def frames(self) -> Iterator[tuple[float, bytes]]:
        """Yield `(wall-clock timestamp, jpeg bytes)` until the process exits.

        Raises [CaptureStalled] when the process stays alive but no frame
        arrives for `frame_timeout` seconds; the caller is expected to stop the
        process and open the device again.
        """
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        chunks: queue.Queue[bytes | None] = queue.Queue()
        threading.Thread(
            target=_copy_chunks,
            args=(proc.stdout, chunks, self._cancelled),
            name="roomd-reader",
            daemon=True,
        ).start()
        splitter = MjpegSplitter()
        deadline = time.monotonic() + self.frame_timeout
        while True:
            try:
                # Short slices, not one long wait: `release()` has to be able
                # to take the camera away from a stream that is not producing
                # frames, and the stall deadline is tracked separately.
                chunk = chunks.get(timeout=0.25)
            except queue.Empty:
                if self._cancelled.is_set():
                    return
                if time.monotonic() >= deadline:
                    raise CaptureStalled(
                        f"no frames for {self.frame_timeout:.0f} s; reopening the device"
                    ) from None
                continue
            if chunk is None:
                return
            deadline = time.monotonic() + self.frame_timeout
            for jpeg in splitter.feed(chunk):
                yield time.time(), jpeg

    def stderr_text(self, limit: int = 2000) -> str:
        if self._stderr is None:
            return ""
        try:
            self._stderr.seek(0)
            text = self._stderr.read().decode("utf-8", "replace")
        except OSError:
            return ""
        return text[-limit:].strip()

    def stop(self) -> None:
        """Stop ffmpeg and return, whatever the device is doing.

        This runs on the capture thread, which also serves `release()` and the
        rest of the control path, so it must never wait on the driver: a UVC
        camera that fell off the bus leaves `wait()` blocked until the kernel
        gives up, and a timeout raised from here used to kill the capture
        thread outright.  The process is signalled, not waited for.
        """
        proc, self._proc = self._proc, None
        self._cancelled.set()
        if proc is not None:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, 9)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except OSError:
                    pass
        self._close_stderr()

    def _close_stderr(self) -> None:
        stderr, self._stderr = self._stderr, None
        if stderr is not None:
            stderr.close()
