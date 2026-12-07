"""Capture size versus recorded size: one is a request, the other is a choice."""

from __future__ import annotations

import unittest

from winnie_senses.roomd.config import Config


class StoreSizeTest(unittest.TestCase):
    def test_the_default_records_960x720_from_a_1280x960_capture(self) -> None:
        config = Config()
        self.assertEqual((config.width, config.height), (1280, 960))
        self.assertEqual(config.store_size, (960, 720))

    def test_zero_keeps_the_capture_size(self) -> None:
        config = Config(store_width=0, store_height=0)
        self.assertEqual(config.store_size, (config.width, config.height))

    def test_one_stored_side_without_the_other_is_rejected(self) -> None:
        # Half a size would silently become a square or an upscale.
        with self.assertRaisesRegex(ValueError, "must both be set"):
            Config(store_width=960, store_height=0)

    def test_an_odd_stored_side_is_rejected(self) -> None:
        # yuv420p cannot encode a frame with an odd side.
        with self.assertRaisesRegex(ValueError, "must be even"):
            Config(store_width=961, store_height=720)

    def test_a_zero_capture_side_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be positive"):
            Config(width=0)

    def test_as_dict_reports_both_sizes(self) -> None:
        data = Config().as_dict()
        self.assertEqual((data["width"], data["height"]), (1280, 960))
        self.assertEqual((data["store_width"], data["store_height"]), (960, 720))


if __name__ == "__main__":
    unittest.main()
