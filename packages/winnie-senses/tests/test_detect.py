"""Detection helpers: letterbox maths, NMS, and the activity heuristic."""

from __future__ import annotations

import unittest

import numpy as np

from winnie_senses.roomd.detect import activity, letterbox_params, nms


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

    def test_activity_follows_people_and_motion(self) -> None:
        self.assertEqual(activity(0, 0.4), "away")
        self.assertEqual(activity(1, 1.4), "still")
        self.assertEqual(activity(1, 20.0), "moving")
        self.assertEqual(activity(2, None), "still")


if __name__ == "__main__":
    unittest.main()
