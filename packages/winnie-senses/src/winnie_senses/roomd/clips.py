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

The rewrite also **burns the wall clock into the picture**.  The player already
shows the minute in a label, but a downloaded or screenshotted clip has no label,
and an outage that freezes a frame is easier to trust when the clock in the
picture stops with it.  The base time is the segment's *first frame*, not its
file name: a daemon that started mid-minute has a first frame up to 59 s later
than `HHMM.mkv` suggests, and the clip's PTS starts at 0, so the base is the only
thing that can tell them apart.

The result is cached beside the segments, so a second viewer — or a seek back
into the same clip — pays nothing.  A cache entry is rebuilt when the source is
newer; a finalised minute is never rewritten, and the recorder's collision
suffix means a second file for the same minute is a different source path, so
it gets a different cache name.  `CACHE_TAG` is part of that name: bumping it
retires every earlier MP4, which is the only correct response to a change in
what the pixels look like.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from .audio import AudioSlice, slice_for

CACHE_DIR = "clips"
CACHE_DAYS = 7
# v1 had no burned clock; v2 adds the recorded audio track.  The tag is in the
# file name, so an MP4 produced by an older daemon is never served for a newer
# format.
CACHE_TAG = "t2"
# A fixed font path rather than a fontconfig name: the daemon has no session and
# a name would resolve differently under the systemd user unit.
CLOCK_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def cache_path(root: Path, source: Path) -> Path:
    """Where the MP4 for `source` lives, mirroring the segments tree."""
    day = source.parent.name
    return root / CACHE_DIR / day / f"{source.stem}.{CACHE_TAG}.mp4"


def local_offset(start: float) -> float:
    """The host's UTC offset at `start`, in seconds (handles a DST change)."""
    moment = datetime.fromtimestamp(start).astimezone()
    offset = moment.utcoffset()
    return offset.total_seconds() if offset is not None else 0.0


def clock_filter(start: float | None) -> str:
    """The filter chain: a constant 3 fps and, when possible, the wall clock.

    `fps` runs first, so every output frame has a presentation time on a clean
    0-based timeline; `setpts` then shifts that timeline onto the local wall
    clock the frame was captured at, and `drawtext`'s `gmtime` renders it.

    `gmtime`, not `localtime`: `localtime` is the time at which the *filter*
    runs, so every frame of a clip built at 03:00 says 03:00.  `gmtime` renders
    the frame's own timestamp, and the shift makes that timestamp local time
    instead of UTC.  The second `setpts` puts the timestamps back, because a
    clip whose presentation times start at the epoch reports a duration of
    ~57 years and players seek to nowhere.

    Without a usable font the clip is still written, just without the clock: a
    missing font must not make the recordings unplayable.
    """
    if start is None or not Path(CLOCK_FONT).is_file():
        return "fps=3"
    shifted = start + local_offset(start)
    return (
        f"fps=3,setpts=PTS+{shifted:.6f}/TB,"
        f"drawtext=fontfile={CLOCK_FONT}:text=%{{gmtime}}:"
        "x=w-tw-16:y=12:fontsize=24:fontcolor=white:box=1:boxcolor=black@0.55,"
        f"setpts=PTS-{shifted:.6f}/TB"
    )


def remux_command(
    source: Path,
    output: Path,
    start: float | None = None,
    audio: AudioSlice | None = None,
    duration: float | None = None,
) -> list[str]:
    """ffmpeg invocation for one minute.

    The audio length is an *input* option, never an output `-t`: the clock burn
    shifts the video's presentation times onto the wall clock, so an output
    duration of 60 s would be measured against epoch timestamps and cut every
    video frame, leaving an audio-only file.  `duration` is the segment's own
    length (≤ 60 s), which also caps the audio for a partial minute.
    """
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
    ]
    if audio is not None:
        # The slice is taken on the audio input's own clock.  A negative offset
        # means the recording started after the minute did (the recorder was
        # restarting): delay it rather than moving it, so the sound stays under
        # the moment it was made.
        if audio.offset >= 0:
            command += ["-ss", f"{audio.offset:.3f}"]
        else:
            command += ["-itsoffset", f"{-audio.offset:.3f}"]
        limit = 60.0 if duration is None else min(60.0, max(0.0, duration))
        # A recording that started inside the minute is delayed by |offset|, so
        # it has that much less room before the clip ends.
        audio_seconds = max(0.0, limit - max(0.0, -audio.offset))
        if audio_seconds > 0:
            command += ["-t", f"{audio_seconds:.3f}"]
        command += ["-i", str(audio.path)]
    command += [
        # The fps filter, not `-r`: with a sparse minute the last frame's
        # timestamp is 60 s but its decode timestamp is seconds earlier, and
        # `-r` stops there.  The filter fills by presentation time and yields
        # exactly 180 frames for a minute that holds to :00.
        "-vf",
        clock_filter(start),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
    ]
    if audio is not None:
        command += [
            "-map",
            "0:v:0",
            # `?` keeps a minute playable when the slice turns out empty, which
            # happens when a restart left a hole in the recording.
            "-map",
            "1:a:0?",
            "-c:a",
            "aac",
            # AAC in MP4, because that is what phones and browsers agree on;
            # the stored Opus stays the master.
            "-b:a",
            "64k",
            "-ac",
            "1",
        ]
    # Everything above is an output option; the path must stay last.
    command += [
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        "-y",
        str(output),
    ]
    return command


_DURATION_CACHE: dict[tuple[str, int, int], float] = {}


def video_seconds(source: Path) -> float | None:
    """Length of a stored minute, for capping the audio to its video.

    A minute the daemon joined late is shorter than 60 s; without this the clip
    would keep playing sound after its picture had stopped.
    """
    try:
        stat = source.stat()
        key = (str(source), stat.st_mtime_ns, stat.st_size)
        if key in _DURATION_CACHE:
            return _DURATION_CACHE[key]
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        seconds = float(probe.stdout.strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    _DURATION_CACHE[key] = seconds
    return seconds


def remux(
    source: Path,
    root: Path,
    start: float | None = None,
    with_audio: bool = True,
) -> Path:
    """Write `source` as a constant-rate MP4, reusing the cache when current."""
    if not source.is_file():
        raise FileNotFoundError(source)
    cached = cache_path(root, source)
    # An MP4 under the pre-clock name is never served again; dropping it here as
    # well as after a write means a cache built before the format change is
    # reclaimed the first time the minute is opened, not only when it is rebuilt.
    legacy = cached.with_name(f"{source.stem}.mp4")
    if legacy != cached:
        legacy.unlink(missing_ok=True)
    if cached.exists() and cached.stat().st_mtime >= source.stat().st_mtime:
        return cached

    cached.parent.mkdir(parents=True, exist_ok=True)
    audio = slice_for(root, start) if (start is not None and with_audio) else None
    duration = video_seconds(source) if audio is not None else None
    # A unique temp name: two viewers can ask for the same minute at once, and
    # a half-written file must never be handed to a player.
    tmp = cached.with_name(f".{cached.stem}-{uuid.uuid4().hex[:6]}.tmp.mp4")
    command = remux_command(source, tmp, start, audio, duration)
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
        # A kept day can still hold files from an older format; they are never
        # served, so reclaiming them is free.
        for stale in day.glob("*.mp4"):
            if stale.name.startswith("."):
                continue  # a rewrite in flight; its owner replaces it atomically
            if f".{CACHE_TAG}." not in stale.name:
                stale.unlink(missing_ok=True)
                removed += 1
        if parsed >= cutoff:
            continue
        removed += sum(1 for _ in day.rglob("*.mp4"))
        shutil.rmtree(day, ignore_errors=True)
    return removed
