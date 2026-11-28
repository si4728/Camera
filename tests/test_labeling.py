import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from edge_vision.domain import Frame
from edge_vision.labeling import LabelingStore


class LabelingStoreTests(unittest.TestCase):
    def frame(self) -> Frame:
        image = np.zeros((90, 160, 3), dtype=np.uint8)
        image[20:70, 60:100] = (0, 255, 0)
        ok, encoded = cv2.imencode(".jpg", image)
        self.assertTrue(ok)
        return Frame(
            "camera3", 17, datetime(2026, 10, 22, tzinfo=timezone.utc),
            encoded.tobytes(), 160, 90, "mjpeg",
        )

    def test_capture_classes_annotations_and_yolo_export(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LabelingStore(Path(directory))
            self.assertEqual(store.classes(), ["forklift", "person", "drum"])
            self.assertEqual(store.replace_classes(["forklift", "person", "drum", "helmet"])[3], "helmet")
            capture = store.capture("camera3", self.frame())
            self.assertEqual(capture["review_status"], "pending")
            self.assertTrue(store.image_path(capture["capture_id"]).is_file())
            saved = store.save_annotations(
                capture["capture_id"],
                [
                    {"class_name": "person", "x1": 0.1, "y1": 0.2, "x2": 0.5, "y2": 0.8},
                    {"class_name": "forklift", "x1": 0.55, "y1": 0.3, "x2": 0.95, "y2": 0.9},
                ],
            )
            self.assertEqual(saved["review_status"], "labeled")
            self.assertEqual(saved["class_names"], ["forklift", "person", "drum", "helmet"])
            labels = (Path(directory) / "labels" / f"{capture['capture_id']}.txt").read_text()
            self.assertEqual(
                labels.splitlines(),
                ["1 0.30000000 0.50000000 0.40000000 0.60000000", "0 0.75000000 0.60000000 0.40000000 0.60000000"],
            )
            annotation = json.loads(
                (Path(directory) / "annotations" / f"{capture['capture_id']}.json").read_text(encoding="utf-8")
            )
            self.assertEqual(annotation["boxes"], saved["boxes"])

    def test_rejects_invalid_classes_boxes_and_capture_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LabelingStore(Path(directory))
            with self.assertRaises(ValueError):
                store.replace_classes(["person", "PERSON"])
            capture = store.capture("camera3", self.frame())
            with self.assertRaises(ValueError):
                store.save_annotations(
                    capture["capture_id"],
                    [{"class_name": "unknown", "x1": 0, "y1": 0, "x2": 1, "y2": 1}],
                )
            with self.assertRaises(ValueError):
                store.save_annotations(
                    capture["capture_id"],
                    [{"class_name": "person", "x1": 0.8, "y1": 0.1, "x2": 0.2, "y2": 0.9}],
                )
            with self.assertRaises(KeyError):
                store.get("../classes")


if __name__ == "__main__":
    unittest.main()
