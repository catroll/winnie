"""Person and object detection for the room stream (P1).

The detector is NanoDet-Plus-m-416 exported to ONNX from the OpenCV Zoo
(Apache-2.0).  It runs on CPU through onnxruntime, one frame at a time, and
answers "is someone in the room, and where".  What they are doing at a finer
grain (pose, zones, a desk/sofa distinction) is a later slice.

The post-processing follows the zoo's reference `nanodet.py`; it is
reimplemented on numpy so onnxruntime is the only runtime dependency and no
OpenCV wheel is needed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:  # keeps Pillow optional for the pure-maths tests
    from PIL.Image import Image

INPUT_SIZE = 416
STRIDES = (8, 16, 32, 64)
REG_MAX = 7
CLASS_COUNT = 80
_LABELS = 4 * (REG_MAX + 1)  # 32 distances per anchor

COCO = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train",
    "truck", "boat", "traffic light", "fire hydrant", "stop sign",
    "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow",
    "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag",
    "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball", "kite",
    "baseball bat", "baseball glove", "skateboard", "surfboard",
    "tennis racket", "bottle", "wine glass", "cup", "fork", "knife", "spoon",
    "bowl", "banana", "apple", "sandwich", "orange", "broccoli", "carrot",
    "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant",
    "bed", "dining table", "toilet", "tv", "laptop", "mouse", "remote",
    "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear",
    "hair drier", "toothbrush",
)

# The COCO classes worth reporting for a room; everything else is noise here.
WATCHED = {
    0: "person",
    39: "bottle",
    41: "cup",
    56: "chair",
    57: "couch",
    59: "bed",
    60: "dining table",
    62: "tv",
    63: "laptop",
    64: "mouse",
    65: "remote",
    66: "keyboard",
    67: "cell phone",
    73: "book",
    74: "clock",
}

# Change score (0-255) above which a person is treated as walking rather than
# sitting.  Walking measures 10-30, a seated person shifting 1.4-1.6.
MOVING_SCORE = 6.0


@dataclass(frozen=True)
class Detection:
    label: str
    confidence: float
    box: tuple[float, float, float, float]  # x1, y1, x2, y2 in source pixels


def letterbox_params(width: int, height: int) -> tuple[float, int, int, int, int]:
    """Scale and padding that fit `width`x`height` into the square input."""
    scale = min(INPUT_SIZE / width, INPUT_SIZE / height)
    new_w, new_h = max(1, round(width * scale)), max(1, round(height * scale))
    return scale, new_w, new_h, (INPUT_SIZE - new_h) // 2, (INPUT_SIZE - new_w) // 2


def inside_mask(
    box: tuple[float, float, float, float] | np.ndarray,
    width: int,
    height: int,
    masks: tuple[tuple[float, float, float, float], ...] | list,
) -> bool:
    """True when the box centre falls in one of the normalised rectangles."""
    if not masks:
        return False
    centre_x = (box[0] + box[2]) / 2 / width
    centre_y = (box[1] + box[3]) / 2 / height
    return any(x1 <= centre_x <= x2 and y1 <= centre_y <= y2 for x1, y1, x2, y2 in masks)


def activity(people: int, motion: float | None) -> str:
    """A coarse answer to "what is happening", from boxes and the change score."""
    if people == 0:
        return "away"
    if motion is not None and motion >= MOVING_SCORE:
        return "moving"
    return "still"


def nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    """Greedy non-maximum suppression over (x1, y1, x2, y2) boxes."""
    order = scores.argsort()[::-1]
    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    keep: list[int] = []
    while order.size:
        best = int(order[0])
        keep.append(best)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(boxes[best, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[best, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[best, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[best, 3], boxes[rest, 3])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[best] + areas[rest] - inter
        order = rest[inter / np.maximum(union, 1e-9) <= iou_threshold]
    return keep


class Detector:
    """NanoDet-Plus over onnxruntime; import onnxruntime only when needed."""

    def __init__(
        self,
        model_path: Path,
        confidence: float = 0.4,
        iou: float = 0.6,
        threads: int = 2,
        masks: tuple[tuple[float, float, float, float], ...] = (),
    ) -> None:
        import onnxruntime as ort

        ort.set_default_logger_severity(3)  # the zoo export warns per initializer
        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model_path), options, providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name
        self.confidence = confidence
        self.iou = iou
        self.masks = tuple(masks)
        self._project = np.arange(REG_MAX + 1, dtype=np.float32)
        self._mean = np.array([103.53, 116.28, 123.675], dtype=np.float32)
        self._std = np.array([57.375, 57.12, 58.395], dtype=np.float32)
        self._count_stride = {(INPUT_SIZE // s) ** 2: s for s in STRIDES}

    def detect(self, image: "Image") -> list[Detection]:
        from PIL import Image as PILImage

        rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
        height, width = rgb.shape[:2]
        scale, new_w, new_h, top, left = letterbox_params(width, height)
        tile = PILImage.fromarray(rgb).resize((new_w, new_h), PILImage.BILINEAR)
        canvas = np.zeros((INPUT_SIZE, INPUT_SIZE, 3), dtype=np.uint8)
        canvas[top : top + new_h, left : left + new_w] = np.asarray(tile)

        blob = (canvas[:, :, ::-1].astype(np.float32) - self._mean) / self._std
        outputs = self.session.run(None, {self.input_name: blob.transpose(2, 0, 1)[None]})

        boxes, scores, classes = self._decode(outputs)
        if not boxes.size:
            return []
        keep = nms(boxes, scores, self.iou)
        boxes, scores, classes = boxes[keep], scores[keep], classes[keep]

        results: list[Detection] = []
        for box, score, class_id in zip(boxes, scores, classes):
            label = WATCHED.get(int(class_id))
            if label is None or float(score) < self.confidence:
                continue
            x1 = float(np.clip((box[0] - left) / scale, 0, width))
            y1 = float(np.clip((box[1] - top) / scale, 0, height))
            x2 = float(np.clip((box[2] - left) / scale, 0, width))
            y2 = float(np.clip((box[3] - top) / scale, 0, height))
            if x2 - x1 < 1 or y2 - y1 < 1:
                continue
            if inside_mask((x1, y1, x2, y2), width, height, self.masks):
                continue
            results.append(Detection(label, float(score), (x1, y1, x2, y2)))
        return results

    def _decode(self, outputs) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        class_outputs = [o for o in outputs if o.shape[-1] == CLASS_COUNT]
        box_outputs = [o for o in outputs if o.shape[-1] == _LABELS]
        box_by_count = {o.shape[1]: o for o in box_outputs}
        boxes: list[np.ndarray] = []
        scores: list[np.ndarray] = []
        classes: list[np.ndarray] = []
        for class_output in class_outputs:
            count = class_output.shape[1]
            stride = self._count_stride.get(count)
            distances = box_by_count.get(count)
            if stride is None or distances is None:
                continue
            cells = INPUT_SIZE // stride
            xs = (np.arange(cells) * stride + 0.5 * (stride - 1)).astype(np.float32)
            centres_x, centres_y = np.meshgrid(xs, xs)
            centres_x, centres_y = centres_x.ravel(), centres_y.ravel()

            prob = class_output[0]
            confidences = prob.max(axis=1)
            class_ids = prob.argmax(axis=1)

            weights = np.exp(distances[0].reshape(-1, REG_MAX + 1))
            weights /= weights.sum(axis=1, keepdims=True)
            distances = (weights @ self._project).reshape(-1, 4) * stride
            x1 = np.clip(centres_x - distances[:, 0], 0, INPUT_SIZE - 1)
            y1 = np.clip(centres_y - distances[:, 1], 0, INPUT_SIZE - 1)
            x2 = np.clip(centres_x + distances[:, 2], 0, INPUT_SIZE - 1)
            y2 = np.clip(centres_y + distances[:, 3], 0, INPUT_SIZE - 1)
            boxes.append(np.stack([x1, y1, x2, y2], axis=1))
            scores.append(confidences)
            classes.append(class_ids)

        if not boxes:
            return np.empty((0, 4)), np.empty(0), np.empty(0, dtype=int)
        boxes_np = np.concatenate(boxes)
        scores_np = np.concatenate(scores)
        classes_np = np.concatenate(classes).astype(int)
        above = scores_np >= self.confidence
        return boxes_np[above], scores_np[above], classes_np[above]
