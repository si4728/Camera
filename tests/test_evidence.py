import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from edge_vision.domain import Frame
from edge_vision.evidence import EventEvidenceStore
from edge_vision.events import Event
from edge_vision.inference import BoundingBox, Detection


class EvidenceTests(unittest.TestCase):
    def test_save_annotates_frame_and_links_event(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = np.zeros((100, 200, 3), dtype=np.uint8)
            ok, encoded = cv2.imencode(".jpg", image)
            self.assertTrue(ok)
            frame = Frame("cam", 42, datetime.now(timezone.utc), encoded.tobytes(), 200, 100, "mjpeg")
            event = Event(
                "event-1", "cam", "camera", "rule", "forklift_person_risk",
                datetime(2026, 10, 4, tzinfo=timezone.utc), 0.8, "forklift-1+person-2",
                metadata={"severity": "critical"},
            )
            detections = [
                Detection("person", 0.8, BoundingBox(0.5, 0.2, 0.7, 0.8), "person-2")
            ]
            store = EventEvidenceStore(root)
            linked = store.save(event, frame, detections)
            path = store.path_for(linked)
            self.assertTrue(path.is_file())
            self.assertEqual(linked.metadata["frame_sequence"], 42)
            self.assertEqual(linked.metadata["severity"], "critical")
            self.assertEqual(path.name, "event-1.jpg")
            annotated = cv2.imread(str(path))
            self.assertGreater(int(annotated.sum()), 0)

    def test_non_jpeg_frame_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            event = Event(
                "event-1", "cam", "camera", "rule", "risk",
                datetime.now(timezone.utc), 0.8, None,
            )
            frame = Frame("cam", 1, datetime.now(timezone.utc), b"raw", codec="raw")
            with self.assertRaises(ValueError):
                EventEvidenceStore(Path(directory)).save(event, frame, [])


if __name__ == "__main__":
    unittest.main()
