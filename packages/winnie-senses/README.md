# winnie-senses — room capture (P0)

The camera half of Winnie's senses layer. One process, `winnie-roomd`, owns the
USB camera and is the only thing that touches it; everything else asks it over
loopback HTTP. That is not ceremony: a UVC device is exclusive, and the first
version of this problem was a `Device or resource busy` from every program that
was not the one holding the device.

This is **P0 + the first P1 slice** of the plan in
[`docs/senses.md`](../../docs/senses.md): capture, retention and continuous
audio are done, and a local detector now answers "is someone in the room, and
where". Zones, pose and "what are they doing" are still open.

## What it does

- captures **1280×960 MJPEG at the device rate** (25–30 fps), evaluates
  **3 frames per second**, and **records each kept frame at 960×720** —
  captured above the stored size so the downscale starts from real sensor
  detail, stored below it so 30 days fit in ~21 GB rather than ~50 GB;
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
  coarse `activity` of `away` / `still` / `moving`;
- **serves what it recorded** as MP4: a minute is rewritten at a constant 3 fps
  and cached, so the console and the phone get a 60 s timeline every player can
  seek (`/clip`, and the day/timeline routes below).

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

# production: a systemd user unit that survives a reboot and a stalled device
make senses-service            # install/refresh + enable --now
make senses-service-check      # the installed unit still matches git
bash scripts/roomd-service.sh status
```

The unit template is `deploy/systemd/winnie-roomd.service.in`; the install
script renders this checkout's path into
`~/.config/systemd/user/winnie-roomd.service`. Edit the tracked template, never
the installed copy — `make senses-service-check` reports drift. A user unit
starts at login; `sudo loginctl enable-linger catroll` makes it start at boot.
The daemon appends to `data/camera/roomd.log` and logs one line per camera-state
change.

A **silent camera is reopened automatically**: if no frame arrives for
`--frame-timeout` seconds (default 10), ffmpeg is stopped and the device opened
again. A UVC camera can drop off the bus while its process stays alive, and
without this the daemon would report `camera: running` while recording nothing.

**Turning monitoring off always works.** `POST /release` stops the capture
itself before it answers: it kills the ffmpeg process group and cancels the
frame stream, so a camera that has stopped answering cannot hold the privacy
switch hostage. The old version waited up to 3 s for the capture thread to
publish `paused`, and that thread had died on a `wait(timeout=2)` inside its own
stop path — the request then returned `running` and the button kept saying
"turn off". The capture loop now reports its own failure instead of dying
silently, and nothing in `stop()` waits on the device driver.

The **live view refuses stale frames**: `/snapshot` answers 503 when the newest
frame is older than 5 s, so an outage is not rendered as the last picture frozen
on screen next to a `running` badge.

Output lands in `data/camera/` (gitignored):

```
data/camera/
  segments/2026-11-07/1625.mkv   # one per minute: motion or placeholder
  index.jsonl                    # one line per saved minute
  audio/2026-11-07/162533.opus   # one per recorder session: continuous sound
  clips/2026-11-07/1625.mp4      # playback cache, rebuilt from the segment
  tmp/                           # frame staging, removed after mux
  failed/                        # frames kept when a mux fails
```

## Audio

The camera's microphone records **continuously** while monitoring is on: there
is no voice-activity gate and no per-event clip, because the owner asked for
audio that is never chopped into pieces. The storage is accepted: Opus mono at
24 kbit/s is ~0.26 GB/day of speech, and a quiet room measures around 8 kbit/s
(~0.09 GB/day) because Opus spends fewer bits on silence.

It is a separate timeline from the video on purpose. A minute file holds only the
frames that changed, so it cannot carry a continuous track itself; the recorder
writes one Opus file per session (`audio/<day>/<HHMMSS>.opus`) and the clip
muxer takes the 60-second slice that matches the minute being played. The
playback MP4 gets **AAC 64 kbit/s**, because that is what phones and browsers
agree on; the Opus file stays the master and is retained with the segments.

- **The microphone stops with monitoring.** `POST /release` stops it before it
  answers, for the same reason the camera is dropped: off means off.
- **The switch is persisted.** `POST /audio?on=0|1` (or the console's *Record
  audio* switch) writes `data/camera/audio-off`; the default is on, and a restart
  keeps the choice.
- **Gaps stay gaps.** A recorder restart produces a second file; a minute that
  falls in the hole gets no audio track rather than silence, so a quiet-looking
  minute can never be one that was not recorded.
- **One file per day.** The recorder starts a new file at local midnight, so a
  day directory holds that day's sound: retention can delete one day without
  taking another day's audio with it. How far a file reaches is read from its
  last write, not from its age — a session that has been writing for hours still
  covers the minutes inside it, and a minute after the recorder stopped does not
  borrow the sound of one before it.
- **The source is found by name.** `pactl` lists the sources, the camera's
  microphone is picked by product string, and its monitor is never used. Open
  the raw ALSA device instead and the desktop's own level meter already holds
  it. `--audio-source` overrides the lookup.
- **Flushed as it goes.** `-flush_packets 1` keeps the Opus file readable while
  it is being written; without it the Ogg muxer buffers tens of seconds and a
  crash loses them.

### Live listening and calls

The same USB device exposes a speaker (`alsa_output.*`) beside its microphone
(`alsa_input.*`), so the room can be heard and spoken to without another box:

- `GET /audio/live` is one endless response of 16 kHz mono s16le PCM from the
  camera microphone, read with `parec`. It is close-delimited (HTTP/1.0), not a
  chunked HTTP/1.1 body, so the daemon keeps the simple protocol the rest of its
  routes use.
- `POST /audio/talk` takes the same PCM in a streamed request body and writes it
  to the camera speaker with `pacat`. The phone uploads only while its local
  voice gate hears speech; an idle uplink is idle, not silence at 32 KB/s.
- Both directions refuse when monitoring is off (`409`) and when
  `live_audio_streams` links are already open (`429`). `POST /release` and
  shutdown terminate every open link before they answer, so the privacy switch
  also cuts a call.
- The daemon is loopback-only; `winnie-api` bridges one authenticated WebSocket
  per listener/call to these two HTTP streams. See
  [`apps/api/src/winnie_api/senses/audio_ws.py`](../../apps/api/src/winnie_api/senses/audio_ws.py).

The microphone keeps recording during a call, as it does for any room sound:
the camera speaker is in front of the camera microphone, so the owner's voice
played into the room is part of the same continuous recording. The phone's
speech gate is a usability choice (the camera would otherwise hear itself), not
a recording gate.

## Retention

Thirty days is the default, chosen from the measured write volume: this room
wrote 180 MB/day (median of 14 full days) at 640×480, so ~5.4 GB/month; at the
current 960×720 it is ~0.4–0.6 GB/day, ~13–18 GB/month. The pruner treats a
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
| Runtime | onnxruntime CPU, 2 threads, **~19 ms per 1280×960 frame** (14 ms at 640×480) on this 6900HX |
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

## Resolution: capture size is a request, recorded size is a choice

The two are separate flags because they are separate facts.

- `--width/--height` (default **1280×960**) is what is *asked of the camera*.
- `--store-width/--store-height` (default **960×720**, `0` for both = no
  scaling) is what the muxer *writes*, downscaling each kept frame with Lanczos.

The camera's own modes are 640×480, 640×360, 1280×720, 1280×960, 1920×1080 and
2560×1440 — **there is no 960×720 mode.** `-video_size` is a request: asking
this device for 960×720 returns a **1280×720** frame, which is 16:9 while
960×720 is 4:3, so the picture is silently reframed and every normalised mask
shifts. Neither ffmpeg nor the driver reports the substitution. The daemon
therefore measures the first frame of each capture session and logs a warning
when it differs from the request; `/state` reports `capture_resolution`
(requested), `capture_resolution_actual` (delivered) and `resolution`
(recorded).

Capturing at 1280×960 (the native 4:3 mode) and recording at 960×720 keeps 4:3
framing, so masks stay valid, and gives a real downscale instead of an upscale
of a smaller frame. Measured on this camera:

| Recorded | Bytes/kept frame | Volume | 30 days |
|---|---|---|---|
| 640×480 (old default) | 13 KB | 180 MB/day (14 full days on disk) | ~5.4 GB |
| **960×720 (default)** | **31 KB** | ~0.4–0.6 GB/day (est.) | **~13–18 GB** |
| 1280×960 whole | ~54 KB (est.) | ~0.9 GB/day (est.) | ~26 GB |

The 960×720 row is an estimate: the per-frame ratio (13.1 → 30.6 KB) was
measured on the same room before and after the change, and the frame count per
minute rises slightly because more pixels cross the change threshold. Recheck
`data/camera/segments/<day>/` after a full day before trusting the ceiling.

The `/snapshot` route serves the *capture* frame (1280×960), not the recorded
one: it is a live view and this is the sharpest frame the device gives. It is
also bounded in age: a frame older than 5 s is a 503, never a still image,
because a player that keeps polling would otherwise show the outage as a frozen
room with the camera marked running.

## Watching it (console and phone)

The daemon stays on loopback. `apps/api` proxies it under `/api/v1/senses/*`
with the session the console and the Android client already have, so the camera
never becomes a second thing to log in to and the daemon's port never leaves the
host:

| Client | Shows |
|---|---|
| Console, **Camera** page | live frame (a polled JPEG at 2 fps) with the frame's clock, a day picker and the minutes of that day; a click plays the MP4 in the page |
| Android, **Camera** tab | the same live frame with its clock, the days of the last 30 days, and a minute played from a cached MP4 in a dialog |

"Live" is a polled JPEG rather than MJPEG or HLS on purpose: the source is 3 fps,
so a frame every 400–500 ms carries the same information, and there is no stream
to leak when a tab closes or a phone sleeps. Clips are fetched as bytes because
`<img>`/`<video>` cannot send a bearer header; the console turns them into an
object URL and the phone writes one to its cache directory.

### The clock in the picture

Every playable minute carries a burned-in `YYYY-MM-DD HH:MM:SS` (top right):
a label beside the player does not travel with a downloaded or screenshotted
clip, and an outage that freezes a frame is easier to trust when the clock in
the image stops with it. The live view gets the same time **overlaid by the
client**, never burned server-side, because the snapshot is polled and stamping
it would cost a re-encode per request.

The time is the frame's own wall clock, not the file name: `clips.remux` takes
the base from the index entry's `first_frame`, so a minute the daemon joined
late is labelled when its first frame really arrived rather than at `HHMM:00`.
The burn happens in the existing 3 fps rewrite (`fps=3,setpts=...,drawtext`), so
it costs ~0.02 s per rebuilt clip and ~0.1 % of its size.

Two consequences worth knowing:

- A quiet minute is one frame held for 60 s, so its clock stands still for that
  minute. That is the truth: no frames were captured in between.
- The clock comes from the process timezone (`/etc/localtime` under systemd),
  the same source as the segment's `first_frame`. If the host clock jumps, the
  burned time jumps with it while the file order stays correct — check the host
  clock, not the recording, when the two disagree.

Cached MP4s are format-tagged (`<HHMM>.t1.mp4`); a pre-clock file is never
served and is reclaimed on the first open or by the hourly pruner.

Remote access is the same problem as the rest of the API, and a camera raises
the stakes: the bearer token is the only gate, and over plain HTTP it protects
nothing. Before opening the camera from outside the LAN, put the console behind
TLS — the tunnel's own certificate or a reverse proxy — rather than exposing
`app-debug`'s `WINNIE_PUBLIC_URL` as `http://`.

Playback is a **rewrite, not a remux**. A Matroska minute is a handful of frames
spread over 60 s; copying that variable-rate timeline into MP4 makes the
container report ~57 s (its duration comes from the last decode timestamp, which
B-frame reordering leaves behind the last frame), and a phone seeks to that
shorter end and never shows the tail. `clips.remux` therefore re-encodes at
3 fps with `-vf fps=3` and caches the result — ~0.2 s and ~0.8 MB for a minute,
rebuilt only when the source is newer, and pruned after 7 days.

## API (127.0.0.1:8077)

| Route | Does |
|---|---|
| `GET /health` | `{ok, camera}` |
| `GET /state` | counters: frames seen/scored/kept, saved/static/dropped minutes, last score, disk free |
| `GET /snapshot` | latest JPEG as seen, `image/jpeg` |
| `GET /segments?limit=50[&date=YYYY-MM-DD]` | tail of `index.jsonl`, or the minutes of one day (entries carry `complete`, `static` and `people`) |
| `GET /days` | one summary per recorded day: date, segment count, bytes, static count |
| `GET /clip?date=YYYY-MM-DD&name=HHMM.mkv` | that minute as MP4 (`video/mp4`, `Range` supported, `HEAD` allowed) |
| `POST /release?seconds=1800` | close the device so a video call can use it; auto-resume after N seconds (omit `seconds` to stay paused) |
| `POST /resume` | take the device back now |
| `POST /audio?on=0\|1` | turn continuous microphone recording off or on; persisted as `data/camera/audio-off` |
| `GET /audio/live` | endless 16 kHz mono s16le PCM from the camera microphone (`audio/L16`) |
| `POST /audio/talk` | play a streamed request body of the same PCM on the camera speaker |

`release` is the answer to the exclusivity problem: when you open a meeting, the
daemon must let go, and it must come back by itself. The console and the phone
use `POST /release` without `seconds` as their **monitoring switch**: the camera
stays paused, and nothing is recorded, until `POST /resume`. That choice is
persisted as `data/camera/paused`, so a crash or a unit restart cannot silently
start recording again; delete the file (or call `resume`) to turn monitoring
back on.

Every saved minute also records `people`, the highest count the detector saw
while that minute was open, so a history row can say "2 people" without
re-running detection over the file. Entries written before detection have no
such field and read as `0`.

## Tuning

| Flag | Default | Meaning |
|---|---|---|
| `--target-fps` | `3` | evaluations per second (the file's nominal rate) |
| `--change-threshold` | `3.0` | mean absolute difference that counts as a change |
| `--out-dir` | `data/camera` | where segments and the index go |
| `--port` | `8077` | loopback HTTP |
| `--retention-days` | `30` | delete segment days older than this (0 = keep forever) |
| `--frame-timeout` | `10` | seconds without a frame before the device is reopened |
| `--detect` / `--no-detect` | on | run person/object detection |
| `--detect-confidence` | `0.5` | minimum confidence for a detection |
| `--detect-interval` | `1.0` | seconds between detector runs |
| `--detect-model` | `data/models/nanodet.onnx` | ONNX weights |
| `--record-audio` / `--no-record-audio` | on | record the microphone continuously |
| `--audio-source` | auto | Pulse source name; default finds the camera microphone |
| `--audio-source-match` | `2K USB Camera` | product string used by the lookup |
| `--audio-bitrate` | `24k` | Opus bitrate for the stored audio |
| `--audio-sink` | auto | Pulse sink for calls; default finds the camera speaker |
| `--audio-sink-match` | `2K USB Camera` | product string used by the speaker lookup |
| `--live-audio-streams` | `4` | maximum simultaneous listen/talk links |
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
index pruning, disabled mode), the clip layer (a 60 s MP4, cache reuse and
invalidation, cache pruning), the daemon's HTTP routes (day filtering, a
traversal-shaped date or name rejected before disk is touched, Range and HEAD),
and the detection helpers (letterbox maths, NMS,
the activity mapping). The model itself is not in the repository.
