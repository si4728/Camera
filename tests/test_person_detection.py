import tempfile
import time
import unittest
from pathlib import Path

import cv2
import numpy as np

from edge_vision.domain import Frame, utc_now
from edge_vision.inference import BoundingBox, Detection, ModelDescriptor
from edge_vision.person_detection import (
    DetectionResultStore,
    PersonDetectionWorker,
    YoloXPersonDetector,
)
from edge_vision.roi_config import JsonRoiStore, RoiConfig
from edge_vision.stream import FrameBroker
from edge_vision.events import RuleDefinition, RuleEngine, SqliteEventStore
from edge_vision.risk import ForkliftPersonRiskEvaluator
from edge_vision.evidence import EventEvidenceStore
from edge_vision.clips import EventClipRecorder


class FakePersonDetector:
    descriptor = ModelDescriptor("fake-person", "1", "fake", "person-detection", 10, 10, "v1", ("person",))

    def infer(self, frame):
        return [
            Detection("person", 0.9, BoundingBox(0.1, 0.1, 0.2, 0.2)),
            Detection("person", 0.8, BoundingBox(0.7, 0.7, 0.8, 0.8)),
        ]


class FakeRiskDetector(FakePersonDetector):
    def infer(self, frame):
        return [
            Detection("forklift", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.4)),
            Detection("person", 0.8, BoundingBox(0.31, 0.1, 0.41, 0.4)),
        ]


class PersonDetectionTests(unittest.TestCase):
    def test_worker_normalizes_rtsp_rgb_frame_for_inference_and_event_media(self):
        class JpegRiskDetector(FakeRiskDetector):
            def infer(self, frame):
                if frame.codec != "mjpeg":
                    raise ValueError("JPEG inference frame required")
                decoded = cv2.imdecode(np.frombuffer(frame.payload, np.uint8), cv2.IMREAD_COLOR)
                if decoded is None or tuple(decoded[0, 0]) != (0, 0, 254):
                    raise ValueError("RGB red input did not become a red JPEG")
                return super().infer(frame)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = SqliteEventStore(root / "events.db")
            broker, results = FrameBroker(), DetectionResultStore()
            worker = PersonDetectionWorker(
                "cam", broker, JpegRiskDetector(), results, JsonRoiStore(root / "roi.json"),
                risk_evaluator=ForkliftPersonRiskEvaluator(), rule_engine=RuleEngine(),
                risk_rule=RuleDefinition("risk", "forklift_person_risk", .25, 0),
                event_store=events, evidence_store=EventEvidenceStore(root / "evidence"),
                clip_recorder=EventClipRecorder(root / "clips", fps=1, post_seconds=0),
            )
            rgb = np.zeros((120, 160, 3), dtype=np.uint8)
            rgb[:, :, 0] = 255
            frame = Frame("cam", 17, utc_now(), rgb.tobytes(), 160, 120, "rgb24")
            worker.start()
            try:
                broker.publish(frame)
                deadline = time.monotonic() + 1
                while (not events.search() or results.get("cam") is None) and time.monotonic() < deadline:
                    time.sleep(.01)
                saved = events.search()
                self.assertEqual(len(saved), 1)
                self.assertEqual(saved[0].metadata["frame_sequence"], 17)
                self.assertTrue((root / "evidence" / saved[0].metadata["evidence_image"]).is_file())
                self.assertTrue((root / "clips" / saved[0].metadata["evidence_clip"]).is_file())
                self.assertEqual(results.get("cam").frame_sequence, 17)
                self.assertEqual(frame.codec, "rgb24")
            finally:
                worker.stop()

    def test_official_model_loads_and_infers_blank_jpeg(self):
        model_path = Path(__file__).parents[1] / "models" / "yolox_tiny.onnx"
        detector = YoloXPersonDetector(model_path)
        ok, jpeg = cv2.imencode(".jpg", np.zeros((240, 320, 3), dtype=np.uint8))
        self.assertTrue(ok)
        result = detector.infer(Frame("cam", 1, utc_now(), jpeg.tobytes(), 320, 240, "mjpeg"))
        self.assertEqual(result, [])

    def test_worker_applies_saved_include_roi(self):
        with tempfile.TemporaryDirectory() as directory:
            roi_store = JsonRoiStore(Path(directory) / "roi.json")
            roi_store.replace("cam", [
                RoiConfig("left", "Left", ((0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)))
            ])
            broker, results = FrameBroker(), DetectionResultStore()
            worker = PersonDetectionWorker("cam", broker, FakePersonDetector(), results, roi_store)
            worker.start()
            try:
                ok, jpeg = cv2.imencode(".jpg", np.zeros((90, 160, 3), dtype=np.uint8))
                self.assertTrue(ok)
                broker.publish(Frame("cam", 7, utc_now(), jpeg.tobytes(), 160, 90, "mjpeg"))
                deadline = time.monotonic() + 1
                while results.get("cam") is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                snapshot = results.get("cam")
                self.assertIsNotNone(snapshot)
                self.assertEqual(len(snapshot.detections), 1)
                self.assertEqual(snapshot.frame_sequence, 7)
            finally:
                worker.stop()

    def test_worker_persists_tracked_forklift_person_risk_event(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            roi_store = JsonRoiStore(root / "roi.json")
            event_store = SqliteEventStore(root / "events.db")
            broker, results = FrameBroker(), DetectionResultStore()
            worker = PersonDetectionWorker(
                "cam",
                broker,
                FakeRiskDetector(),
                results,
                roi_store,
                risk_evaluator=ForkliftPersonRiskEvaluator(),
                rule_engine=RuleEngine(),
                risk_rule=RuleDefinition(
                    "forklift-person-proximity",
                    "forklift_person_risk",
                    min_confidence=0.25,
                    persistence_seconds=0,
                ),
                event_store=event_store,
                evidence_store=EventEvidenceStore(root / "evidence"),
                clip_recorder=EventClipRecorder(root / "clips", fps=1, post_seconds=0),
            )
            worker.start()
            try:
                ok, jpeg = cv2.imencode(".jpg", np.zeros((120, 160, 3), dtype=np.uint8))
                self.assertTrue(ok)
                broker.publish(Frame("cam", 8, utc_now(), jpeg.tobytes(), 160, 120, "mjpeg"))
                deadline = time.monotonic() + 1
                while not event_store.search(camera_id="cam") and time.monotonic() < deadline:
                    time.sleep(0.01)
                events = event_store.search(camera_id="cam")
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].event_type, "forklift_person_risk")
                self.assertIn("+", events[0].track_id)
                self.assertTrue((root / "evidence" / events[0].metadata["evidence_image"]).is_file())
                self.assertTrue((root / "clips" / events[0].metadata["evidence_clip"]).is_file())
                snapshot = results.get("cam")
                self.assertTrue(
                    any(item.class_name == "forklift_person_risk" for item in snapshot.detections)
                )
            finally:
                worker.stop()


if __name__ == "__main__":
    unittest.main()
