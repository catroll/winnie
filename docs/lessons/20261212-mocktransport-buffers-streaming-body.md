# `httpx.MockTransport` buffers a streaming request body, so the uplink frame never reaches the handler

**Signal.** A WebSocket bridge test fed one 640-byte PCM frame and then waited
for the fake daemon's handler to record it. The handler printed nothing for ten
seconds; it only ran after the WebSocket context exited and the request body
reached EOF. The bridge code was fine — the same frames arrive immediately
against a real socket.

**Cause.** `httpx.MockTransport` is an in-process transport, not a socket. A
request body supplied as an async generator is not handed to the handler's
`request.stream` until it finishes, so a test that needs "frame sent while the
call is still open" cannot use it. The bridge's real dependency is a live
request body, which is exactly what the mock makes synchronous.

**Fix.** Test the full bridge with real sockets: run the app under uvicorn on a
random port, run a `ThreadingHTTPServer` fake daemon beside it, and connect with
the `websockets` client. That test (`apps/api/tests/test_senses_audio_call.py`)
passes in under a second and catches the difference. Keep `MockTransport` for
the status/error paths, where no streaming body is involved.

**Generalisable.** A mock transport can make a streaming API look synchronous.
When the property under test is "this byte arrives before that stream ends",
the test needs a socket and two endpoints, not a call through an in-process
transport. Watch for a handler that runs only when the context closes: that is
the tell.
