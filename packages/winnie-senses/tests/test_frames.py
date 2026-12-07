"""The MJPEG splitter must survive arbitrary read() boundaries."""

from __future__ import annotations

import threading
import time
import types
import unittest
from unittest import mock

from winnie_senses.roomd.frames import (
    CaptureStalled,
    FfmpegCapture,
    MjpegSplitter,
    _copy_chunks,
    capture_command,
    jpeg_size,
)

from . import jpeg_bytes

FRAME = jpeg_bytes()


class MjpegSplitterTest(unittest.TestCase):
    def test_one_frame_in_one_chunk(self) -> None:
        self.assertEqual(MjpegSplitter().feed(FRAME), [FRAME])

    def test_byte_at_a_time(self) -> None:
        splitter = MjpegSplitter()
        out: list[bytes] = []
        for index in range(len(FRAME)):
            out.extend(splitter.feed(FRAME[index : index + 1]))
        self.assertEqual(out, [FRAME])

    def test_two_frames_in_one_chunk(self) -> None:
        self.assertEqual(MjpegSplitter().feed(FRAME + FRAME), [FRAME, FRAME])

    def test_garbage_before_start_marker_is_dropped(self) -> None:
        splitter = MjpegSplitter()
        self.assertEqual(splitter.feed(b"garbage" + FRAME), [FRAME])

    def test_partial_frame_is_held_back(self) -> None:
        splitter = MjpegSplitter()
        self.assertEqual(splitter.feed(FRAME[:10]), [])
        self.assertEqual(splitter.feed(FRAME[10:]), [FRAME])

    def test_trailing_ff_survives_a_chunk_boundary(self) -> None:
        splitter = MjpegSplitter()
        # End the chunk on the first byte of a start marker.
        self.assertEqual(splitter.feed(FRAME + b"\xff"), [FRAME])
        self.assertEqual(splitter.feed(b"\xd8" + FRAME[2:]), [FRAME])


class CaptureCommandTest(unittest.TestCase):
    def test_requests_mjpeg_copy_from_v4l2(self) -> None:
        command = capture_command("/dev/video0", 640, 480)
        self.assertIn("v4l2", command)
        self.assertIn("mjpeg", command)
        self.assertIn("640x480", command)
        self.assertIn("copy", command)
        self.assertEqual(command[-1], "-")


if __name__ == "__main__":
    unittest.main()


class _BlockingStream:
    """A pipe stand-in whose `read` waits until the test releases it."""

    def __init__(self) -> None:
        self.release = threading.Event()

    def read(self, size: int) -> bytes:
        self.release.wait(5)
        return b""


class _ChunkedStream:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)

    def read(self, size: int) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""


def _jpeg(payload: bytes = b"frame") -> bytes:
    return b"\xff\xd8" + payload + b"\xff\xd9"


class FfmpegCaptureTest(unittest.TestCase):
    def _capture(
        self, stream: object, timeout: float = 0.05
    ) -> FfmpegCapture:
        capture = FfmpegCapture("test", 640, 480, frame_timeout=timeout)
        capture._proc = types.SimpleNamespace(stdout=stream)
        return capture

    def test_frames_are_yielded_until_the_stream_ends(self) -> None:
        capture = self._capture(_ChunkedStream([_jpeg(), _jpeg(b"two")]))
        frames = list(capture.frames())
        self.assertEqual(len(frames), 2)
        self.assertTrue(frames[0][1].startswith(b"\xff\xd8"))
        self.assertIsInstance(frames[0][0], float)

    def test_a_silent_device_raises_capture_stalled(self) -> None:
        # The process is alive and the pipe never closes, which is what a UVC
        # device that fell off the bus looks like from here.
        stream = _BlockingStream()
        capture = self._capture(stream)
        with self.assertRaises(CaptureStalled):
            list(capture.frames())
        stream.release.set()

    def test_the_watchdog_delay_comes_from_the_capture(self) -> None:
        stream = _BlockingStream()
        capture = self._capture(stream, timeout=0.01)
        with self.assertRaisesRegex(CaptureStalled, "reopening the device"):
            list(capture.frames())
        stream.release.set()


class JpegSizeTest(unittest.TestCase):
    def test_reports_the_encoded_size(self) -> None:
        self.assertEqual(jpeg_size(jpeg_bytes(size=(1280, 960))), (1280, 960))

    def test_a_non_jpeg_frame_is_not_an_error(self) -> None:
        self.assertIsNone(jpeg_size(b"not a jpeg"))


class _PipeLike:
    """A stream whose `read` blocks until `close()`, like a real pipe."""

    def __init__(self) -> None:
        self._closed = threading.Event()

    def read(self, size: int) -> bytes:
        self._closed.wait(5)
        raise ValueError("I/O operation on closed file")

    def close(self) -> None:
        self._closed.set()


class _StubbornProcess:
    """A child that ignores SIGTERM and never exits on its own."""

    def __init__(self, stdout: object) -> None:
        self.pid = 2**31 - 1  # no such process: killpg raises ProcessLookupError
        self.stdout = stdout
        self.stderr = None
        self.killed = False

    def poll(self) -> None:
        return None

    def kill(self) -> None:
        self.killed = True


class StopTest(unittest.TestCase):
    def test_stop_does_not_wait_for_a_process_that_ignores_signals(self) -> None:
        # A camera driver stuck in an uninterruptible ioctl leaves ffmpeg
        # unkillable for as long as the kernel takes; `stop()` runs on the
        # capture thread, so waiting there is what killed the daemon.
        capture = FfmpegCapture("test", 640, 480)
        capture._proc = _StubbornProcess(_PipeLike())
        started = time.monotonic()
        capture.stop()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(capture._proc is None)
        self.assertTrue(capture._cancelled.is_set())

    def test_a_reader_left_behind_does_not_consume_the_next_session(self) -> None:
        cancelled = threading.Event()
        sink: object = mock.Mock()
        pipe = _PipeLike()
        reader = threading.Thread(
            target=_copy_chunks, args=(pipe, sink, cancelled), daemon=True
        )
        reader.start()
        cancelled.set()
        pipe.close()
        reader.join(timeout=2)
        self.assertFalse(reader.is_alive())
        sink.put.assert_called_once_with(None)


if __name__ == "__main__":
    unittest.main()
