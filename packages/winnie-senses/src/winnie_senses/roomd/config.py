"""Settings for the room capture daemon."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    device: str = "/dev/video0"
    # Capture size: what is asked of the camera, not what it must return.  The
    # V4L2 driver answers with the nearest mode it supports and says nothing,
    # so the service compares the first frame with this request and warns on a
    # mismatch.  That is how a 960x720 request silently became 1280x720 — a
    # 16:9 picture where the normalised masks assume 4:3.  1280x960 is this
    # camera's native 4:3 mode and the sharpest frame it produces.
    width: int = 1280
    height: int = 960
    # Recorded size: the muxer downscales the capture frame to this.  Recording
    # above it keeps real sensor detail, while storing at 960x720 (2.25x the
    # pixels of the old 640x480, and still 4:3) costs ~2.4x the bytes instead
    # of the ~5.5x that recording 1280x960 whole would.  Both 0 means "store
    # the capture size unchanged".
    store_width: int = 960
    store_height: int = 720
    # Frames considered per second; the device itself may run faster.
    target_fps: float = 3.0
    # Mean absolute difference (0..255) at which a frame counts as a change.
    # A still room measures ~0.5 with no motion and ~1.6 with a seated
    # person shifting; walking scores 10-30.  3.0 sits above the quiet
    # band and below real movement.
    change_threshold: float = 3.0
    out_dir: Path = Path("data/camera")
    bind: str = "127.0.0.1"
    port: int = 8077
    retry_seconds: float = 2.0
    # Reopen the device when it stays silent this long.  A UVC camera can drop
    # off the bus without closing ffmpeg's pipe; without a watchdog the daemon
    # would claim `running` while recording nothing.
    frame_timeout: float = 10.0
    # Delete segment days older than this many calendar days (0 = keep forever).
    retention_days: int = 30
    # Detection (P1): NanoDet-Plus over onnxruntime, one evaluated frame a second.
    detect: bool = True
    detect_model: Path = Path("data/models/nanodet.onnx")
    detect_interval: float = 1.0
    detect_confidence: float = 0.4
    # Normalised (x1, y1, x2, y2) rectangles where detections are ignored; the
    # bed is the first one.  A detection counts as inside when its centre is.
    masks: tuple[tuple[float, float, float, float], ...] = ()
    # Audio (default on).  The camera's microphone records continuously while
    # monitoring is on; the playback clip gets the 60 s slice for its minute.
    # Turned off by a persisted `audio-off` flag or the console switch, never
    # by voice-activity gating: a minute either has audio or it does not.
    record_audio: bool = True
    # Explicit Pulse source; None means "find the camera microphone by name".
    audio_source: str | None = None
    audio_source_match: str = "2K USB Camera"
    # The camera's own speaker, used only for a live call.  It is a different
    # Pulse object from the microphone: the mic is `alsa_input.*`, the speaker
    # `alsa_output.*`, and the lookup must never pick the output's monitor.
    audio_sink: str | None = None
    audio_sink_match: str = "2K USB Camera"
    # 24 kbit/s mono Opus is about 0.26 GB/day — the owner accepted the storage.
    audio_bitrate: str = "24k"
    audio_rate: int = 16000
    # Each live listener and each talk stream holds a subprocess and a Pulse
    # connection.  Four is enough for two phones in a call plus a listener, and
    # it bounds what a runaway client can spawn.
    live_audio_streams: int = 4

    def __post_init__(self) -> None:
        for name in ("width", "height"):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} must be positive, got {value}")
        if bool(self.store_width) != bool(self.store_height):
            raise ValueError("store_width and store_height must both be set or both be 0")
        if self.store_width:
            # The stored frames are encoded as yuv420p, which needs even sides.
            for name in ("store_width", "store_height"):
                value = getattr(self, name)
                if value % 2:
                    raise ValueError(f"{name} must be even for yuv420p, got {value}")

    @property
    def store_size(self) -> tuple[int, int]:
        """The recorded frame size; the capture size when it is not set."""
        if not self.store_width:
            return (self.width, self.height)
        return (self.store_width, self.store_height)

    def as_dict(self) -> dict:
        return {
            "device": self.device,
            "width": self.width,
            "height": self.height,
            "store_width": self.store_width,
            "store_height": self.store_height,
            "target_fps": self.target_fps,
            "change_threshold": self.change_threshold,
            "out_dir": str(self.out_dir),
            "bind": self.bind,
            "port": self.port,
            "frame_timeout": self.frame_timeout,
            "retention_days": self.retention_days,
            "detect": self.detect,
            "detect_model": str(self.detect_model),
            "detect_interval": self.detect_interval,
            "detect_confidence": self.detect_confidence,
            "masks": [list(mask) for mask in self.masks],
            "record_audio": self.record_audio,
            "audio_source": self.audio_source,
            "audio_source_match": self.audio_source_match,
            "audio_sink": self.audio_sink,
            "audio_sink_match": self.audio_sink_match,
            "audio_bitrate": self.audio_bitrate,
            "audio_rate": self.audio_rate,
            "live_audio_streams": self.live_audio_streams,
        }
