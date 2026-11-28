import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from edge_vision.domain import Frame
from edge_vision.incremental_training import IncrementalTrainingManager
from edge_vision.labeling import LabelingStore


class FakeProcess:
    def __init__(self):
        self.pid = 4321
        self.exit_code = None

    def poll(self):
        return self.exit_code


class IncrementalTrainingTests(unittest.TestCase):
    def make_project(self, root: Path):
        python = root / "training/cpu/.venv-cpu/Scripts/python.exe"
        trainer = root / "training/cpu/train_cpu.py"
        checkpoint = root / "training/cpu/runs/person_forklift_combined/weights/best.pt"
        for path in (python, trainer, checkpoint):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")

    def add_labeled(self, store: LabelingStore, count: int):
        ok, encoded = cv2.imencode(".jpg", np.zeros((90, 160, 3), dtype=np.uint8))
        self.assertTrue(ok)
        for sequence in range(count):
            frame = Frame(
                "camera3", sequence, datetime(2026, 10, 22, tzinfo=timezone.utc),
                encoded.tobytes(), 160, 90, "mjpeg",
            )
            capture = store.capture("camera3", frame)
            store.save_annotations(
                capture["capture_id"],
                [{"class_name": "drum", "x1": .2, "y1": .2, "x2": .6, "y2": .8}],
            )

    def test_prepares_snapshot_and_tracks_candidate_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_project(root)
            labeling = LabelingStore(root / "data/labeling")
            self.add_labeled(labeling, 5)
            process = FakeProcess()
            calls = []

            def factory(command, **kwargs):
                calls.append((command, kwargs))
                return process

            manager = IncrementalTrainingManager(root, labeling, process_factory=factory)
            job = manager.start({"epochs": 3, "batch": 1, "imgsz": 320, "device": "auto"})
            self.assertEqual(job["status"], "running")
            self.assertEqual(job["dataset"], {"train": 4, "val": 1, "total": 5})
            self.assertIn("--model", calls[0][0])
            job_root = root / "training/incremental/jobs" / job["job_id"]
            yaml = (job_root / "dataset/dataset.yaml").read_text(encoding="utf-8")
            self.assertIn("2: drum", yaml)
            self.assertEqual(len(list((job_root / "dataset/images/train").glob("*.jpg"))), 4)
            (job_root / "runs/candidate").mkdir(parents=True)
            (job_root / "runs/candidate/deployment_report.json").write_text("{}")
            (job_root / "candidate.onnx").write_bytes(b"candidate")
            process.exit_code = 0
            completed = manager.job(job["job_id"])
            self.assertEqual(completed["status"], "completed")
            self.assertTrue(completed["candidate_available"])

    def test_requires_reviewed_minimum_and_base_class_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_project(root)
            labeling = LabelingStore(root / "data/labeling")
            manager = IncrementalTrainingManager(root, labeling, process_factory=lambda *a, **k: FakeProcess())
            with self.assertRaisesRegex(ValueError, "at least 5"):
                manager.start({})
            self.add_labeled(labeling, 5)
            labeling.replace_classes(["person", "forklift", "drum"])
            with self.assertRaisesRegex(ValueError, "0=forklift"):
                manager.start({})


if __name__ == "__main__":
    unittest.main()
