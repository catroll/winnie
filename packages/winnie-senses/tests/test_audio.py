"""Continuous audio: naming, the slice a clip needs, and what is never invented."""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from winnie_senses.roomd import audio


class SourceNameTest(unittest.TestCase):
    def test_the_camera_microphone_is_matched_despite_the_monitor(self) -> None:
        listed = (
            "56\talsa_input.pci-0000_05_00.6.analog-stereo\tPipeWire\ts32le 2ch\n"
            "954\talsa_output.usb-DC474C08_2K_USB_Camera-02.monitor\tPipeWire\ts16le\n"
            "955\talsa_input.usb-DC474C08_2K_USB_Camera-02.mono-fallback\tPipeWire\ts16le\n"
        )
        names = [
            line.split("\t")[1]
            for line in listed.splitlines()
            if audio.normalise(audio.DEFAULT_SOURCE_MATCH) in audio.normalise(line.split("\t")[1])
            and not line.split("\t")[1].endswith(".monitor")
        ]
        self.assertEqual(names, ["alsa_input.usb-DC474C08_2K_USB_Camera-02.mono-fallback"])

    def test_the_match_is_case_and_space_insensitive(self) -> None:
        self.assertEqual(audio.normalise("2K USB Camera"), "2k_usb_camera")


class SliceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _touch(self, day: str, name: str, written: dt.datetime) -> Path:
        """A session file whose last write is `written` (never "now")."""
        folder = self.root / audio.AUDIO_DIR / day
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_bytes(b"")
        stamp = written.timestamp()
        os.utime(path, (stamp, stamp))
        return path

    def test_a_minute_takes_the_session_that_contains_it(self) -> None:
        self._touch("2026-12-08", "010000.opus", dt.datetime(2026, 12, 8, 1, 5))
        late = self._touch("2026-12-08", "011500.opus", dt.datetime(2026, 12, 8, 1, 25))
        moment = dt.datetime(2026, 12, 8, 1, 20, 0).timestamp()
        found = audio.slice_for(self.root, moment)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.path, late)
        self.assertAlmostEqual(found.offset, 5 * 60.0, delta=0.001)

    def test_a_session_that_started_after_the_minute_has_a_negative_offset(self) -> None:
        # The recorder was restarting: the minute began before the file did, and
        # the muxer must delay the sound, not shift it earlier.
        self._touch("2026-12-08", "010700.opus", dt.datetime(2026, 12, 8, 1, 8))
        moment = dt.datetime(2026, 12, 8, 1, 6, 40).timestamp()
        found = audio.slice_for(self.root, moment)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertAlmostEqual(found.offset, -20.0, delta=0.001)

    def test_no_recording_means_no_slice(self) -> None:
        self.assertIsNone(audio.slice_for(self.root, dt.datetime(2026, 12, 8).timestamp()))

    def test_a_stale_session_is_not_used_for_a_new_minute(self) -> None:
        # Recording stopped five hours ago; treating the old file as current
        # would label unrelated time with an offset far past its end.
        self._touch("2026-12-08", "010000.opus", dt.datetime(2026, 12, 8, 1, 5))
        moment = dt.datetime(2026, 12, 8, 7, 0, 0).timestamp()
        self.assertIsNone(audio.slice_for(self.root, moment))

    def test_a_session_still_writing_covers_a_later_day(self) -> None:
        # The regression this guards: a recorder that has been writing since
        # Friday covers Saturday, and its age says nothing about its end.
        self._touch(
            "2026-12-12",
            "000815.opus",
            dt.datetime(2026, 12, 14, 1, 42),
        )
        moment = dt.datetime(2026, 12, 13, 21, 59, 0).timestamp()
        found = audio.slice_for(self.root, moment)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.path.name, "000815.opus")
        self.assertAlmostEqual(found.offset, moment - dt.datetime(2026, 12, 12, 0, 8, 15).timestamp())

    def test_a_gap_after_a_restart_is_not_filled_from_the_older_file(self) -> None:
        # The file stopped at 12:00; the minute at 12:05 was never recorded and
        # must play silent rather than borrow sound from the morning.
        self._touch("2026-12-13", "080000.opus", dt.datetime(2026, 12, 13, 12, 0))
        moment = dt.datetime(2026, 12, 13, 12, 5, 0).timestamp()
        self.assertIsNone(audio.slice_for(self.root, moment))


class RecordingCommandTest(unittest.TestCase):
    def test_records_the_pulse_source_as_opus(self) -> None:
        command = audio.recording_command("alsa_input.camera", Path("/tmp/a.opus"), "24k", 16000)
        self.assertEqual(command[command.index("-f") + 1], "pulse")
        self.assertIn("libopus", command)
        self.assertIn("24k", command)
        self.assertEqual(command[-1], "/tmp/a.opus")
        self.assertNotIn("-t", command, "continuous: no fixed duration")


class LiveAudioTest(unittest.TestCase):
    """The two directions of a call are named processes, not a new protocol."""

    def test_the_speaker_is_a_sink_and_its_monitor_is_ignored(self) -> None:
        listed = (
            "0\talsa_output.usb-2K_USB_Camera-02.mono-fallback\tPipeWire\n"
            "1\talsa_output.usb-2K_USB_Camera-02.mono-fallback.monitor\tPipeWire\n"
            "2\talsa_output.pci-hdmi\tPipeWire\n"
        )
        with mock.patch.object(
            audio.subprocess,
            "run",
            return_value=mock.Mock(returncode=0, stdout=listed),
        ):
            self.assertEqual(
                audio.sink_name(),
                "alsa_output.usb-2K_USB_Camera-02.mono-fallback",
            )

    def test_no_matching_sink_is_none_not_the_default(self) -> None:
        with mock.patch.object(
            audio.subprocess,
            "run",
            return_value=mock.Mock(
                returncode=0, stdout="0\talsa_output.hdmi\tPipeWire\n"
            ),
        ):
            self.assertIsNone(audio.sink_name())

    def test_capture_command_is_raw_16k_mono(self) -> None:
        command = audio.capture_command("alsa_input.camera")

        self.assertEqual(command[0], "parec")
        self.assertIn("--device=alsa_input.camera", command)
        self.assertIn("--format=s16le", command)
        self.assertIn("--rate=16000", command)
        self.assertIn("--channels=1", command)
        self.assertIn("--raw", command)

    def test_playback_command_is_raw_16k_mono(self) -> None:
        command = audio.playback_command("alsa_output.camera")

        self.assertEqual(command[0], "pacat")
        self.assertIn("--playback", command)
        self.assertIn("--device=alsa_output.camera", command)
        self.assertIn("--format=s16le", command)
        self.assertIn("--rate=16000", command)
        self.assertIn("--channels=1", command)

    def test_a_twenty_ms_frame_is_640_bytes(self) -> None:
        self.assertEqual(audio.LIVE_RATE, 16000)
        self.assertEqual(audio.LIVE_FRAME_BYTES, 640)


if __name__ == "__main__":
    unittest.main()
