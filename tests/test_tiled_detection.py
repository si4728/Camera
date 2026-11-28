import unittest
from datetime import UTC, datetime

import cv2
import numpy as np

from edge_vision.domain import Frame
from edge_vision.inference import BoundingBox, Detection, ModelDescriptor
from edge_vision.tiled_detection import TiledYoloObjectDetector, tile_windows


class FakeDetector:
    class_names = ("forklift", "person")
    confidence = 0.25
    nms_threshold = 0.45
    descriptor = ModelDescriptor(
        "base", "v1", "test", "object-detection", 320, 320, "rgb", class_names
    )

    def infer(self, frame):
        return [Detection("person", 0.9, BoundingBox(0.25, 0.25, 0.75, 0.75))]

    def close(self):
        pass


class TiledDetectionTests(unittest.TestCase):
    def test_windows_cover_image_with_expected_overlap(self):
        windows = tile_windows(1000, 500, rows=2, columns=2, overlap=0.2)
        self.assertEqual(len(windows), 4)
        self.assertEqual(windows[0][:2], (0, 0))
        self.assertEqual(windows[-1][2:], (1000, 500))
        self.assertGreater(windows[0][2], windows[1][0])
        self.assertGreater(windows[0][3], windows[2][1])

    def test_invalid_grid_is_rejected(self):
        with self.assertRaises(ValueError):
            tile_windows(100, 100, overlap=1.0)
        with self.assertRaises(ValueError):
            tile_windows(0, 100)
        with self.assertRaises(ValueError):
            TiledYoloObjectDetector(FakeDetector(), overlap=1.0)

    def test_tile_detections_map_to_full_frame(self):
        image = np.zeros((100, 200, 3), dtype=np.uint8)
        ok, jpeg = cv2.imencode(".jpg", image)
        self.assertTrue(ok)
        detector = TiledYoloObjectDetector(FakeDetector(), rows=1, columns=2, overlap=0)
        detections = detector.infer(
            Frame("cam", 1, datetime.now(UTC), jpeg.tobytes(), 200, 100, "jpeg")
        )
        self.assertEqual(len(detections), 2)
        self.assertAlmostEqual(detections[0].box.x1, 0.125)
        self.assertAlmostEqual(detections[0].box.x2, 0.375)
        self.assertIn("tile", detections[0].metadata)


if __name__ == "__main__":
    unittest.main()
