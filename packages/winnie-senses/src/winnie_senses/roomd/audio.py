"""Continuous room audio, recorded beside the video and cut into its clips.

The microphone belongs to the camera, but it is not part of the video pipeline.
Video is sparse — one file per minute holding only the frames that changed — and
the owner asked for audio that is *continuous*, with no voice-activity gating and
no per-event clips.  So audio runs on its own timeline: one Opus file per
recorder session, and the clip muxer takes the 60-second slice that matches the
minute being played.

Two decisions follow from that split:

- **Opus, not the Matroska container.**  A minute file is written at minute
  close from the frames in memory; audio for that minute has to exist when a
  clip is built days later, so it is its own file with the same retention as the
  segments.  The playback MP4 is AAC, because every MP4 player agrees on it.
- **PulseAudio/PipeWire by name, not the raw ALSA device.**  The desktop already
  holds the device (a settings panel's level meter is enough to make `hw:2,0`
  busy), and the mixer lets several readers share it.  `pactl` is used only to
  learn the source name once per start.

A session file is named by the wall clock it started at (`HHMMSS.opus` under the
day directory), which is also how a clip finds the audio that belongs to a
minute.  A session is rotated at local midnight, so a day directory holds that
day's audio and retention can delete one day without taking another day's sound
with it.  If the recorder is restarted there are two files and a gap between
them; the gap is reported, never filled with silence, because a minute that was
not recorded must not look like a quiet one.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

log = logging.getLogger("winnie_senses.roomd")

AUDIO_DIR = "audio"
# The camera's product string.  Pulse names replace spaces with underscores, so
# matching is done on a normalised form; the monitor of the camera's *output* is
# never a capture source and is excluded explicitly.
DEFAULT_SOURCE_MATCH = "2K USB Camera"
STAMP = re.compile(r"^(\d{6})(?:-(\d+))?\.opus$")

# The one format the live call uses end to end: 16 kHz mono signed 16-bit PCM.
# It is what the camera microphone already delivers, what the Android
# AudioRecord/AudioTrack pair expects, and what `parec`/`pacat` can carry
# without a container.  A 20 ms frame is 640 bytes.
LIVE_RATE = 16000
LIVE_CHANNELS = 1
LIVE_FRAME_MS = 20
LIVE_FRAME_BYTES = LIVE_RATE * 2 * LIVE_CHANNELS * LIVE_FRAME_MS // 1000


@dataclass(frozen=True)
class AudioFile:
    path: Path
    start: float  # wall clock, seconds since epoch

    @property
    def duration(self) -> float | None:
        """Seconds of audio in the file, or None when it cannot be probed."""
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(self.path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        try:
            return float(probe.stdout.strip())
        except ValueError:
            return None


@dataclass(frozen=True)
class AudioSlice:
    """The part of one recording that belongs to one minute."""

    path: Path
    offset: float  # seconds into the file at the minute start; may be negative


def normalise(value: str) -> str:
    return value.replace(" ", "_").lower()


def source_name(match: str = DEFAULT_SOURCE_MATCH) -> str | None:
    """The Pulse source name of the camera microphone, or None.

    `pactl list short sources` prints one source per line, name in the second
    column.  The camera's own monitor (its speaker feed) also carries the
    product name, so capture sources and monitors are separated rather than
    trusted by the match alone.
    """
    pactl = shutil.which("pactl")
    if pactl is None:
        return None
    try:
        listed = subprocess.run(
            [pactl, "list", "short", "sources"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if listed.returncode != 0:
        return None
    wanted = normalise(match)
    fallback: str | None = None
    for line in listed.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name = parts[1].strip()
        if not name or name.endswith(".monitor"):
            continue
        if wanted in normalise(name):
            # Prefer a real capture source over anything that merely mentions
            # the product; the camera exposes capture as `alsa_input.*`.
            if name.startswith("alsa_input.") or "input" in name:
                return name
            fallback = fallback or name
    return fallback


def sink_name(match: str = DEFAULT_SOURCE_MATCH) -> str | None:
    """The Pulse sink name of the camera's speaker, or None.

    This is the microphone's mirror image: the same USB device exposes
    `alsa_output.*` for playback and `alsa_input.*` for capture.  A monitor
    source is never a sink here, and an explicit `alsa_output` match wins over
    anything that merely mentions the product.
    """
    pactl = shutil.which("pactl")
    if pactl is None:
        return None
    try:
        listed = subprocess.run(
            [pactl, "list", "short", "sinks"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if listed.returncode != 0:
        return None
    wanted = normalise(match)
    fallback: str | None = None
    for line in listed.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name = parts[1].strip()
        if not name or name.endswith(".monitor"):
            continue
        if wanted in normalise(name):
            if name.startswith("alsa_output.") or "output" in name:
                return name
            fallback = fallback or name
    return fallback


def list_files(root: Path) -> list[AudioFile]:
    """Every recorded session under `<root>/audio/`, oldest start first."""
    base = root / AUDIO_DIR
    if not base.is_dir():
        return []
    found: list[AudioFile] = []
    for day in base.iterdir():
        if not day.is_dir():
            continue
        try:
            date = datetime.strptime(day.name, "%Y-%m-%d")
        except ValueError:
            continue
        for item in day.iterdir():
            matched = STAMP.match(item.name)
            if not matched or not item.is_file():
                continue
            hour, minute, second = (
                int(matched.group(1)[0:2]),
                int(matched.group(1)[2:4]),
                int(matched.group(1)[4:6]),
            )
            start = date.replace(hour=hour, minute=minute, second=second)
            found.append(AudioFile(item, start.timestamp()))
    return sorted(found, key=lambda item: item.start)


# How far past a session's last write a minute still counts as covered.  The
# recorder flushes every packet, so a live file's mtime trails the wall clock by
# about a second; more than this and the recording had stopped before the minute.
COVERAGE_SLACK = 120.0


def written_at(path: Path) -> float | None:
    """When the recorder last wrote `path`, or None when it cannot be read."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def slice_for(root: Path, moment: float) -> AudioSlice | None:
    """Audio covering `moment`, or None when no recording reaches it.

    The newest session that started at or before the moment is the only correct
    source: an older one would have to be assumed to continue past a restart.
    When nothing started before the moment, the first session that starts
    *within* the minute is still used with a negative offset — the recorder was
    starting up — and the muxer delays its sound rather than shifting it.

    How far a session reaches is read from its last write, not from its age: a
    file the recorder is still writing has an mtime at the wall clock, and one
    it stopped writing does not.  An age limit instead would be wrong in both
    directions — a session can legitimately span days, while a restart leaves a
    real gap inside the hour that must not borrow the previous file's sound.
    """
    files = list_files(root)
    candidates = [item for item in files if item.start <= moment]
    if candidates:
        latest = candidates[-1]
        written = written_at(latest.path)
        if written is None or written + COVERAGE_SLACK < moment:
            return None
        return AudioSlice(latest.path, moment - latest.start)
    if files and files[0].start - moment < 60:
        return AudioSlice(files[0].path, -(files[0].start - moment))
    return None


def recording_command(source: str, path: Path, bitrate: str, rate: int) -> list[str]:
    """ffmpeg command: one Pulse source to one continuously growing Opus file."""
    return [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "pulse",
        "-i",
        source,
        "-c:a",
        "libopus",
        "-b:a",
        bitrate,
        "-ar",
        str(rate),
        "-ac",
        "1",
        # The Ogg muxer buffers pages until it has ~32 KB, which at speech
        # bitrates is a minute or more: the file would look empty while it is
        # being written, and a crash would lose everything buffered.  Flushing
        # every packet keeps the recording readable at any moment.
        "-flush_packets",
        "1",
        "-f",
        "opus",
        "-y",
        str(path),
    ]


def capture_command(source: str, rate: int = LIVE_RATE, latency_ms: int = 50) -> list[str]:
    """`parec` straight from the camera microphone as raw PCM.

    `parec` writes as soon as a period is available and has no container
    buffering, which is what a call needs; the recorder uses ffmpeg because it
    stores Opus, but a live frame must not wait for a file to be flushed.
    """
    return [
        "parec",
        f"--device={source}",
        "--format=s16le",
        f"--rate={rate}",
        f"--channels={LIVE_CHANNELS}",
        f"--latency-msec={latency_ms}",
        "--raw",
        "--client-name=winnie-live",
    ]


def playback_command(sink: str, rate: int = LIVE_RATE, latency_ms: int = 50) -> list[str]:
    """`pacat` from raw PCM to the camera speaker."""
    return [
        "pacat",
        "--playback",
        f"--device={sink}",
        "--format=s16le",
        f"--rate={rate}",
        f"--channels={LIVE_CHANNELS}",
        f"--latency-msec={latency_ms}",
        "--raw",
        "--client-name=winnie-talk",
    ]


class AudioLink:
    """One live direction: a capture process to read, or a playback to write."""

    def __init__(self, proc: subprocess.Popen[bytes], name: str, kind: str) -> None:
        self.proc = proc
        self.name = name
        self.kind = kind
        self._closed = False
        self._lock = threading.Lock()

    def read(self, size: int = 4096) -> bytes:
        stdout = self.proc.stdout
        if stdout is None or self._closed:
            return b""
        try:
            return os.read(stdout.fileno(), size)
        except OSError:
            return b""

    def write(self, data: bytes) -> None:
        stdin = self.proc.stdin
        if stdin is None or self._closed or self.proc.poll() is not None:
            raise RuntimeError("audio playback stopped")
        try:
            stdin.write(data)
            stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise RuntimeError("audio playback stopped") from exc

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        proc = self.proc
        # Closing stdin is what lets `pacat` drain and exit; terminate is the
        # fallback for a process that is not reading.
        if proc.stdin is not None:
            with suppress(OSError):
                proc.stdin.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                with suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=2)
        if proc.stdout is not None:
            with suppress(OSError):
                proc.stdout.close()


class AudioRecorder:
    """One long-running ffmpeg process writing Opus until stopped."""

    def __init__(
        self,
        root: Path,
        source: str | None = None,
        bitrate: str = "24k",
        rate: int = 16000,
    ) -> None:
        self.root = root
        self.source = source
        self.bitrate = bitrate
        self.rate = rate
        self._proc: subprocess.Popen[bytes] | None = None
        self._path: Path | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    @property
    def path(self) -> Path | None:
        return self._path

    def start(self) -> Path:
        """Start recording; returns the file being written.

        Raises RuntimeError when no microphone matches, because that is a
        configuration fact the owner has to see, not something to retry blind.
        """
        with self._lock:
            if self.running and self._path is not None:
                return self._path
            if self.source is None:
                self.source = source_name()
            if self.source is None:
                raise RuntimeError("no camera microphone found")
            moment = datetime.now()
            folder = self.root / AUDIO_DIR / moment.strftime("%Y-%m-%d")
            folder.mkdir(parents=True, exist_ok=True)
            base = moment.strftime("%H%M%S")
            path = folder / f"{base}.opus"
            for counter in range(2, 100):
                if not path.exists():
                    break
                path = folder / f"{base}-{counter}.opus"
            self._proc = subprocess.Popen(
                recording_command(self.source, path, self.bitrate, self.rate),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._path = path
        log.info("audio recording %s -> %s", self.source, path)
        return path

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        path = self._path
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        if path is not None:
            try:
                if path.exists() and path.stat().st_size == 0:
                    # Nothing was captured (the microphone was busy or the
                    # device was gone); an empty file would make a clip look
                    # like it had audio for that minute.
                    path.unlink(missing_ok=True)
            except OSError:
                pass
        self._path = None
