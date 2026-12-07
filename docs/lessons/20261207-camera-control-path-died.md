# The camera froze at 20:17 and would not turn off

2026-12-07, `packages/winnie-senses` (`winnie-roomd`). General lesson:
`~/.agents/lessons/20261207-control-thread-owns-the-off-switch.md`.

## Signal

The console showed the room as it was at 20:17 while the badge said `running`,
and pressing "turn off monitoring" did nothing: the request came back saying
`running` again. `data/camera/paused` was written, so the press did reach the
daemon.

```
2026-12-07 20:17:09 WARNING camera error: capture process exited
2026-12-07 20:41:47 INFO camera running
2026-12-07 20:41:47 INFO saved segments/2026-12-07/2017.mkv (5 frames, ...)
Exception in thread roomd-capture:
  ...
  subprocess.TimeoutExpired: Command '['ffmpeg', ... '-i', '/dev/video0', ...]' timed out after 2 seconds
2026-12-07 22:01:05 INFO camera released (seconds=None)
```

`/state` reported `last_frame_at: 20:41:54` and `camera: running` at 22:04, and
`/snapshot` answered **200 with a 23-minute-old JPEG**.

## Why

1. **The camera left the USB bus at 20:17:09** (kernel: `USB disconnect`, then
   re-enumeration attempts). It came back at 20:41:45, delivered five frames,
   then answered with `Failed to set UVC probe control : -110` until it
   disconnected again at 20:56 and did not return.
2. **`FfmpegCapture.stop()` raised out of the capture thread.** It terminated
   ffmpeg and waited 2 s; the driver was stuck, `TimeoutExpired` escaped the
   `finally` of `_capture_once`, and `roomd-capture` — the only thread that ever
   sets `paused` — died. The daemon kept running with a dead control path.
3. **`release()` waited for that thread.** It polled for `camera == "paused"` for
   3 s and then returned the stale `running` state, which the API and the
   console displayed. The doorway was the flag; the state was the lie.
4. **The frozen picture was a design detail.** `_latest_jpeg` is kept when the
   camera stops talking, and `/snapshot` served it whatever its age, so the live
   view showed the last frame of 20:41 with a `running` badge next to it.

## What changed

- `frames.py`: `stop()` signals the process group (no `wait()` on the driver),
  cancels the reader, and closes the pipe; `frames()` polls in 0.25 s slices
  against a separate stall deadline so a cancel is noticed promptly.
- `service.py`: the capture loop catches its own failure and publishes `error`;
  `_capture_once` takes `stop()` out of the inner `finally` so a failure cannot
  be swallowed; `release()` stops the capture itself, wakes the retry backoff and
  reports `paused` for the device, not for a thread's opinion.
- `service.py`: `snapshot(max_age=…)` returns `None` for a stale frame; `api.py`
  uses 5 s, so an outage is a 503 instead of a still image.
- 77 tests pass, including new ones for the ignored-signal stop, the blocked
  release and the stale snapshot.

## Check

```sh
make senses-test
# with the camera unplugged:
curl -s -X POST http://127.0.0.1:8077/release   # -> "paused" in ~20 ms
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8077/snapshot  # -> 503
```

## Still open

The USB link itself: this camera drops off the bus repeatedly (descriptor
`error -110`/`-71`) and is currently not enumerated at all. That is a cable,
hub or camera port fault, not a daemon one; until it is fixed the daemon will
retry and report `error` instead of freezing.
