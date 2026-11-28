import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np

from edge_vision.domain import Frame
from edge_vision.field_capture import (
    capture_field_dataset,
    detections_as_yolo,
    frame_as_jpeg,
    frame_for_ai,
)
from edge_vision.inference import BoundingBox, Detection, ModelDescriptor


class FakeSource:
    def __init__(self, frame: Frame):
        self.frame = frame
        self.opened = False

    def open(self):
        self.opened = True

    def read(self):
        return self.frame

    def close(self):
        self.opened = False


class FakeDetector:
    descriptor = ModelDescriptor(
        "test-model", "v1", "test", "object-detection", 320, 320, "rgb", ("forklift", "person")
    )

    def infer(self, frame):
        return [Detection("person", 0.8, BoundingBox(0.1, 0.2, 0.3, 0.6))]

    def close(self):
        pass


class FieldCaptureTests(unittest.TestCase):
    def test_rgb_frame_is_encoded_as_jpeg(self):
        rgb = np.zeros((4, 6, 3), dtype=np.uint8)
        rgb[:, :] = (30, 20, 10)
        frame = Frame("cam", 1, datetime.now(UTC), rgb.tobytes(), 6, 4, "rgb24")
        decoded = cv2.imdecode(np.frombuffer(frame_as_jpeg(frame), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape, (4, 6, 3))

    def test_detection_conversion_uses_yolo_class_order(self):
        labels, records = detections_as_yolo(
            [Detection("person", 0.8, BoundingBox(0.1, 0.2, 0.3, 0.6))],
            ("forklift", "person"),
        )
        self.assertTrue(labels[0].startswith("1 0.20000000 0.40000000"))
        self.assertEqual(records[0]["confidence"], 0.8)

    def test_ai_frame_downscales_16_by_9_without_crop_or_upscale(self):
        source = np.zeros((1440, 2560, 3), dtype=np.uint8)
        source[:, :1280] = (0, 0, 255)
        ok, encoded = cv2.imencode(".jpg", source)
        self.assertTrue(ok)
        frame = Frame("cam", 3, datetime.now(UTC), encoded.tobytes(), 2560, 1440, "mjpeg")
        processed = frame_for_ai(frame)
        decoded = cv2.imdecode(np.frombuffer(processed.payload, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual((processed.width, processed.height), (1280, 720))
        self.assertEqual(decoded.shape[:2], (720, 1280))
        self.assertGreater(float(decoded[:, :640, 2].mean()), 200)
        self.assertLess(float(decoded[:, 640:, 2].mean()), 20)

        ok, small_jpeg = cv2.imencode(".jpg", np.zeros((360, 640, 3), dtype=np.uint8))
        self.assertTrue(ok)
        small = Frame("cam", 4, datetime.now(UTC), small_jpeg.tobytes(), 640, 360, "mjpeg")
        self.assertIs(frame_for_ai(small).payload, small.payload)

    def test_ai_frame_limit_rejects_non_16_by_9_target(self):
        with self.assertRaisesRegex(ValueError, "16:9"):
            frame_for_ai(Frame("cam", 1, datetime.now(UTC), b"bad", 1, 1, "mjpeg"), 1024, 768)

    def test_capture_creates_reviewable_dataset(self):
        ok, encoded = cv2.imencode(".jpg", np.zeros((8, 12, 3), dtype=np.uint8))
        self.assertTrue(ok)
        frame = Frame("camera1", 7, datetime.now(UTC), encoded.tobytes(), 12, 8, "mjpeg")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = capture_field_dataset(
                FakeSource(frame), FakeDetector(), root, 1, 0, ("forklift", "person")
            )
            self.assertEqual(manifest["images"], 1)
            self.assertEqual(len(list((root / "images" / "review").glob("*.jpg"))), 1)
            label = next((root / "labels" / "review").glob("*.txt")).read_text()
            self.assertTrue(label.startswith("1 "))
            status = (root / "review_status.csv").read_text(encoding="utf-8-sig")
            self.assertIn("pending", status)
            saved = json.loads((root / "capture_manifest.json").read_text())
            self.assertTrue(saved["review_required"])


if __name__ == "__main__":
    unittest.main()
