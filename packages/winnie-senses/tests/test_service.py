"""Minute policy: a quiet minute still gets a one-frame placeholder."""

from __future__ import annotations

import datetime as dt
import json
import threading
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from winnie_senses.roomd.config import Config
from winnie_senses.roomd.service import RoomService

from . import jpeg_bytes

STEP = 1.0 / 3.0 + 0.001


class MinutePolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.service = RoomService(
            Config(
                out_dir=self.root,
                width=64,
                height=48,
                store_width=0,
                store_height=0,
                target_fps=3.0,
                change_threshold=3.0,
            )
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

    def test_static_minute_records_the_highest_people_count(self) -> None:
        still = jpeg_bytes(128)
        self.service._set(people=0)
        self.feed(0, 60, still)  # ~20 s
        self.service._set(people=2)
        self.feed(60, 60, still)  # ~40 s
        self.service._set(people=0)
        self.feed(120, 70, still)  # crosses :60, closes the minute
        segment, _, static = self.service._mux_queue.get_nowait()
        self.assertTrue(static)
        self.assertEqual(segment.people, 2)
        # The next minute starts its own count.
        self.assertEqual(self.service._minute_people, 0)

    def test_changed_minute_records_people_too(self) -> None:
        self.service._set(people=1)
        self.feed(0, 30, jpeg_bytes(60))
        self.service._set(people=3)
        self.feed(30, 1, jpeg_bytes(230))
        self.service._set(people=0)
        self.feed(31, 180, jpeg_bytes(60))
        segment, _, static = self.service._mux_queue.get_nowait()
        self.assertFalse(static)
        self.assertEqual(segment.people, 3)

    def test_running_requires_a_delivered_frame(self) -> None:
        self.service._set_camera("error", error="capture process exited")
        self.service._on_frame(self.t0, jpeg_bytes(128))
        state = self.service.state()
        self.assertEqual(state["camera"], "running")
        self.assertIsNone(state["last_error"])

    def test_repeated_identical_errors_are_logged_once(self) -> None:
        with self.assertLogs("winnie_senses.roomd", level="WARNING") as captured:
            self.service._set_camera("error", error="capture process exited")
            self.service._set_camera("error", error="capture process exited")
            self.service._set_camera("error", error="capture process exited")
        self.assertEqual(len(captured.records), 1)

    def test_monitoring_off_survives_a_restart(self) -> None:
        self.service._set_camera("paused")
        self.service.release()
        self.assertTrue((self.root / "paused").exists())

        # A fresh service over the same directory adopts the flag, so a crash
        # or a unit restart cannot silently start recording again.
        restarted = RoomService(
            Config(
                out_dir=self.root,
                width=64,
                height=48,
                store_width=0,
                store_height=0,
                target_fps=3.0,
                change_threshold=3.0,
            )
        )
        self.assertTrue(restarted._adopt_paused_flag())
        self.assertIsNotNone(restarted._paused_until)

    def test_resume_clears_the_paused_flag(self) -> None:
        self.service._set_camera("paused")
        self.service.release()
        self.assertTrue((self.root / "paused").exists())
        self.service.resume()
        self.assertFalse((self.root / "paused").exists())

    def test_audio_off_survives_a_restart(self) -> None:
        # The microphone is a privacy switch: a restart must not turn it back on.
        self.service.set_audio(False)
        self.assertTrue((self.root / "audio-off").exists())
        self.assertFalse(self.service.state()["record_audio"])

        restarted = RoomService(
            Config(
                out_dir=self.root,
                width=64,
                height=48,
                store_width=0,
                store_height=0,
            )
        )
        self.assertTrue(restarted._adopt_audio_flag())
        self.assertFalse(restarted.state()["record_audio"])

    def test_audio_is_on_by_default(self) -> None:
        self.assertTrue(self.service.state()["record_audio"])
        self.assertFalse(self.service._adopt_audio_flag())

    def test_audio_can_be_turned_back_on(self) -> None:
        self.service.set_audio(False)
        self.service.set_audio(True)
        self.assertFalse((self.root / "audio-off").exists())
        self.assertTrue(self.service.state()["record_audio"])

    def test_the_audio_file_is_rotated_at_midnight(self) -> None:
        # A file named for one day must not keep growing into the next: a clip
        # looks its sound up by the minute's day, and retention deletes a whole
        # day directory, so the recorder starts a new file at midnight.
        recorder = mock.Mock()
        recorder.path = self.root / "audio" / dt.date.today().isoformat() / "000815.opus"
        self.assertFalse(self.service._recorder_day_changed(recorder))
        recorder.path = self.root / "audio" / "2000-01-01" / "000815.opus"
        self.assertTrue(self.service._recorder_day_changed(recorder))

    def test_release_reports_the_microphone_off_in_the_same_reply(self) -> None:
        # Monitoring off means both recorders are off; a reply that still said
        # "recording" would let the console claim the room is being listened to.
        recorder = mock.Mock()
        self.service._recorder = recorder
        self.service._set_audio("recording")
        state = self.service.release()
        recorder.stop.assert_called_once()
        self.assertEqual(state["audio"], "off")
        self.assertIsNone(self.service._recorder)

    def test_the_state_reports_the_recorded_size_not_the_capture_size(self) -> None:
        state = self.service.state()
        self.assertEqual(state["resolution"], "64x48")
        self.assertEqual(state["capture_resolution"], "64x48")

    def test_a_silently_substituted_mode_is_reported(self) -> None:
        # The fixture is 64x48 but the config asks for 1280x960, which is what
        # the driver answering with its own nearest mode looks like.
        service = RoomService(
            Config(
                out_dir=self.root,
                width=1280,
                height=960,
                store_width=960,
                store_height=720,
            )
        )
        self.assertEqual(service.state()["resolution"], "960x720")
        with self.assertLogs("winnie_senses.roomd", level="WARNING") as logs:
            service._on_frame(self.t0, jpeg_bytes(128))
        self.assertIn("delivered 64x48", "\n".join(logs.output))
        self.assertEqual(service.state()["capture_resolution_actual"], "64x48")

    def test_a_matching_mode_logs_no_warning(self) -> None:
        with self.assertNoLogs("winnie_senses.roomd", level="WARNING"):
            self.service._on_frame(self.t0, jpeg_bytes(128))

    def test_first_frame_is_a_baseline_not_an_event(self) -> None:
        self.feed(0, 1, jpeg_bytes(128))
        self.assertIsNone(self.service._segment)
        self.assertEqual(self.service.state()["frames_kept"], 0)

    def test_release_stops_the_capture_before_it_returns(self) -> None:
        # The privacy switch is a claim about the device: a capture that is
        # still holding it when the request returns makes "off" a lie.
        capture = mock.Mock()
        self.service._capture = capture
        self.service._set_camera("running")
        self.service.release()
        capture.stop.assert_called_once()
        self.assertEqual(self.service.state()["camera"], "paused")
        self.assertTrue((self.root / "paused").exists())

    def test_release_reports_paused_when_the_pipe_is_still_blocked(self) -> None:
        # A stalled read once made `release()` wait for a state the dead thread
        # could never publish, so the button spun forever while the camera
        # stayed on.  The flag must come back paused even then.
        capture = mock.Mock()
        self.service._capture = capture
        thread = threading.Thread(target=lambda: threading.Event().wait(30), daemon=True)
        thread.start()
        self.service._capture_thread = thread
        self.service._set_camera("running")
        state = self.service.release()
        self.assertEqual(state["camera"], "paused")

    def test_a_failed_stop_does_not_kill_the_daemon(self) -> None:
        # `stop()` raising used to escape `_capture_once` through its own
        # `finally` and end the capture thread, taking the control path with it.
        self.service._capture_thread = None
        with mock.patch(
            "winnie_senses.roomd.service.FfmpegCapture",
            return_value=mock.Mock(start=mock.Mock(), frames=mock.Mock(return_value=iter([])), stop=mock.Mock(side_effect=RuntimeError("driver hung"))),
        ):
            with self.assertRaises(RuntimeError):
                self.service._capture_once()
            self.assertIsNone(self.service._capture)

    def test_segment_start_prefers_the_first_frame_over_the_file_name(self) -> None:
        # A daemon that started mid-minute wrote 1625.mkv whose first frame is
        # at 16:25:38; labelling the clip 16:25:00 would be a 38 s lie.
        entry = {
            "file": "segments/2026-11-07/1625.mkv",
            "start": "2026-11-07T16:25:00",
            "first_frame": "2026-11-07T16:25:38",
            "last_frame": "2026-11-07T16:25:52",
        }
        (self.root / "index.jsonl").write_text(
            dt.datetime(2026, 11, 7, 12, 0).isoformat() + "\n"
            + json.dumps(entry) + "\n",
            encoding="utf-8",
        )
        start = self.service.segment_start("2026-11-07", "1625.mkv")
        expected = dt.datetime.fromisoformat(entry["first_frame"]).timestamp()
        self.assertAlmostEqual(start, expected, delta=0.001)

    def test_segment_start_falls_back_to_the_minute_in_the_name(self) -> None:
        # A hand-copied file has no index entry; minute accuracy is still better
        # than no clock, and the clip says so by starting at :00.
        start = self.service.segment_start("2026-11-07", "1625.mkv")
        self.assertAlmostEqual(start, dt.datetime(2026, 11, 7, 16, 25).timestamp(), delta=0.001)


if __name__ == "__main__":
    unittest.main()
