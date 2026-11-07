"""Minute policy: a quiet minute still gets a one-frame placeholder."""

from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from winnie_senses.roomd.config import Config
from winnie_senses.roomd.service import RoomService

from . import jpeg_bytes

STEP = 1.0 / 3.0 + 0.001


class MinutePolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.service = RoomService(
            Config(out_dir=self.root, target_fps=3.0, change_threshold=3.0)
        )
        self.t0 = dt.datetime(2026, 11, 7, 16, 0, 0).timestamp()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def feed(self, start: int, count: int, jpeg: bytes) -> None:
        for index in range(start, start + count):
            self.service._on_frame(self.t0 + index * STEP, jpeg)

    def test_still_minute_is_queued_as_a_one_frame_placeholder(self) -> None:
        still = jpeg_bytes(128)
        self.feed(0, 200, still)  # 0..66 s, crosses one minute boundary
        segment, complete, static = self.service._mux_queue.get_nowait()
        self.assertTrue(complete)
        self.assertTrue(static)
        self.assertEqual(len(segment.frames), 1)
        self.assertAlmostEqual(segment.frames[0].ts, self.t0)
        self.assertAlmostEqual(segment.frames[0].score, 0.0)
        state = self.service.state()
        self.assertEqual(state["minutes_saved"], 0)
        self.assertIsNone(self.service._segment)

    def test_static_minute_that_started_late_is_dropped(self) -> None:
        # Started at :14, so there is no frame of the minute's beginning and
        # the placeholder would lie about what it covers.
        self.service._on_frame(self.t0 + 14, jpeg_bytes(60))
        self.service._on_frame(self.t0 + 75, jpeg_bytes(60))
        self.assertTrue(self.service._mux_queue.empty())
        self.assertEqual(self.service.state()["minutes_dropped"], 1)

    def test_change_opens_a_segment_for_that_minute(self) -> None:
        still = jpeg_bytes(60)
        self.feed(0, 30, still)  # baseline only; no event yet
        self.assertIsNone(self.service._segment)

        self.feed(30, 1, jpeg_bytes(230))  # a body-sized change
        self.assertIsNotNone(self.service._segment)
        assert self.service._segment is not None
        # The anchor at the minute's first frame plus the change itself.
        self.assertEqual(len(self.service._segment.frames), 2)
        self.assertAlmostEqual(self.service._segment.frames[0].ts, self.t0)

    def test_minute_that_started_late_is_not_padded(self) -> None:
        # Daemon started at :14: that minute cannot claim a full 60 s.
        self.service._on_frame(self.t0 + 14, jpeg_bytes(60))
        self.service._on_frame(self.t0 + 15, jpeg_bytes(230))
        self.service._on_frame(self.t0 + 61, jpeg_bytes(230))
        segment, complete, static = self.service._mux_queue.get_nowait()
        self.assertFalse(complete)
        self.assertFalse(static)
        self.assertEqual(len(segment.frames), 2)

    def test_first_frame_is_a_baseline_not_an_event(self) -> None:
        self.feed(0, 1, jpeg_bytes(128))
        self.assertIsNone(self.service._segment)
        self.assertEqual(self.service.state()["frames_kept"], 0)


if __name__ == "__main__":
    unittest.main()
