# The room camera's mode is a request; the masks assume one aspect ratio

2026-12-07, `roomd` capture (`packages/winnie-senses`). General lesson:
`~/.agents/lessons/20261207-ffmpeg-video-size-is-a-request.md`.

## Signal

Asking `winnie-roomd` for 960x720 produced 1280x720 files. Nothing failed;
`ffmpeg` exited 0 and `/state` reported the configured size, so the only witness
was `ffprobe` on a file the daemon had written.

This camera's modes are 640x480, 640x360, 1280x720, 1280x960, 1920x1080 and
2560x1440. 960x720 is not among them, and the substitute is a different shape.

## Why it matters here specifically

`--mask x1,y1,x2,y2` rectangles are **normalised**, so they are resolution
independent by construction — but only while the aspect ratio is unchanged.
Every mask in this deployment (the bed: `0,0.28,0.55,1`) was drawn against a 4:3
frame. A silent 4:3 -> 16:9 substitution moves that rectangle onto a different
part of the room without touching a single config value, and a detection being
"inside the bed" is what suppresses a false person. So the failure is not a
cosmetic resolution change; it silently disables a privacy-ish filter.

## The invariants now in the code

- `width/height` = capture request; `store_width/store_height` = what the muxer
  writes; `Config.store_size` resolves the pair, 0 meaning "no scaling".
- Capture must stay 4:3 while the masks are authored for 4:3. If a 16:9 mode is
  ever wanted, the masks have to be re-derived, not copied.
- `RoomService._check_capture_size` measures the first frame of each capture
  session (header only, no decode) and logs a warning plus
  `capture_resolution_actual` on a mismatch.
- `/state` reports `capture_resolution` (requested), `capture_resolution_actual`
  (delivered) and `resolution` (recorded). One field could not say all three.

## Check that catches a regression

`tests/test_service.py::test_a_silently_substituted_mode_is_reported` feeds a
64x48 frame to a service configured for 1280x960 and asserts the warning and the
reported actual size. After any resolution change, also probe a real file:
`ffprobe -v error -select_streams v:0 -show_entries stream=width,height <segment>`.
