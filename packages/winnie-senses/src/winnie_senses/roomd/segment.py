"""One video file per wall-clock minute, holding only frames that changed.

A quiet minute still gets a slot: one frame held for 60 s, flagged
``static``.  Kept frames keep their real timestamps: the muxer writes a
variable-framerate Matroska, so a minute with one event at second 40 plays as
a 1-frame file stamped 40 s in, not as a 3-second clip of unrelated time.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Serialises index appends and index rewrites; the pruner must never race a mux.
_INDEX_LOCK = threading.Lock()


@dataclass
class Frame:
    ts: float  # wall clock, seconds since epoch
    jpeg: bytes
    score: float


def minute_start(ts: float) -> datetime:
    """The wall-clock minute a timestamp belongs to."""
    return datetime.fromtimestamp(ts).replace(second=0, microsecond=0)


def _quote(path: Path) -> str:
    return "'" + str(path).replace("'", r"'\''") + "'"


@dataclass
class MinuteSegment:
    """Frames belonging to one minute, until `finalize` writes the file."""

    start: datetime
    root: Path
    frame_period: float = 1.0 / 3.0
    frames: list[Frame] = field(default_factory=list)
    # Most people the detector saw in this minute, 0 when it saw none.  Stored
    # on the segment so a history row can say "2 people" without re-running
    # detection over the file.
    people: int = 0
    # Recorded size, downscaled from the capture frame at mux time.  Both 0
    # keeps the capture size, which is what a segment built before the split
    # existed (and every test that does not care about it) gets.
    store_width: int = 0
    store_height: int = 0

    @property
    def empty(self) -> bool:
        return not self.frames

    @property
    def path(self) -> Path:
        day = self.start.strftime("%Y-%m-%d")
        return self.root / "segments" / day / f"{self.start:%H%M}.mkv"

    def add(self, frame: Frame) -> None:
        self.frames.append(frame)

    @staticmethod
    def _free_path(path: Path) -> Path:
        """Never overwrite an earlier file from the same minute.

        A daemon restart inside the current minute finalises a partial segment
        with the same `HHMM.mkv` name; without this the first capture would be
        silently replaced.
        """
        if not path.exists():
            return path
        for counter in range(2, 100):
            candidate = path.with_name(f"{path.stem}-{counter}{path.suffix}")
            if not candidate.exists():
                return candidate
        return path.with_name(f"{path.stem}-{uuid.uuid4().hex[:4]}{path.suffix}")

    def mux_command(self, list_file: Path, out_file: Path) -> list[str]:
        command = [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-fps_mode",
            "vfr",
        ]
        if self.store_width and self.store_height:
            # Lanczos over the default bicubic: this is a one-off downscale of
            # a security-camera frame, where edge detail is what is being kept.
            command += ["-vf", f"scale={self.store_width}:{self.store_height}:flags=lanczos"]
        command += [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "26",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(out_file),
        ]
        return command

    def finalize(self, complete: bool = True, static: bool = False) -> dict | None:
        """Write the minute to disk; `None` when the minute never changed.

        A complete minute covers its full 60 s: the last kept frame is held
        until the minute ends, so a file whose only event is at second 13 still
        spans the whole minute.  A partial segment (daemon stopping mid-minute)
        is not padded, because the rest of that minute was never observed.

        ``static`` marks a placeholder: one frame held for the whole minute,
        used so a quiet minute still gets a slot on the timeline.
        """
        if self.empty:
            return None
        out = self._free_path(self.path)
        # Absolute: the concat demuxer resolves entries relative to the
        # list file, so a relative root would be prepended twice.
        tmp = (
            self.root / "tmp" / f"{self.start:%Y%m%d-%H%M}-{uuid.uuid4().hex[:6]}"
        ).resolve()
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            # The concat demuxer only honours a duration as the gap to the
            # *next* file, so holding the last frame until the minute ends
            # needs one extra (duplicate) frame at the minute mark.
            mux_frames = list(self.frames)
            padded = False
            if complete:
                minute_end = self.start.timestamp() + 60.0
                if minute_end > mux_frames[-1].ts + 0.001:
                    last = mux_frames[-1]
                    mux_frames.append(Frame(minute_end, last.jpeg, last.score))
                    padded = True
            lines: list[str] = []
            for index, frame in enumerate(mux_frames):
                name = f"f{index:05d}.jpg"
                (tmp / name).write_bytes(frame.jpeg)
                if index + 1 < len(mux_frames):
                    duration = max(0.01, mux_frames[index + 1].ts - frame.ts)
                else:
                    duration = 0.04 if padded else self.frame_period
                lines.append(f"file {_quote(tmp / name)}\nduration {duration:.5f}\n")
            list_file = tmp / "list.txt"
            list_file.write_text("".join(lines), encoding="utf-8")

            out.parent.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                self.mux_command(list_file, out.resolve()), capture_output=True, timeout=300
            )
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-500:].strip())

            entry = {
                "file": str(out.relative_to(self.root)),
                "start": self.start.isoformat(),
                "frames": len(self.frames),
                "bytes": out.stat().st_size,
                "first_frame": datetime.fromtimestamp(self.frames[0].ts).isoformat(),
                "last_frame": datetime.fromtimestamp(self.frames[-1].ts).isoformat(),
                "max_score": round(max(f.score for f in self.frames), 2),
                "people": int(self.people),
                "complete": complete,
                "static": static,
            }
            if self.store_width and self.store_height:
                # Per-file, so a day recorded before and after a resolution
                # change says which size each minute is.
                entry["width"] = self.store_width
                entry["height"] = self.store_height
            with _INDEX_LOCK:
                with (self.root / "index.jsonl").open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return entry
        except Exception:
            # Never lose a minute to a mux bug: park the frames where they can
            # be recovered by hand instead of deleting them with the temp dir.
            failed = self.root / "failed"
            failed.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp), str(failed / tmp.name))
            raise
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)


def prune_index(root: Path) -> int:
    """Drop index lines whose video no longer exists; returns how many went."""
    index = root / "index.jsonl"
    if not index.exists():
        return 0
    with _INDEX_LOCK:
        kept: list[str] = []
        removed = 0
        for line in index.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                removed += 1
                continue
            if (root / entry.get("file", "")).exists():
                kept.append(line)
            else:
                removed += 1
        if removed:
            staging = index.with_name("index.jsonl.tmp")
            staging.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
            staging.replace(index)
    return removed


def read_index(root: Path, limit: int | None = 50) -> list[dict]:
    """The last `limit` entries of the segment index, newest last.

    ``limit=None`` reads the whole index: a day view needs every minute in the
    day, and the console's history view needs every day on disk.
    """
    index = root / "index.jsonl"
    if not index.exists():
        return []
    lines = index.read_text(encoding="utf-8").splitlines()
    selected = lines if limit is None else lines[-limit:]
    entries: list[dict] = []
    for line in selected:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        # Entries written before these fields existed are still motion files.
        entry.setdefault("static", False)
        entry.setdefault("complete", True)
        entry.setdefault("people", 0)
        entries.append(entry)
    return entries


def entries_for_day(root: Path, day: str, limit: int | None = None) -> list[dict]:
    """Entries whose segment starts on `day` (``YYYY-MM-DD``), newest last."""
    if len(day) != 10:
        return []
    entries = [
        entry for entry in read_index(root, None)
        if str(entry.get("start", "")).startswith(day)
    ]
    return entries if limit is None else entries[-limit:]


def day_summaries(root: Path) -> list[dict]:
    """One summary per recorded day, newest first.

    The console uses this as the date picker: it is cheaper than listing every
    segment just to learn which days exist, and it survives a day whose files
    were removed by hand (``prune_index`` drops those entries on the next run).
    """
    buckets: dict[str, dict] = {}
    for entry in read_index(root, None):
        day = str(entry.get("start", ""))[:10]
        if len(day) != 10:
            continue
        bucket = buckets.setdefault(
            day, {"date": day, "segments": 0, "bytes": 0, "static": 0}
        )
        bucket["segments"] += 1
        bucket["bytes"] += int(entry.get("bytes") or 0)
        if entry.get("static"):
            bucket["static"] += 1
    return [buckets[day] for day in sorted(buckets, reverse=True)]
