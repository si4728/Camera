import unittest
from pathlib import Path

import cv2
import numpy as np

from edge_vision.domain import Frame, utc_now
from edge_vision.object_detection import DEFAULT_OBJECT_CLASSES, YoloObjectDetector


class ObjectDetectionTests(unittest.TestCase):
    def test_fixed_export_rejects_mismatched_input_size_before_stream_inference(self):
        model_path=Path(__file__).parents[1]/'models'/'person_forklift_combined.onnx'
        with self.assertRaisesRegex(ValueError,'ONNX spatial input shape'):
            YoloObjectDetector(model_path,input_size=640)
    @classmethod
    def setUpClass(cls):
        model_path = Path(__file__).parents[1] / "models" / "person_forklift_combined.onnx"
        cls.detector = YoloObjectDetector(model_path)

    def test_field_model_loads_on_cpu_with_expected_classes(self):
        self.assertEqual(self.detector.descriptor.device, "cpu")
        self.assertEqual(self.detector.descriptor.labels, DEFAULT_OBJECT_CLASSES)
        self.assertIn("CPUExecutionProvider", self.detector._session.get_providers())

    def test_field_model_infers_blank_jpeg_without_detections(self):
        ok, jpeg = cv2.imencode(".jpg", np.zeros((360, 640, 3), dtype=np.uint8))
        self.assertTrue(ok)
        result = self.detector.infer(
            Frame("cam", 1, utc_now(), jpeg.tobytes(), 640, 360, "mjpeg")
        )
        self.assertEqual(result, [])

    def test_preprocess_always_matches_fixed_square_model_input(self):
        image = np.zeros((180, 640, 3), dtype=np.uint8)
        tensor, _, _, _ = self.detector._preprocess(image)
        self.assertEqual(tensor.shape, (1, 3, 320, 320))

    def test_preprocess_converts_opencv_bgr_to_model_rgb(self):
        image = np.zeros((320, 320, 3), dtype=np.uint8)
        image[:, :] = (10, 20, 30)
        tensor, _, _, _ = self.detector._preprocess(image)
        self.assertAlmostEqual(float(tensor[0, 0, 0, 0]), 30 / 255)
        self.assertAlmostEqual(float(tensor[0, 1, 0, 0]), 20 / 255)
        self.assertAlmostEqual(float(tensor[0, 2, 0, 0]), 10 / 255)
        self.assertEqual(self.detector.descriptor.preprocess_version, "yolo-letterbox-rgb-v2")

    def test_legacy_bgr_mode_remains_explicitly_available(self):
        detector = YoloObjectDetector(self.detector.model_path, color_order="bgr")
        image = np.zeros((320, 320, 3), dtype=np.uint8)
        image[:, :] = (10, 20, 30)
        tensor, _, _, _ = detector._preprocess(image)
        self.assertAlmostEqual(float(tensor[0, 0, 0, 0]), 10 / 255)
        self.assertEqual(detector.descriptor.preprocess_version, "yolo-letterbox-bgr-v2")


if __name__ == "__main__":
    unittest.main()
