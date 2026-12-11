"""Command line entry point for `winnie-roomd` / `python -m winnie_senses.roomd`."""

from __future__ import annotations

import argparse
import logging
import signal
import threading
from pathlib import Path

from .api import make_server
from .config import Config
from .service import RoomService


def _mask(value: str) -> tuple[float, float, float, float]:
    parts = [float(part) for part in value.split(",")]
    if len(parts) != 4 or not all(0.0 <= part <= 1.0 for part in parts):
        raise argparse.ArgumentTypeError("expected x1,y1,x2,y2 in 0..1")
    return tuple(parts)  # type: ignore[return-value]


def build_parser() -> argparse.ArgumentParser:
    # Defaults come from Config so a flag and the dataclass cannot drift apart.
    defaults = Config()
    parser = argparse.ArgumentParser(
        prog="winnie-roomd",
        description="Capture the room camera at 3 fps, keeping one video per changed minute.",
    )
    parser.add_argument(
        "--device", default=defaults.device, help="V4L2 device (default: %(default)s)"
    )
    parser.add_argument("--width", type=int, default=defaults.width)
    parser.add_argument("--height", type=int, default=defaults.height)
    parser.add_argument(
        "--store-width",
        type=int,
        default=defaults.store_width,
        help="recorded width, downscaled from the capture frame (0 = no scaling)",
    )
    parser.add_argument(
        "--store-height",
        type=int,
        default=defaults.store_height,
        help="recorded height, downscaled from the capture frame (0 = no scaling)",
    )
    parser.add_argument(
        "--target-fps",
        type=float,
        default=defaults.target_fps,
        help="frames evaluated per second",
    )
    parser.add_argument(
        "--change-threshold",
        type=float,
        default=defaults.change_threshold,
        help="mean absolute difference (0-255) that counts as a change",
    )
    parser.add_argument("--out-dir", type=Path, default=defaults.out_dir)
    parser.add_argument("--bind", default=defaults.bind)
    parser.add_argument("--port", type=int, default=defaults.port)
    parser.add_argument(
        "--frame-timeout",
        type=float,
        default=defaults.frame_timeout,
        help="reopen the device after this many seconds without a frame",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=defaults.retention_days,
        help="delete segments older than N days (0 = keep forever)",
    )
    parser.add_argument(
        "--duration", type=float, default=0.0, help="stop after N seconds (0 = forever)"
    )
    parser.add_argument(
        "--detect",
        action=argparse.BooleanOptionalAction,
        default=defaults.detect,
        help="run person/object detection on the live stream",
    )
    parser.add_argument(
        "--detect-model", type=Path, default=defaults.detect_model
    )
    parser.add_argument(
        "--detect-interval",
        type=float,
        default=defaults.detect_interval,
        help="seconds between detector runs",
    )
    parser.add_argument(
        "--detect-confidence",
        type=float,
        default=defaults.detect_confidence,
        help="minimum detection confidence",
    )
    parser.add_argument(
        "--mask",
        action="append",
        type=_mask,
        metavar="X1,Y1,X2,Y2",
        help="normalised rectangle to ignore (repeatable; e.g. the bed)",
    )
    parser.add_argument(
        "--record-audio",
        action=argparse.BooleanOptionalAction,
        default=defaults.record_audio,
        help="record the camera microphone continuously (default: on)",
    )
    parser.add_argument(
        "--audio-source",
        default=defaults.audio_source,
        help="Pulse source name; default finds the camera microphone",
    )
    parser.add_argument(
        "--audio-source-match",
        default=defaults.audio_source_match,
        help="substring of the source name to look for",
    )
    parser.add_argument(
        "--audio-bitrate",
        default=defaults.audio_bitrate,
        help="Opus bitrate for the stored audio",
    )
    parser.add_argument(
        "--audio-sink",
        default=defaults.audio_sink,
        help="Pulse sink name for calls; default finds the camera speaker",
    )
    parser.add_argument(
        "--audio-sink-match",
        default=defaults.audio_sink_match,
        help="substring of the speaker name to look for",
    )
    parser.add_argument(
        "--live-audio-streams",
        type=int,
        default=defaults.live_audio_streams,
        help="maximum simultaneous listen/talk links",
    )
    parser.add_argument("--log-level", default="INFO")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    config = Config(
        device=args.device,
        width=args.width,
        height=args.height,
        store_width=args.store_width,
        store_height=args.store_height,
        target_fps=args.target_fps,
        change_threshold=args.change_threshold,
        out_dir=args.out_dir,
        bind=args.bind,
        port=args.port,
        frame_timeout=args.frame_timeout,
        retention_days=args.retention_days,
        detect=args.detect,
        detect_model=args.detect_model,
        detect_interval=args.detect_interval,
        detect_confidence=args.detect_confidence,
        masks=tuple(args.mask or ()),
        record_audio=args.record_audio,
        audio_source=args.audio_source,
        audio_source_match=args.audio_source_match,
        audio_bitrate=args.audio_bitrate,
        audio_sink=args.audio_sink,
        audio_sink_match=args.audio_sink_match,
        live_audio_streams=args.live_audio_streams,
    )

    service = RoomService(config)
    server = make_server(service, config.bind, config.port)
    # serve_forever runs on its own thread so this thread stays free for
    # signal handling; shutdown() from the serving thread would deadlock.
    threading.Thread(target=server.serve_forever, name="roomd-http", daemon=True).start()
    service.start()

    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    if args.duration > 0:
        threading.Timer(args.duration, stop.set).start()

    logging.getLogger("winnie_senses.roomd").info(
        "listening on http://%s:%d", config.bind, config.port
    )
    try:
        stop.wait()
    finally:
        service.stop()
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
