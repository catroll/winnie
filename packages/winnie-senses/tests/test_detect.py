"""Detection helpers: letterbox maths, NMS, and the activity heuristic."""

from __future__ import annotations

import unittest

import numpy as np

from winnie_senses.roomd.detect import activity, inside_mask, letterbox_params, nms


class DetectHelpersTest(unittest.TestCase):
    def test_letterbox_fits_640x480_into_the_square_input(self) -> None:
        scale, new_w, new_h, top, left = letterbox_params(640, 480)
        self.assertAlmostEqual(scale, 416 / 640)
        self.assertEqual((new_w, new_h), (416, 312))
        self.assertEqual((top, left), (52, 0))

    def test_nms_keeps_the_best_of_overlapping_boxes(self) -> None:
        boxes = np.array(
            [[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], dtype=np.float32
        )
        scores = np.array([0.9, 0.8, 0.7], dtype=np.float32)
        self.assertEqual(nms(boxes, scores, 0.5), [0, 2])

    def test_mask_uses_the_box_centre(self) -> None:
        masks = [(0.0, 0.28, 0.55, 1.0)]  # the bed corner
        self.assertTrue(inside_mask((0, 300, 200, 480), 640, 480, masks))
        self.assertFalse(inside_mask((369, 73, 434, 253), 640, 480, masks))
        self.assertFalse(inside_mask((0, 0, 10, 10), 640, 480, ()))

    def test_activity_follows_people_and_motion(self) -> None:
        self.assertEqual(activity(0, 0.4), "away")
        self.assertEqual(activity(1, 1.4), "still")
        self.assertEqual(activity(1, 20.0), "moving")
        self.assertEqual(activity(2, None), "still")


if __name__ == "__main__":
    unittest.main()
