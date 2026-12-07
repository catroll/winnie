"""Retention: only the last N calendar days survive, and the index follows."""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path

from winnie_senses.roomd.retention import prune


class RetentionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.now = dt.datetime(2026, 11, 7, 12, 0)
        # 30 days from 2026-11-07 keeps 10-09 .. 11-07.
        for name in ("2026-10-01", "2026-10-08", "2026-10-09", "2026-11-07"):
            self._day(name, size=100)
        self._entry("2026-10-01")
        self._entry("2026-11-07")
        (self.root / "not-a-date").mkdir()
        (self.root / "not-a-date" / "keep.txt").write_text("x", encoding="utf-8")
        stale = self.root / "failed"
        stale.mkdir()
        victim = stale / "f00000.jpg"
        victim.write_bytes(b"y" * 50)
        old = (self.now - dt.timedelta(days=40)).timestamp()
        os.utime(victim, (old, old))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _day(self, name: str, size: int = 100) -> None:
        folder = self.root / "segments" / name
        folder.mkdir(parents=True)
        (folder / "1200.mkv").write_bytes(b"x" * size)

    def _entry(self, name: str) -> None:
        entry = {"file": f"segments/{name}/1200.mkv", "start": f"{name}T12:00:00"}
        with (self.root / "index.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def test_audio_keeps_the_same_retention_window(self) -> None:
        old = self.root / "audio" / "2026-10-01"
        old.mkdir(parents=True)
        (old / "1200.opus").write_bytes(b"a" * 30)
        keep = self.root / "audio" / "2026-11-07"
        keep.mkdir(parents=True)
        (keep / "1200.opus").write_bytes(b"a" * 10)

        stats = prune(self.root, 30, now=self.now)
        self.assertEqual(stats["removed_audio_days"], ["2026-10-01"])
        self.assertFalse(old.exists())
        self.assertTrue(keep.exists())

    def test_removes_days_before_the_cutoff_and_prunes_the_index(self) -> None:
        stats = prune(self.root, 30, now=self.now)
        self.assertTrue(stats["enabled"])
        self.assertEqual(stats["cutoff"], "2026-10-09")
        self.assertEqual(stats["removed_days"], ["2026-10-01", "2026-10-08"])
        self.assertEqual(stats["removed_bytes"], 250)  # two days + the stale failed frame
        self.assertEqual(stats["pruned_index"], 1)
        self.assertFalse((self.root / "segments" / "2026-10-01").exists())
        self.assertTrue((self.root / "segments" / "2026-10-09").exists())
        self.assertTrue((self.root / "segments" / "2026-11-07").exists())
        self.assertFalse((self.root / "failed" / "f00000.jpg").exists())
        self.assertTrue((self.root / "not-a-date" / "keep.txt").exists())

        lines = (self.root / "index.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("2026-11-07", lines[0])

    def test_zero_days_keeps_everything(self) -> None:
        stats = prune(self.root, 0, now=self.now)
        self.assertFalse(stats["enabled"])
        self.assertTrue((self.root / "segments" / "2026-10-01").exists())

    def test_second_run_is_a_no_op(self) -> None:
        prune(self.root, 30, now=self.now)
        stats = prune(self.root, 30, now=self.now)
        self.assertEqual(stats["removed_days"], [])
        self.assertEqual(stats["pruned_index"], 0)


if __name__ == "__main__":
    unittest.main()
