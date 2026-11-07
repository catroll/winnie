# winnie-senses — room capture (P0)

The camera half of Winnie's senses layer. One process, `winnie-roomd`, owns the
USB camera and is the only thing that touches it; everything else asks it over
loopback HTTP. That is not ceremony: a UVC device is exclusive, and the first
version of this problem was a `Device or resource busy` from every program that
was not the one holding the device.

This is **P0 + the first P1 slice** of the plan in
[`docs/senses.md`](../../docs/senses.md): capture and retention are done, and a
local detector now answers "is someone in the room, and where". Zones, pose and
"what are they doing" are still open.

## What it does

- captures **640×480 MJPEG at the device rate** (25–30 fps) and evaluates
  **3 frames per second**;
- compares each evaluated frame with the last one it kept, on a 160×120
  grayscale signature (mean absolute difference, 0–255);
- **skips frames below the threshold** — a static room costs one frame per minute;
- writes **one Matroska file per wall-clock minute**, containing only the kept
  frames, with their real timestamps (variable frame rate);
- **covers the full minute**: the first frame of the minute is written as an
  anchor (stamped at :00) and the last frame is held to the next minute mark, so
  a complete file plays as exactly 60.0 s even when its only event is at second
  13. A partial segment — the daemon started or stopped mid-minute — is not
  padded and is written with `"complete": false` in the index;
- **keeps a slot for every observed minute**: when nothing cleared the threshold
  the minute is written as a **placeholder** — one frame held for 60 s, marked
  `"static": true` in the index — so the timeline has no holes. A minute the
  daemon did not observe from its start is still dropped (`minutes_dropped`);
- keeps an append-only `index.jsonl` so the console can list what exists without
  walking the tree;
- **deletes anything older than 30 days** (configurable): the pruner runs at
  start and then hourly, follows the date in the directory name rather than
  mtimes, drops the matching index lines and stale `failed/` frames;
- **detects people and room objects** once a second: NanoDet-Plus-m-416 over
  onnxruntime on the CPU, reported in `/state` as `people`, `objects` and a
  coarse `activity` of `away` / `still` / `moving`.

Measured on this camera: a perfectly still frame scores ~0.5 (JPEG noise floor),
a seated person shifting in a chair ~1.4-1.6, and walking through the room
10-30. The default threshold is **3.0**, so the quiet band is skipped and real
movement is kept.

## Run

```sh
# foreground, from the repo root
PYTHONPATH=packages/winnie-senses/src python3 -m winnie_senses.roomd

# or
make senses
```

Output lands in `data/camera/` (gitignored):

```
data/camera/
  segments/2026-11-07/1625.mkv   # one per minute: motion or placeholder
  index.jsonl                    # one line per saved minute
  tmp/                           # frame staging, removed after mux
  failed/                        # frames kept when a mux fails
```

## Retention

Thirty days is the default, chosen from the measured write volume (~400 MB/day
of motion plus ~25 MB/day of placeholders, so ~13 GB/month). The pruner treats a
segment directory named `YYYY-MM-DD` as the age of everything inside it and
deletes whole days older than the cutoff — the oldest kept day is
`today - 29`, so exactly 30 calendar days survive. `prune_index` then drops
index lines whose video is gone, and `failed/` frames older than the cutoff are
removed too. The daily granularity means a file written at 00:00 and one at
23:59 on the same day expire together.

## Detection (P1)

The first slice is deliberately small: no zones, no pose, no identity.

| Piece | Choice |
|---|---|
| Model | NanoDet-Plus-m-416, COCO 80 classes, exported by the OpenCV Zoo (Apache-2.0), 3.8 MB |
| Runtime | onnxruntime CPU, 2 threads, **~17 ms per 640×480 frame** on this 6900HX |
| Cadence | one detection a second (`--detect-interval`), independent of the 3 fps capture |
| Reported | `person`, plus `bottle cup chair couch bed dining table tv laptop mouse remote keyboard cell phone book clock` |
| Masks | normalised rectangles (`--mask x1,y1,x2,y2`, repeatable) whose detections are dropped; the bed is the first one in this room |
| Activity | `away` (no person), `moving` (person and change score ≥ 6), `still` (otherwise) |

`/state` carries `detect`, `people`, `objects` (label, confidence, box in source
pixels), `activity`, `detect_at` and `detect_ms`. The detector reads the latest
evaluated frame straight from the capture thread; a slow or missing model
degrades to `detect: "unavailable"` and never stops the recording.

Setup (the venv only adds onnxruntime; numpy and Pillow come from the system):

```sh
python3 -m venv --system-site-packages packages/winnie-senses/.venv
packages/winnie-senses/.venv/bin/pip install onnxruntime
mkdir -p data/models
curl -L -o data/models/nanodet.onnx \
  https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/object_detection_nanodet/object_detection_nanodet_2022nov.onnx
```

`make senses` prefers the venv when it exists. Disable detection with
`--no-detect`, adjust the cut with `--detect-confidence` (default 0.4).

**The bed needs a mask.** A folded quilt scores 0.80–0.87 as a person — higher
than a real person behind the monitor at night (0.45–0.47), so no confidence
threshold separates them. Run with the bed rectangle excluded:

```sh
make senses ARGS="--mask 0,0.28,0.55,1"
```

A detection is dropped when the *centre* of its box falls inside a mask. The
same rectangles are the basis for the zone work (desk / bed / sofa).

## API (127.0.0.1:8077)

| Route | Does |
|---|---|
| `GET /health` | `{ok, camera}` |
| `GET /state` | counters: frames seen/scored/kept, saved/static/dropped minutes, last score, disk free |
| `GET /snapshot` | latest JPEG as seen, `image/jpeg` |
| `GET /segments?limit=50` | tail of `index.jsonl` (entries carry `complete` and `static`) |
| `POST /release?seconds=1800` | close the device so a video call can use it; auto-resume after N seconds (omit `seconds` to stay paused) |
| `POST /resume` | take the device back now |

`release` is the answer to the exclusivity problem: when you open a meeting, the
daemon must let go, and it must come back by itself.

## Tuning

| Flag | Default | Meaning |
|---|---|---|
| `--target-fps` | `3` | evaluations per second (the file's nominal rate) |
| `--change-threshold` | `3.0` | mean absolute difference that counts as a change |
| `--out-dir` | `data/camera` | where segments and the index go |
| `--port` | `8077` | loopback HTTP |
| `--retention-days` | `30` | delete segment days older than this (0 = keep forever) |
| `--detect` / `--no-detect` | on | run person/object detection |
| `--detect-confidence` | `0.5` | minimum confidence for a detection |
| `--detect-interval` | `1.0` | seconds between detector runs |
| `--detect-model` | `data/models/nanodet.onnx` | ONNX weights |
| `--duration` | `0` | stop after N seconds, for a bounded test |

If the room records too much, raise the threshold (4–5) or lower `--target-fps`.
If someone sitting still is missed, lower it toward 2.0 — being still *is* the
absence of change, which is the requested behaviour, not a bug.

## Tests

```sh
make senses-test
# or
cd packages/winnie-senses && PYTHONPATH=src python3 -m unittest discover -s tests -t . -v
```

The suite covers the MJPEG splitter (chunk boundaries, resync), the change score
(noise floor vs a person-sized change), and the minute muxer (a quiet minute → a
one-frame 60 s placeholder, a kept minute → a VFR file whose last frame is held
to the minute mark, a late-started minute → not padded), retention (cutoff day,
index pruning, disabled mode), and the detection helpers (letterbox maths, NMS,
the activity mapping). The model itself is not in the repository.
