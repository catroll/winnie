"""The daemon's HTTP layer: day listing, clip lookup, and Range support."""

from __future__ import annotations

import datetime as dt
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from winnie_senses.roomd import api
from winnie_senses.roomd.config import Config
from winnie_senses.roomd.service import RoomService
from winnie_senses.roomd.segment import Frame, MinuteSegment

from . import jpeg_bytes

HAS_FFMPEG = shutil.which("ffmpeg") is not None


class _Stub:
    """Only the reads the handler performs; the real service owns the camera."""

    def __init__(self, root: Path) -> None:
        self.cfg = type("Cfg", (), {"out_dir": root})()

    def state(self) -> dict:
        return {"camera": "running", "people": 1}

    def snapshot(self, max_age: float | None = None) -> bytes:
        return jpeg_bytes()

    def segment_start(self, day: str, name: str) -> float | None:
        return None

    def days(self) -> list[dict]:
        return [{"date": "2026-11-07", "segments": 1, "bytes": 10, "static": 0}]

    def segments(self, limit: int = 50, day: str | None = None) -> list[dict]:
        entries = [
            {"file": "segments/2026-11-07/1200.mkv", "start": "2026-11-07T12:00:00"},
            {"file": "segments/2026-11-08/0010.mkv", "start": "2026-11-08T00:10:00"},
        ]
        if day:
            entries = [e for e in entries if e["start"].startswith(day)]
        return entries[-limit:]


class StaleFrameTest(unittest.TestCase):
    """A live view of a camera that stopped talking must not be a still image."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.service = RoomService(
            Config(out_dir=Path(self._tmp.name), width=64, height=48, target_fps=3.0)
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _frame_aged(self, seconds: float) -> None:
        self.service._on_frame(dt.datetime.now().timestamp() - seconds, jpeg_bytes(128))

    def test_a_fresh_frame_is_served(self) -> None:
        self._frame_aged(0.0)
        self.assertIsNotNone(self.service.snapshot(max_age=5.0))

    def test_a_frame_from_before_the_outage_is_not(self) -> None:
        # 20:17, and the page is opened at 20:40: the newest frame is 23 minutes
        # old, which is history, not a live view.
        self.service._set_camera("running")
        self._frame_aged(23 * 60)
        self.assertIsNone(self.service.snapshot(max_age=5.0))

    def test_a_thumbnail_can_still_ask_for_the_newest_frame(self) -> None:
        self._frame_aged(600)
        self.assertIsNotNone(self.service.snapshot())


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required to build a clip")
class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        moment = dt.datetime(2026, 11, 7, 12, 0)
        segment = MinuteSegment(moment, cls.root)
        start = moment.timestamp()
        segment.add(Frame(start, jpeg_bytes(64), 1.0))
        segment.add(Frame(start + 3.0, jpeg_bytes(200), 2.0))
        entry = segment.finalize(complete=False)
        assert entry is not None
        cls.clip_name = Path(entry["file"]).name

        cls.server = api.make_server(_Stub(cls.root), "127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls._tmp.cleanup()

    def _request(self, path: str, method: str = "GET", headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, headers=headers or {})
            return conn.getresponse()
        finally:
            conn.close()

    def test_day_list_and_filtered_segments(self) -> None:
        response = self._request("/days")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["days"][0]["segments"], 1)

        response = self._request("/segments?date=2026-11-08")
        entries = json.loads(response.read())["segments"]
        self.assertEqual([e["start"] for e in entries], ["2026-11-08T00:10:00"])

    def test_a_bad_date_is_rejected_before_disk_is_touched(self) -> None:
        response = self._request("/segments?date=../../etc")
        self.assertEqual(response.status, 400)
        response = self._request("/clip?date=2026-11-07&name=..%2F..%2Fetc")
        self.assertEqual(response.status, 400)

    def test_unknown_clip_is_404(self) -> None:
        response = self._request("/clip?date=2026-11-07&name=2359.mkv")
        self.assertEqual(response.status, 404)

    def test_clip_is_served_as_mp4(self) -> None:
        response = self._request(f"/clip?date=2026-11-07&name={self.clip_name}")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"], "video/mp4")
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")
        self.assertIn(b"ftyp", response.read()[:64])

    def test_range_request_gets_206_and_the_right_bytes(self) -> None:
        full = self._request(f"/clip?date=2026-11-07&name={self.clip_name}").read()
        response = self._request(
            f"/clip?date=2026-11-07&name={self.clip_name}",
            headers={"Range": "bytes=0-15"},
        )
        self.assertEqual(response.status, 206)
        self.assertEqual(response.headers["Content-Range"], f"bytes 0-15/{len(full)}")
        self.assertEqual(response.read(), full[:16])

    def test_head_returns_headers_without_a_body(self) -> None:
        response = self._request(
            f"/clip?date=2026-11-07&name={self.clip_name}", method="HEAD"
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(response.read(), b"")


if __name__ == "__main__":
    unittest.main()
