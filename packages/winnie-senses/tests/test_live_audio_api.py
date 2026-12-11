"""The daemon's live audio routes: a long response, and a streamed request."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from winnie_senses.roomd import api
from winnie_senses.roomd.service import AudioBusy, AudioUnavailable


class FakeLink:
    def __init__(self, chunks: bytes = b"", error: str | None = None) -> None:
        self.chunks = chunks
        self.error = error
        self.written = bytearray()
        self.closed = False

    def read(self, size: int = 4096) -> bytes:
        data, self.chunks = self.chunks[:size], self.chunks[size:]
        return data

    def write(self, data: bytes) -> None:
        if self.error:
            raise RuntimeError(self.error)
        self.written.extend(data)

    def close(self) -> None:
        self.closed = True


class FakeService:
    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = type("Cfg", (), {"out_dir": Path(self._tmp.name)})()
        self.live = FakeLink(b"\x01\x00" * 320)
        self.talk = FakeLink()
        self.unavailable: str | None = None
        self.busy = False
        self.opened: list[FakeLink] = []

    def _open(self, link: FakeLink) -> FakeLink:
        if self.unavailable:
            raise AudioUnavailable(self.unavailable)
        if self.busy:
            raise AudioBusy("too many live audio streams")
        self.opened.append(link)
        return link

    def open_live_audio(self) -> FakeLink:
        return self._open(self.live)

    def open_talk_audio(self) -> FakeLink:
        return self._open(self.talk)

    def close_audio_link(self, link: FakeLink) -> None:
        link.closed = True

    def state(self) -> dict:
        return {"camera": "running"}


class LiveAudioApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.service = FakeService()
        self.server = api.make_server(self.service, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service._tmp.cleanup()

    def _request(self, method: str, path: str, body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body)
            return conn.getresponse()
        finally:
            pass

    def test_live_is_close_delimited_raw_pcm(self) -> None:
        response = self._request("GET", "/audio/live")

        self.assertEqual(response.status, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("audio/L16"))
        self.assertEqual(response.read(), b"\x01\x00" * 320)
        self.assertTrue(self.service.live.closed)

    def test_talk_accepts_a_length_delimited_body(self) -> None:
        response = self._request("POST", "/audio/talk", b"\x02\x03" * 320)

        self.assertEqual(response.status, 200)
        self.assertEqual(bytes(self.service.talk.written), b"\x02\x03" * 320)
        self.assertTrue(self.service.talk.closed)
        self.assertTrue(json.loads(response.read())["ok"])

    def test_a_paused_camera_is_409_not_a_silent_stream(self) -> None:
        self.service.unavailable = "monitoring is off"
        response = self._request("GET", "/audio/live")

        self.assertEqual(response.status, 409)
        self.assertEqual(json.loads(response.read())["error"], "monitoring is off")

    def test_too_many_streams_is_429(self) -> None:
        self.service.busy = True
        response = self._request("GET", "/audio/live")

        self.assertEqual(response.status, 429)

    def test_chunked_request_framing_is_decoded(self) -> None:
        # The phone's streaming body is chunked because its length is unknown
        # until the call ends.
        body = b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n"
        self.assertEqual(b"".join(api._iter_chunked(io.BytesIO(body))), b"hello world")

    def test_chunk_extensions_and_trailers_are_ignored(self) -> None:
        body = b"4;name=value\r\npcm!\r\n0\r\nX-Checksum: abc\r\n\r\n"
        self.assertEqual(b"".join(api._iter_chunked(io.BytesIO(body))), b"pcm!")


if __name__ == "__main__":
    unittest.main()
