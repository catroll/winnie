"""Serve a stored minute as MP4 to browsers and phones.

The recorder writes Matroska because the concat muxer needs a variable-rate
timeline: a quiet minute is a handful of frames spread over 60 s, not 180
copies of the same picture.  Players want the opposite.  A stream copy keeps
the VFR timeline, and MP4 then reports the minute as roughly 57 s because its
duration comes from the last decode timestamp, which B-frame reordering leaves
seconds behind the last frame — a phone seeks to that shorter end and never
shows the tail.

So the clip is rewritten at a constant 3 fps and capped at the minute boundary.
The duplicated stills cost almost nothing at this resolution (a 15-frame minute
grows from 0.19 MB to 0.80 MB), the rewrite takes ~0.2 s, and every player gets
a clean 60 s timeline it can seek.

The result is cached beside the segments, so a second viewer — or a seek back
into the same clip — pays nothing.  A cache entry is rebuilt when the source is
newer; a finalised minute is never rewritten, and the recorder's collision
suffix means a second file for the same minute is a different source path, so
it gets a different cache name.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

CACHE_DIR = "clips"
CACHE_DAYS = 7


def cache_path(root: Path, source: Path) -> Path:
    """Where the MP4 for `source` lives, mirroring the segments tree."""
    day = source.parent.name
    return root / CACHE_DIR / day / f"{source.stem}.mp4"


def remux(source: Path, root: Path) -> Path:
    """Write `source` as a constant-rate MP4, reusing the cache when current."""
    if not source.is_file():
        raise FileNotFoundError(source)
    cached = cache_path(root, source)
    if cached.exists() and cached.stat().st_mtime >= source.stat().st_mtime:
        return cached

    cached.parent.mkdir(parents=True, exist_ok=True)
    # A unique temp name: two viewers can ask for the same minute at once, and
    # a half-written file must never be handed to a player.
    tmp = cached.with_name(f".{cached.stem}-{uuid.uuid4().hex[:6]}.tmp.mp4")
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
        # The fps filter, not `-r`: with a sparse minute the last frame's
        # timestamp is 60 s but its decode timestamp is seconds earlier, and
        # `-r` stops there.  The filter fills by presentation time and yields
        # exactly 180 frames for a minute that holds to :00.
        "-vf",
        "fps=3",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        "-y",
        str(tmp),
    ]
    try:
        proc = subprocess.run(command, capture_output=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-500:].strip())
        tmp.replace(cached)
    finally:
        tmp.unlink(missing_ok=True)
    return cached


def prune(root: Path, days: int = CACHE_DAYS, now: datetime | None = None) -> int:
    """Delete cached MP4s older than `days`; returns how many files went.

    The cache is disposable, so it is kept shorter than the recordings: a clip
    watched last week can be rebuilt from its Matroska source on demand.
    """
    if days <= 0:
        return 0
    cutoff = (now or datetime.now()).date() - timedelta(days=days - 1)
    cache = root / CACHE_DIR
    if not cache.is_dir():
        return 0
    removed = 0
    for day in sorted(cache.iterdir()):
        if not day.is_dir():
            continue
        try:
            parsed = date.fromisoformat(day.name)
        except ValueError:
            continue
        if parsed >= cutoff:
            continue
        removed += sum(1 for _ in day.rglob("*.mp4"))
        shutil.rmtree(day, ignore_errors=True)
    return removed
