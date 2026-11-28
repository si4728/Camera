import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from edge_vision.clips import EventClipRecorder
from edge_vision.domain import Frame
from edge_vision.events import Event


class ClipTests(unittest.TestCase):
    @staticmethod
    def frame(sequence: int) -> Frame:
        image = np.full((48, 64, 3), sequence * 10, dtype=np.uint8)
        ok, jpeg = cv2.imencode(".jpg", image)
        if not ok:
            raise RuntimeError("test JPEG encode failed")
        return Frame("cam", sequence, datetime.now(timezone.utc), jpeg.tobytes(), 64, 48, "mjpeg")

    def test_pre_and_post_frames_are_written_to_mp4(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = EventClipRecorder(Path(directory), fps=2, pre_seconds=1, post_seconds=1)
            recorder.observe(self.frame(1))
            recorder.observe(self.frame(2))
            event = Event(
                "clip-event", "cam", "camera", "rule", "risk",
                datetime(2026, 10, 4, tzinfo=timezone.utc), 0.9, "pair",
            )
            linked = recorder.start(event)
            with self.assertRaises(FileNotFoundError):
                recorder.path_for(linked)
            recorder.observe(self.frame(3))
            recorder.observe(self.frame(4))
            path = recorder.path_for(linked)
            capture = cv2.VideoCapture(str(path))
            try:
                self.assertTrue(capture.isOpened())
                self.assertGreaterEqual(int(capture.get(cv2.CAP_PROP_FRAME_COUNT)), 4)
            finally:
                capture.release()

    def test_invalid_clip_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                EventClipRecorder(Path(directory), fps=0)


if __name__ == "__main__":
    unittest.main()
