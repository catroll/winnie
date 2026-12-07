"""Clips: a stored minute becomes an MP4, cached, and dropped when stale."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from winnie_senses.roomd import clips
from winnie_senses.roomd.audio import AudioSlice
from winnie_senses.roomd.segment import Frame, MinuteSegment

from . import jpeg_bytes

HAS_FFMPEG = shutil.which("ffmpeg") is not None


def _duration(path: Path) -> float:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
    )
    return float(probe.stdout.strip())


class RemuxTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _segment(self, complete: bool = False) -> Path:
        moment = dt.datetime(2026, 11, 7, 16, 25)
        segment = MinuteSegment(moment, self.root)
        start = moment.timestamp()
        segment.add(Frame(start, jpeg_bytes(64), 1.0))
        segment.add(Frame(start + 4.0, jpeg_bytes(200), 2.0))
        entry = segment.finalize(complete=complete)
        assert entry is not None
        return self.root / entry["file"]

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required to remux a clip")
    def test_minute_becomes_a_60_second_mp4(self) -> None:
        source = self._segment(complete=True)
        path = clips.remux(source, self.root)
        self.assertEqual(path.suffix, ".mp4")
        self.assertTrue(path.is_file())
        self.assertGreater(path.stat().st_size, 100)
        self.assertIn(b"ftyp", path.read_bytes()[:64])
        # A player must see a full minute, not the 57 s an MP4 gets from a
        # copied VFR timeline.
        self.assertAlmostEqual(_duration(path), 60.0, delta=0.5)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required to remux a clip")
    def test_partial_minute_is_not_padded(self) -> None:
        source = self._segment(complete=False)
        path = clips.remux(source, self.root)
        self.assertLess(_duration(path), 10.0)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required to remux a clip")
    def test_cache_is_reused_until_the_source_is_newer(self) -> None:
        source = self._segment()
        first = clips.remux(source, self.root)
        stamp = first.stat().st_mtime_ns
        second = clips.remux(source, self.root)
        self.assertEqual(first, second)
        self.assertEqual(stamp, second.stat().st_mtime_ns)

        # A re-muxed minute is a different source; the cache must follow it.
        later = source.stat().st_mtime + 60
        os.utime(source, (later, later))
        clips.remux(source, self.root)
        self.assertNotEqual(stamp, first.stat().st_mtime_ns)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required to remux a clip")
    def test_missing_source_is_an_error_not_a_cache_hit(self) -> None:
        with self.assertRaises(FileNotFoundError):
            clips.remux(self.root / "segments" / "2026-11-07" / "0000.mkv", self.root)

    def test_the_frame_time_is_burned_into_the_clip(self) -> None:
        # The base is a wall clock, not a relative offset: the clip's PTS starts
        # at 0, so only the base makes the picture say what the file says.  It is
        # `gmtime` on a locally-shifted timeline: `localtime` would print the
        # time the clip was built on every frame instead of the frame's own time.
        start = dt.datetime(2026, 11, 7, 16, 25, 38).timestamp()
        command = clips.remux_command(Path("in.mkv"), Path("out.mp4"), start=start)
        chain = command[command.index("-vf") + 1]
        self.assertIn("drawtext", chain)
        self.assertIn("gmtime", chain)
        self.assertNotIn("localtime", chain)
        shifted = start + clips.local_offset(start)
        self.assertIn(f"setpts=PTS+{shifted:.6f}/TB", chain)
        # ...and back, so the MP4 does not report a duration of ~57 years.
        self.assertIn(f"setpts=PTS-{shifted:.6f}/TB", chain)
        self.assertTrue(chain.startswith("fps=3"))

    def test_without_a_base_the_clip_is_only_retimed(self) -> None:
        # A file the index cannot place still plays; guessing a clock would be
        # worse than no clock.
        command = clips.remux_command(Path("in.mkv"), Path("out.mp4"), start=None)
        self.assertEqual(command[command.index("-vf") + 1], "fps=3")

    def test_the_cache_name_carries_the_format_tag(self) -> None:
        source = self.root / "segments" / "2026-11-07" / "1625.mkv"
        self.assertIn(clips.CACHE_TAG, clips.cache_path(self.root, source).name)

    def test_a_clip_takes_the_audio_slice_for_its_minute(self) -> None:
        start = dt.datetime(2026, 11, 7, 16, 25).timestamp()
        slice_ = AudioSlice(self.root / "audio" / "162500.opus", 12.5)
        command = clips.remux_command(Path("in.mkv"), Path("out.mp4"), start, slice_)
        self.assertEqual(command[command.index("-ss") + 1], "12.500")
        self.assertIn("1:a:0?", command)
        self.assertIn("aac", command)
        # The output path must stay last: everything after it would be ignored.
        self.assertEqual(command[-1], "out.mp4")

    def test_a_recording_that_started_late_is_delayed_not_shifted(self) -> None:
        # A negative offset means the minute began before the file did.  Seeking
        # negative is impossible; the sound is delayed by the difference so it
        # still sits under the moment it was made.
        slice_ = AudioSlice(self.root / "audio" / "162500.opus", -4.0)
        command = clips.remux_command(Path("in.mkv"), Path("out.mp4"), 0.0, slice_)
        self.assertEqual(command[command.index("-itsoffset") + 1], "4.000")
        self.assertNotIn("-ss", command)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required to remux a clip")
    def test_a_pre_clock_cache_file_is_dropped(self) -> None:
        source = self._segment()
        legacy = self.root / "clips" / "2026-11-07" / "1625.mp4"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(b"old format")
        clips.remux(source, self.root, start=source.stat().st_mtime)
        self.assertFalse(legacy.exists())


class CachePruneTest(unittest.TestCase):
    def test_days_older_than_the_window_are_removed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "clips" / "2026-10-31"
            old.mkdir(parents=True)
            (old / "1200.mp4").write_bytes(b"x" * 10)
            for day in ("2026-11-05", "2026-11-07"):
                folder = root / "clips" / day
                folder.mkdir(parents=True)
                (folder / f"1200.{clips.CACHE_TAG}.mp4").write_bytes(b"x" * 10)

            removed = clips.prune(root, days=7, now=dt.datetime(2026, 11, 7, 12, 0))
            self.assertEqual(removed, 1)
            self.assertFalse((root / "clips" / "2026-10-31").exists())
            self.assertTrue((root / "clips" / "2026-11-05").exists())
            self.assertTrue((root / "clips" / "2026-11-07").exists())

    def test_a_pre_clock_cache_file_is_reclaimed_without_dropping_the_day(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "clips" / "2026-11-07"
            folder.mkdir(parents=True)
            legacy = folder / "1200.mp4"
            current = folder / f"1200.{clips.CACHE_TAG}.mp4"
            in_flight = folder / ".1200-ab12cd.tmp.mp4"
            legacy.write_bytes(b"old")
            current.write_bytes(b"new")
            in_flight.write_bytes(b"partial")

            removed = clips.prune(root, days=7, now=dt.datetime(2026, 11, 7, 12, 0))
            self.assertEqual(removed, 1)
            self.assertFalse(legacy.exists())
            self.assertTrue(current.exists())
            self.assertTrue(in_flight.exists(), "an in-flight rewrite must survive")

    def test_zero_days_keeps_the_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "clips" / "2026-01-01"
            folder.mkdir(parents=True)
            (folder / "1200.mp4").write_bytes(b"x")
            self.assertEqual(clips.prune(root, days=0), 0)
            self.assertTrue(folder.exists())


if __name__ == "__main__":
    unittest.main()
