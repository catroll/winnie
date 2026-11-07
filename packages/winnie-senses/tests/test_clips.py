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


class CachePruneTest(unittest.TestCase):
    def test_days_older_than_the_window_are_removed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for day in ("2026-10-31", "2026-11-05", "2026-11-07"):
                folder = root / "clips" / day
                folder.mkdir(parents=True)
                (folder / "1200.mp4").write_bytes(b"x" * 10)

            removed = clips.prune(root, days=7, now=dt.datetime(2026, 11, 7, 12, 0))
            self.assertEqual(removed, 1)
            self.assertFalse((root / "clips" / "2026-10-31").exists())
            self.assertTrue((root / "clips" / "2026-11-05").exists())
            self.assertTrue((root / "clips" / "2026-11-07").exists())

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
