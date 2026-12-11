"""Live listen and talk links: who owns the process, and when it is refused."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from winnie_senses.roomd import service as service_module
from winnie_senses.roomd.config import Config
from winnie_senses.roomd.service import AudioBusy, AudioUnavailable, RoomService


class FakeProcess:
    def __init__(self) -> None:
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO()
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode or 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class LiveAudioServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.service = RoomService(
            Config(
                out_dir=self.root,
                width=64,
                height=48,
                live_audio_streams=2,
            )
        )
        self.procs: list[FakeProcess] = []

        def popen(*args, **kwargs):
            proc = FakeProcess()
            self.procs.append(proc)
            return proc

        self.patches = [
            mock.patch.object(
                service_module, "source_name", return_value="alsa_input.camera"
            ),
            mock.patch.object(
                service_module, "sink_name", return_value="alsa_output.camera"
            ),
            mock.patch.object(service_module.shutil, "which", return_value="/usr/bin/x"),
            mock.patch.object(service_module.subprocess, "Popen", side_effect=popen),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patches):
            patcher.stop()
        self._tmp.cleanup()

    def test_a_listener_owns_a_process_and_is_counted(self) -> None:
        link = self.service.open_live_audio()

        self.assertEqual(link.kind, "live")
        self.assertEqual(link.name, "alsa_input.camera")
        self.assertEqual(self.service.state()["audio_streams"], 1)
        self.assertIsNotNone(self.procs[0].stdout)

        self.service.close_audio_link(link)

        self.assertTrue(self.procs[0].terminated)
        self.assertEqual(self.service.state()["audio_streams"], 0)

    def test_a_talk_link_writes_to_the_camera_speaker(self) -> None:
        link = self.service.open_talk_audio()

        link.write(b"\x01\x02" * 320)
        written = self.procs[0].stdin.getvalue()
        self.service.close_audio_link(link)

        self.assertEqual(written, b"\x01\x02" * 320)
        self.assertEqual(link.name, "alsa_output.camera")
        self.assertTrue(self.procs[0].terminated)

    def test_the_stream_limit_is_enforced_and_released(self) -> None:
        first = self.service.open_live_audio()
        second = self.service.open_live_audio()

        with self.assertRaises(AudioBusy):
            self.service.open_live_audio()

        self.service.close_audio_link(first)
        third = self.service.open_live_audio()
        self.assertIsNotNone(third)
        for link in (second, third):
            self.service.close_audio_link(link)

    def test_monitoring_off_refuses_both_directions(self) -> None:
        with self.service._lock:
            self.service._paused_until = float("inf")

        with self.assertRaises(AudioUnavailable):
            self.service.open_live_audio()
        with self.assertRaises(AudioUnavailable):
            self.service.open_talk_audio()

    def test_release_closes_every_open_link(self) -> None:
        live = self.service.open_live_audio()
        talk = self.service.open_talk_audio()

        self.service.release()

        self.assertTrue(live.proc.terminated)
        self.assertTrue(talk.proc.terminated)
        self.assertEqual(self.service.state()["audio_streams"], 0)
        self.assertFalse(self.service._audio_links)

    def test_a_missing_speaker_is_an_error_not_a_default_sink(self) -> None:
        for patcher in self.patches:
            patcher.stop()
        self.patches = []
        with mock.patch.object(service_module, "sink_name", return_value=None):
            with self.assertRaises(AudioUnavailable):
                self.service.open_talk_audio()


if __name__ == "__main__":
    unittest.main()
