"""The capture loop: own the camera, score frames, cut one file per minute.

The HTTP layer talks to this class; nothing else touches the device.  Muxing
runs on its own thread so a slow encode at a minute boundary never stalls
capture, and a failed encode parks its frames instead of losing them.
"""

from __future__ import annotations

import io
import json
import logging
import os
import queue
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import change
from .audio import (
    AudioLink,
    AudioRecorder,
    capture_command,
    playback_command,
    sink_name,
    slice_for,
    source_name,
)
from .config import Config
from .detect import activity
from .frames import CaptureStalled, FfmpegCapture, jpeg_size
from .retention import prune
from .segment import (
    Frame,
    MinuteSegment,
    day_summaries,
    entries_for_day,
    minute_start,
    read_index,
)

log = logging.getLogger("winnie_senses.roomd")


class AudioUnavailable(RuntimeError):
    """Live audio cannot start: monitoring is off, or the device is missing."""


class AudioBusy(RuntimeError):
    """Too many live audio links are already open."""


class RoomService:
    def __init__(self, config: Config) -> None:
        self.cfg = config
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # Wakes the retry sleep when the owner asks for the camera back, so the
        # switch answers in milliseconds instead of after `retry_seconds`.
        self._wake = threading.Event()
        self._release_requested = False
        self._paused_until: float | None = None
        # The capture currently in flight, so `release()` can interrupt a
        # frame stream that is blocked on a camera which has stopped talking.
        self._capture: FfmpegCapture | None = None

        self._capture_thread: threading.Thread | None = None
        self._audio_thread: threading.Thread | None = None
        self._mux_thread: threading.Thread | None = None
        self._retention_thread: threading.Thread | None = None
        self._detect_thread: threading.Thread | None = None
        self._mux_queue: queue.Queue[tuple[MinuteSegment, bool, bool] | None] = queue.Queue()

        self._latest_jpeg: bytes | None = None
        self._segment: MinuteSegment | None = None
        self._minute: datetime | None = None
        # Whether the first frame of the current capture session was compared
        # with the requested size; ffmpeg reports no error when the driver
        # picks a different mode, so the frame itself is the only witness.
        self._size_checked = False
        # First evaluated frame of the current minute: written as the segment's
        # anchor so a file starts at :00 even when the first change is later.
        self._minute_anchor: tuple[datetime, float, bytes] | None = None
        # Highest people count the detector reported during the open minute.
        self._minute_people = 0
        # "running" means frames are actually arriving, not just that a child
        # process was spawned: a dead camera exits ffmpeg immediately and must
        # not flap running/error on every retry.
        self._saw_frames = False
        self._logged_state: tuple[str | None, str | None] = (None, None)
        self._last_signature = None
        self._last_eval = 0.0
        self._started_at = time.time()

        # Audio: on by default, off when the persisted flag says so, and tied to
        # monitoring — turning the camera off must also stop the microphone.
        self._audio_enabled = config.record_audio
        self._recorder: AudioRecorder | None = None
        self._audio_status: str | None = None
        # Live links are separate from the recorder: a listener and a talk
        # stream each own a subprocess, and `release()` must cut all of them.
        self._audio_links: set[AudioLink] = set()
        self._audio_links_lock = threading.Lock()
        self._audio_slots = threading.BoundedSemaphore(
            max(1, config.live_audio_streams)
        )

        self._state: dict = {
            "camera": "starting",
            "device": config.device,
            # What the recorded files are; the console shows this.
            "resolution": f"{config.store_size[0]}x{config.store_size[1]}",
            # What is asked of the camera, and what it actually delivers once
            # a frame has arrived (the two differ when the driver substitutes).
            "capture_resolution": f"{config.width}x{config.height}",
            "capture_resolution_actual": None,
            "target_fps": config.target_fps,
            "change_threshold": config.change_threshold,
            "frames_seen": 0,
            "frames_scored": 0,
            "frames_kept": 0,
            "last_score": None,
            "last_frame_at": None,
            "minutes_static": 0,
            "minutes_saved": 0,
            "minutes_dropped": 0,
            "minutes_failed": 0,
            "retention_days": config.retention_days,
            "last_prune": None,
            "detect": "off",
            "detect_model": str(config.detect_model),
            "detect_confidence": config.detect_confidence,
            "masks": [list(mask) for mask in config.masks],
            "detect_error": None,
            "people": None,
            "objects": [],
            "activity": None,
            "detect_at": None,
            "detect_ms": None,
            "last_saved": None,
            "last_error": None,
            "paused_until": None,
            "audio": "off",
            "audio_source": None,
            "audio_sink": None,
            "audio_streams": 0,
            "audio_file": None,
            "audio_error": None,
            "record_audio": config.record_audio,
            "started_at": datetime.fromtimestamp(self._started_at).isoformat(),
        }

    # ---- lifecycle -----------------------------------------------------

    def start(self) -> None:
        self.cfg.out_dir.mkdir(parents=True, exist_ok=True)
        self._adopt_paused_flag()
        self._adopt_audio_flag()
        self._capture_thread = threading.Thread(
            target=self._capture_loop, name="roomd-capture", daemon=True
        )
        self._capture_thread.start()
        self._audio_thread = threading.Thread(
            target=self._audio_loop, name="roomd-audio", daemon=True
        )
        self._audio_thread.start()
        self._mux_thread = threading.Thread(
            target=self._mux_loop, name="roomd-mux", daemon=True
        )
        self._mux_thread.start()
        self._retention_thread = threading.Thread(
            target=self._retention_loop, name="roomd-retention", daemon=True
        )
        self._retention_thread.start()
        self._detect_thread = threading.Thread(
            target=self._detect_loop, name="roomd-detect", daemon=True
        )
        self._detect_thread.start()
        log.info(
            "capturing %s at %dx%d, recording at %dx%d, %s fps, threshold %.1f, out %s",
            self.cfg.device,
            self.cfg.width,
            self.cfg.height,
            *self.cfg.store_size,
            self.cfg.target_fps,
            self.cfg.change_threshold,
            self.cfg.out_dir,
        )

    def stop(self) -> None:
        self._stop.set()
        self._release_requested = True
        self._wake.set()
        if self._audio_thread is not None:
            self._audio_thread.join(timeout=5)
            self._audio_thread = None
        self._close_all_audio_links()
        self._stop_recorder()
        capture = self._capture
        if capture is not None:
            capture.stop()
        if self._capture_thread is not None:
            self._capture_thread.join(timeout=5)
            self._capture_thread = None
        self._close_minute(complete=False)
        self._mux_queue.put(None)
        if self._mux_thread is not None:
            self._mux_thread.join(timeout=30)
            self._mux_thread = None
        if self._retention_thread is not None:
            self._retention_thread.join(timeout=10)
            self._retention_thread = None
        if self._detect_thread is not None:
            self._detect_thread.join(timeout=10)
            self._detect_thread = None
        self._set_camera("stopped")
        log.info("stopped")

    # ---- control -------------------------------------------------------

    def _paused_flag(self) -> Path:
        return self.cfg.out_dir / "paused"

    def _adopt_paused_flag(self) -> bool:
        """Resume "monitoring off" after a restart.

        Off is a privacy decision, so it has to outlive the process: without
        this, a crash or `systemctl restart` would silently start recording
        again while the owner believes the camera is off.
        """
        flag = self._paused_flag()
        if not flag.exists():
            return False
        with self._lock:
            self._paused_until = float("inf")
            self._state["paused_until"] = None
        log.info("monitoring is off: paused flag present")
        return True

    # ---- audio ---------------------------------------------------------

    def _audio_flag(self) -> Path:
        return self.cfg.out_dir / "audio-off"

    def _adopt_audio_flag(self) -> bool:
        """Resume "recording off" after a restart.

        Whether the microphone is recorded is a privacy decision the owner
        made, so it has to outlive the process for the same reason the paused
        flag does.  Absence of the flag means on: recording is the default.
        """
        if not self._audio_flag().exists():
            return False
        self._audio_enabled = False
        with self._lock:
            self._state["record_audio"] = False
            self._state["audio"] = "off"
        log.info("audio recording is off: audio-off flag present")
        return True

    def set_audio(self, enabled: bool) -> dict:
        """Turn continuous audio recording on or off, now and after a restart."""
        self._audio_enabled = bool(enabled)
        with self._lock:
            self._state["record_audio"] = self._audio_enabled
        try:
            if self._audio_enabled:
                self._audio_flag().unlink(missing_ok=True)
            else:
                self.cfg.out_dir.mkdir(parents=True, exist_ok=True)
                self._audio_flag().touch()
        except OSError as exc:
            log.warning("cannot persist the audio flag: %s", exc)
        if not self._audio_enabled:
            self._stop_recorder()
        log.info("audio recording %s", "on" if self._audio_enabled else "off")
        return self.state()

    def audio_slice(self, moment: float):
        """The recorded audio covering `moment`, or None when there is none."""
        return slice_for(self.cfg.out_dir, moment)

    def open_live_audio(self) -> AudioLink:
        """Start one microphone listener, or raise why it cannot start."""
        return self._open_audio("live")

    def open_talk_audio(self) -> AudioLink:
        """Start one speaker writer, or raise why it cannot start."""
        return self._open_audio("talk")

    def _open_audio(self, kind: str) -> AudioLink:
        if self._monitoring_paused():
            raise AudioUnavailable("monitoring is off")

        if kind == "live":
            source = (
                self.cfg.audio_source
                or (self._recorder.source if self._recorder is not None else None)
                or source_name(self.cfg.audio_source_match)
            )
            if source is None:
                raise AudioUnavailable("camera microphone not found")
            command = capture_command(source, self.cfg.audio_rate)
            name = source
        else:
            sink = self.cfg.audio_sink or sink_name(self.cfg.audio_sink_match)
            if sink is None:
                raise AudioUnavailable("camera speaker not found")
            command = playback_command(sink, self.cfg.audio_rate)
            name = sink

        if shutil.which(command[0]) is None:
            raise AudioUnavailable(f"{command[0]} is not installed")
        if not self._audio_slots.acquire(blocking=False):
            raise AudioBusy("too many live audio streams")

        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE if kind == "talk" else subprocess.DEVNULL,
                stdout=subprocess.PIPE if kind == "live" else subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            self._audio_slots.release()
            raise AudioUnavailable(f"cannot start {command[0]}: {exc}") from exc

        link = AudioLink(proc, name, kind)
        with self._audio_links_lock:
            self._audio_links.add(link)
            count = len(self._audio_links)
        self._set(
            audio_streams=count,
            **({"audio_source": name} if kind == "live" else {"audio_sink": name}),
        )

        # A release can land between the pause check and the registration.  The
        # second check closes the process instead of leaving a microphone open
        # after the owner turned monitoring off.
        if self._monitoring_paused():
            self.close_audio_link(link)
            raise AudioUnavailable("monitoring is off")
        return link

    def close_audio_link(self, link: AudioLink) -> None:
        with self._audio_links_lock:
            if link not in self._audio_links:
                return
            self._audio_links.discard(link)
            count = len(self._audio_links)
        try:
            link.close()
        finally:
            self._audio_slots.release()
            self._set(audio_streams=count)

    def _close_all_audio_links(self) -> None:
        with self._audio_links_lock:
            links = list(self._audio_links)
        for link in links:
            self.close_audio_link(link)

    def _audio_loop(self) -> None:
        """Keep one continuous recording alive while monitoring is on.

        Continuous is the requirement: there is no voice-activity gate and no
        per-event clip here.  What is *not* invented is silence — a gap caused
        by a restart stays a gap and is reported, because a minute that was not
        recorded must not play back as a quiet room.
        """
        while not self._stop.is_set():
            paused = self._pause_remaining() is not None
            if paused or not self._audio_enabled:
                self._stop_recorder()
                self._set_audio("off")
                self._stop.wait(0.5)
                continue
            try:
                recorder = self._ensure_recorder()
            except Exception as exc:  # no microphone, no permission, ...
                self._set_audio("error", error=str(exc))
                self._stop_recorder()
                self._stop.wait(5.0)
                continue
            if not recorder.running:
                self._set_audio("error", error="recorder exited")
                self._stop_recorder()
                self._stop.wait(self.cfg.retry_seconds)
                continue
            if self._recorder_day_changed(recorder):
                # A clip finds its sound by the minute's own day, and retention
                # deletes a day directory whole.  One file that keeps growing
                # past midnight would be removed with its first day while the
                # later days still needed it, so the session ends at midnight
                # and the next minute opens the next day's file.
                self._stop_recorder()
                self._stop.wait(0.2)
                continue
            self._set_audio("recording")
            self._stop.wait(1.0)

    @staticmethod
    def _recorder_day_changed(recorder: AudioRecorder) -> bool:
        """Whether `recorder` is still writing into today's day directory."""
        path = recorder.path
        if path is None:
            return False
        return path.parent.name != datetime.now().strftime("%Y-%m-%d")

    def _ensure_recorder(self) -> AudioRecorder:
        recorder = self._recorder
        if recorder is None or not recorder.running:
            recorder = AudioRecorder(
                self.cfg.out_dir,
                source=self.cfg.audio_source,
                bitrate=self.cfg.audio_bitrate,
                rate=self.cfg.audio_rate,
            )
            recorder.start()
            self._recorder = recorder
        return recorder

    def _stop_recorder(self) -> None:
        recorder, self._recorder = self._recorder, None
        if recorder is not None:
            recorder.stop()
            # Publish it here, not when the loop next wakes: a control request
            # answers from this state, and "monitoring off" must not come back
            # with a reply that still says the microphone is recording.
            self._set_audio("off")

    def _set_audio(self, status: str, error: str | None = None) -> None:
        with self._lock:
            changed = self._audio_status != (status, error)
            self._audio_status = (status, error)
            self._state["audio"] = status
            if status == "recording":
                self._state["audio_error"] = None
            elif error is not None:
                self._state["audio_error"] = error
            recorder = self._recorder
            if recorder is not None and recorder.path is not None:
                self._state["audio_source"] = recorder.source
                try:
                    self._state["audio_file"] = str(
                        recorder.path.relative_to(self.cfg.out_dir)
                    )
                except ValueError:
                    self._state["audio_file"] = str(recorder.path)
        if not changed:
            return
        if status == "error":
            log.warning("audio error: %s", error or "unknown")
        else:
            log.info("audio %s", status)

    def release(self, seconds: float | None = None) -> dict:
        """Let go of the device so another application can use the camera.

        "Off" is a promise about the device, not a flag: the frame stream is
        interrupted here and ffmpeg is stopped before this returns, so a camera
        that stopped answering cannot keep the privacy switch from working.
        The capture loop then reports `paused` on its own.
        """
        with self._lock:
            self._paused_until = (
                time.time() + seconds if seconds else float("inf")
            )
            until = (
                None
                if seconds is None
                else datetime.fromtimestamp(self._paused_until).isoformat()
            )
            self._state["paused_until"] = until
        if seconds is None:
            # No timeout means the owner switched monitoring off, not that
            # another application borrowed the camera.
            try:
                self.cfg.out_dir.mkdir(parents=True, exist_ok=True)
                self._paused_flag().touch()
            except OSError as exc:
                log.warning("cannot persist the paused flag: %s", exc)
        # The two ways a frame stream can be waiting: for a frame that is not
        # coming, or for the process to be stopped.
        self._release_requested = True
        self._wake.set()
        # The microphone is a privacy switch too: drop it before answering.
        self._close_all_audio_links()
        self._stop_recorder()
        capture = self._capture
        if capture is not None:
            # Sets the cancellation the frame stream waits on and kills ffmpeg,
            # so the device is free before this returns.
            capture.stop()
        # The capture loop reports `paused` when the stream comes back, which is
        # now a fraction of a second.  Wait briefly for it so the reply agrees
        # with the loop, then answer for the device itself: it has been released
        # either way, and the owner's switch must never look like it failed.
        deadline = time.time() + 1.0
        while time.time() < deadline and self.state().get("camera") != "paused":
            time.sleep(0.02)
        self._set_camera("paused")
        log.info("camera released (seconds=%s)", seconds)
        return self.state()

    def resume(self) -> dict:
        with self._lock:
            self._paused_until = None
            self._state["paused_until"] = None
        try:
            self._paused_flag().unlink(missing_ok=True)
        except OSError as exc:
            log.warning("cannot clear the paused flag: %s", exc)
        self._release_requested = False
        self._set_camera("starting")
        log.info("camera resumed")
        return self.state()

    # ---- reads ---------------------------------------------------------

    def state(self) -> dict:
        with self._lock:
            data = dict(self._state)
        segment = self._segment
        data["segment_frames"] = len(segment.frames) if segment is not None else 0
        data["segment_minute"] = segment.start.isoformat() if segment is not None else None
        try:
            data["disk_free_bytes"] = shutil.disk_usage(self.cfg.out_dir).free
        except OSError:
            data["disk_free_bytes"] = None
        return data

    def snapshot(self, max_age: float | None = None) -> bytes | None:
        """The newest frame, or `None` when it is older than `max_age`.

        A frame is kept after the camera stops talking, which is useful for a
        thumbnail and dishonest for a live view: the console polls this route
        and would otherwise show the moment of the outage forever while the
        badge says the camera is running.
        """
        jpeg = self._latest_jpeg
        if jpeg is None or max_age is None:
            return jpeg
        with self._lock:
            stamp = self._state.get("last_frame_at")
        try:
            age = datetime.now() - datetime.fromisoformat(stamp) if stamp else None
        except (TypeError, ValueError):
            return None
        if age is None or age.total_seconds() > max_age:
            return None
        return jpeg

    def segments(self, limit: int = 50, day: str | None = None) -> list[dict]:
        if day:
            return entries_for_day(self.cfg.out_dir, day, limit)
        return read_index(self.cfg.out_dir, limit)

    def segment_start(self, day: str, name: str) -> float | None:
        """Wall clock of a segment's first frame, for the burned clip clock.

        The index is the only place that says *when* the first frame happened:
        a daemon that started mid-minute writes `HHMM.mkv` whose first frame can
        be up to 59 s later than the name says.  The scan runs backwards because
        the index is append-only, so today's clips are found in a few lines.
        A file the index does not know still gets a minute-accurate clock from
        its name rather than none.
        """
        index = self.cfg.out_dir / "index.jsonl"
        if index.exists():
            for line in reversed(index.read_text(encoding="utf-8").splitlines()):
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if Path(str(entry.get("file", ""))).name != name:
                    continue
                for key in ("first_frame", "start"):
                    value = entry.get(key)
                    if not value:
                        continue
                    try:
                        return datetime.fromisoformat(str(value)).timestamp()
                    except ValueError:
                        continue
                break
        try:
            moment = datetime.strptime(f"{day} {Path(name).stem[:4]}", "%Y-%m-%d %H%M")
        except ValueError:
            return None
        return moment.timestamp()

    def days(self) -> list[dict]:
        return day_summaries(self.cfg.out_dir)

    # ---- capture loop --------------------------------------------------

    def _capture_loop(self) -> None:
        try:
            while not self._stop.is_set():
                # A wake set while parked in the paused branch must not shorten
                # the next retry backoff into a busy loop.
                self._wake.clear()
                remaining = self._pause_remaining()
                if remaining is not None:
                    if remaining <= 0:
                        self.resume()
                        continue
                    self._set_camera("paused")
                    self._stop.wait(min(0.2, remaining))
                    continue
                self._capture_once()
        except Exception as exc:
            # This thread *is* the control path: `release()` waits for it to
            # report `paused`.  Dying here leaves the daemon unable to turn the
            # camera off while `/state` still says `running`, which is exactly
            # the state that made "turn off monitoring" do nothing.
            log.exception("capture thread stopped: %s", exc)
            self._set_camera("error", error=f"capture thread stopped: {exc}")

    def _pause_remaining(self) -> float | None:
        with self._lock:
            if self._paused_until is None:
                return None
            return self._paused_until - time.time()

    def _monitoring_paused(self) -> bool:
        """True while the owner's off switch is in force.

        A temporary release keeps `_paused_until` in the past for the moment
        between expiry and the capture loop's `resume()`.  That is not "off",
        and refusing a listener then would make the switch look stuck.
        """
        remaining = self._pause_remaining()
        return remaining is not None and remaining > 0

    def _capture_once(self) -> None:
        capture = FfmpegCapture(
            self.cfg.device,
            self.cfg.width,
            self.cfg.height,
            frame_timeout=self.cfg.frame_timeout,
        )
        self._capture = capture
        try:
            try:
                capture.start()
            except OSError as exc:
                self._set_camera("error", error=f"cannot start capture: {exc}")
                self._wake.wait(self.cfg.retry_seconds)
                self._wake.clear()
                return
            self._saw_frames = False
            self._size_checked = False
            stalled = False
            try:
                for ts, jpeg in capture.frames():
                    if self._stop.is_set() or self._release_requested:
                        break
                    self._on_frame(ts, jpeg)
            except CaptureStalled as exc:
                # The pipe is open but the device went quiet: stop ffmpeg and
                # let the retry loop open the camera again.
                stalled = True
                self._set(last_error=str(exc))
            except Exception as exc:  # a broken pipe must not kill the daemon
                self._set(last_error=f"capture stream: {exc}")
            finally:
                # Outside the exception handling above: a `stop()` that fails
                # must reach the capture loop's handler, not be swallowed here.
                capture.stop()
                if self._capture is capture:
                    self._capture = None

            if self._release_requested:
                self._release_requested = False
                self._set_camera("paused")
                return
            if self._stop.is_set():
                return
            if stalled:
                with self._lock:
                    detail = self._state.get("last_error")
                self._set_camera("error", error=detail or "capture stalled")
            else:
                self._set_camera(
                    "error",
                    error=capture.stderr_text() or "capture process exited",
                )
            self._wake.wait(self.cfg.retry_seconds)
            self._wake.clear()
        finally:
            if self._capture is capture:
                self._capture = None

    def _on_frame(self, ts: float, jpeg: bytes) -> None:
        self._latest_jpeg = jpeg
        if not self._saw_frames:
            self._saw_frames = True
            self._set_camera("running")
        if not self._size_checked:
            self._size_checked = True
            self._check_capture_size(jpeg)
        self._inc("frames_seen")
        self._set(last_frame_at=datetime.fromtimestamp(ts).isoformat())

        period = 1.0 / self.cfg.target_fps
        if ts - self._last_eval < period:
            return
        self._last_eval = ts
        try:
            signature = change.signature(jpeg)
        except Exception as exc:
            self._set(last_error=f"cannot decode frame: {exc}")
            return

        minute = minute_start(ts)
        if self._minute is not None and minute != self._minute:
            self._close_minute()
            self._minute_anchor = None
            self._minute_people = 0
        self._minute = minute
        # Detection lags capture, so sample its latest count at frame rate and
        # keep the maximum: a history row reports the busiest moment, not
        # whoever happened to be in the last frame before the minute closed.
        with self._lock:
            people_now = self._state.get("people") or 0
        if people_now > self._minute_people:
            self._minute_people = people_now
        if self._minute_anchor is None:
            # Label the anchor with the exact minute mark when we were already
            # watching, so a complete file is exactly 60.0 s.  A daemon that
            # started mid-minute keeps the real capture time, which the closing
            # code uses to decide that the minute was not fully observed.
            offset = ts - minute.timestamp()
            anchor_ts = minute.timestamp() if offset <= period else ts
            self._minute_anchor = (minute, anchor_ts, jpeg)

        previous = self._last_signature
        if previous is None:
            # The first frame is a baseline, not an event: a daemon that starts
            # in a still room must not write a file merely for having started.
            self._last_signature = signature
            self._inc("frames_scored")
            self._set(last_score=0.0)
            return
        current = change.score(previous, signature)
        self._inc("frames_scored")
        self._set(last_score=round(current, 2))

        if current < self.cfg.change_threshold:
            return
        segment = self._segment
        if segment is None:
            segment = MinuteSegment(
                minute,
                self.cfg.out_dir,
                period,
                store_width=self.cfg.store_size[0],
                store_height=self.cfg.store_size[1],
            )
            anchor = self._minute_anchor
            if anchor is not None and anchor[0] == minute and anchor[1] < ts:
                segment.add(Frame(anchor[1], anchor[2], 0.0))
            self._segment = segment
        segment.add(Frame(ts, jpeg, current))
        self._last_signature = signature
        self._inc("frames_kept")

    def _check_capture_size(self, jpeg: bytes) -> None:
        """Record the size the device delivered, and complain when it differs.

        `-video_size` is a request.  This camera answers 960x720 with
        1280x720 — a 16:9 frame, though 960x720 is 4:3, which also shifts
        every normalised mask.  Nothing in ffmpeg's output says so, so the
        first frame is measured instead.
        """
        size = jpeg_size(jpeg)
        if size is None:
            return
        width, height = size
        self._set(capture_resolution_actual=f"{width}x{height}")
        if (width, height) != (self.cfg.width, self.cfg.height):
            log.warning(
                "camera delivered %dx%d, not the requested %dx%d: the driver "
                "picked the nearest mode it supports",
                width,
                height,
                self.cfg.width,
                self.cfg.height,
            )

    def _close_minute(self, complete: bool = True) -> None:
        segment, self._segment = self._segment, None
        anchor = self._minute_anchor
        if segment is None or segment.empty:
            # A quiet minute still gets a slot on the timeline: one frame held
            # for the whole minute.  It is only written when the minute was
            # observed from its start, and when we have that frame at all.
            covered = (
                anchor is not None
                and self._minute is not None
                and anchor[0] == self._minute
                and anchor[1] - self._minute.timestamp() < 1.0
            )
            if complete and covered:
                placeholder = MinuteSegment(
                    self._minute,
                    self.cfg.out_dir,
                    1.0 / self.cfg.target_fps,
                    people=self._minute_people,
                    store_width=self.cfg.store_size[0],
                    store_height=self.cfg.store_size[1],
                )
                placeholder.add(Frame(anchor[1], anchor[2], 0.0))
                self._mux_queue.put((placeholder, True, True))
            else:
                self._inc("minutes_dropped")
            return
        # A daemon that started mid-minute never saw the beginning, so that
        # first file must not claim to cover the whole minute.
        covered = segment.frames[0].ts - segment.start.timestamp() < 1.0
        segment.people = self._minute_people
        self._mux_queue.put((segment, complete and covered, False))

    # ---- detection -----------------------------------------------------

    def _detect_loop(self) -> None:
        if not self.cfg.detect:
            self._set(detect="off")
            return
        model = self.cfg.detect_model
        if not model.exists():
            self._set(detect="unavailable", detect_error=f"model not found: {model}")
            log.warning("detection disabled: %s not found", model)
            return
        try:
            from .detect import Detector

            detector = Detector(
                model,
                confidence=self.cfg.detect_confidence,
                threads=max(1, min(4, os.cpu_count() or 1)),
                masks=self.cfg.masks,
            )
        except Exception as exc:  # missing onnxruntime, bad model, ...
            self._set(detect="error", detect_error=f"cannot load detector: {exc}")
            log.warning("detection disabled: %s", exc)
            return
        self._set(detect="running", detect_error=None)
        log.info("detector loaded: %s", model)
        while not self._stop.is_set():
            started = time.time()
            jpeg = self._latest_jpeg
            if jpeg is None:
                self._stop.wait(0.2)
                continue
            try:
                from PIL import Image

                detections = detector.detect(Image.open(io.BytesIO(jpeg)))
            except Exception as exc:  # a bad frame must not kill the daemon
                self._set(detect="error", detect_error=f"detect failed: {exc}")
                self._stop.wait(self.cfg.detect_interval)
                continue
            people = sum(1 for item in detections if item.label == "person")
            objects = [
                {
                    "label": item.label,
                    "confidence": round(item.confidence, 2),
                    "box": [round(value) for value in item.box],
                }
                for item in detections
            ]
            with self._lock:
                motion = self._state.get("last_score")
            self._set(
                detect="running",
                people=people,
                objects=objects,
                activity=activity(people, motion),
                detect_at=datetime.now().isoformat(timespec="seconds"),
                detect_ms=round((time.time() - started) * 1000),
            )
            self._stop.wait(self.cfg.detect_interval)

    # ---- retention -----------------------------------------------------

    def _retention_loop(self) -> None:
        while not self._stop.is_set():
            try:
                stats = prune(self.cfg.out_dir, self.cfg.retention_days)
                self._set(last_prune=stats)
                if stats["removed_days"]:
                    log.info(
                        "retention removed %s (%.1f MB), pruned %d index lines",
                        stats["removed_days"],
                        stats["removed_bytes"] / 1e6,
                        stats["pruned_index"],
                    )
            except Exception as exc:  # a broken prune must not kill the daemon
                self._set(last_error=f"retention failed: {exc}")
            self._stop.wait(3600.0)

    # ---- muxing --------------------------------------------------------

    def _mux_loop(self) -> None:
        while True:
            item = self._mux_queue.get()
            if item is None:
                return
            segment, complete, static = item
            try:
                entry = segment.finalize(complete=complete, static=static)
            except Exception as exc:
                self._inc("minutes_failed")
                self._set(last_error=f"mux failed: {exc}")
                log.warning("mux failed for %s: %s", segment.start, exc)
                continue
            if entry is not None:
                self._inc("minutes_static" if static else "minutes_saved")
                self._set(last_saved=entry["file"])
                log.info(
                    "saved %s (%d frames, %.1f KB, max score %.1f%s)",
                    entry["file"],
                    entry["frames"],
                    entry["bytes"] / 1024,
                    entry["max_score"],
                    ", placeholder" if static else "",
                )

    # ---- state helpers -------------------------------------------------

    def _set(self, **values) -> None:
        with self._lock:
            self._state.update(values)

    def _set_camera(self, camera: str, error: str | None = None) -> None:
        """Set the camera state and log only when it changes.

        The retry loop can fail once every couple of seconds for hours; one line
        per transition keeps the log honest without flooding it, and makes an
        outage visible after the fact.
        """
        with self._lock:
            self._state["camera"] = camera
            if camera == "running":
                self._state["last_error"] = None
            elif error is not None:
                self._state["last_error"] = error
            current_error = self._state.get("last_error")
            # A camera that stays unplugged retries forever with the same
            # message; log the pair once, not once per retry.
            changed = (camera, current_error) != self._logged_state
            self._logged_state = (camera, current_error)
        if not changed:
            return
        if camera == "running":
            log.info("camera running")
        elif camera == "error":
            log.warning("camera error: %s", current_error or "unknown")
        else:
            log.info("camera %s", camera)

    def _inc(self, key: str, amount: int = 1) -> None:
        with self._lock:
            self._state[key] = self._state.get(key, 0) + amount
