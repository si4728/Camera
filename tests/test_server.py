import os
import unittest
from unittest.mock import patch

from edge_vision.domain import CameraConfig
from edge_vision.server import (
    DEFAULT_CAMERA_ID,
    DEFAULT_CAMERA_NAME,
    DEFAULT_CAMERA_URL,
    DEFAULT_AI_FPS,
    DEFAULT_OBJECT_CLASSES,
    DEFAULT_OBJECT_INPUT_SIZE,
    DEFAULT_OBJECT_MODEL,
    DEFAULT_WEB_PORT,
    build_parser,
    parse_object_classes,
    resolve_stream_url,
)


class ServerCliTests(unittest.TestCase):
    def test_direct_url_takes_priority(self):
        args = build_parser().parse_args([
            "--camera-url", "http://direct.example/live.mjpg",
            "--camera-url-env", "TEST_CAMERA_URL",
        ])
        with patch.dict(os.environ, {"TEST_CAMERA_URL": "http://env.example/live.mjpg"}):
            self.assertEqual(resolve_stream_url(args), "http://direct.example/live.mjpg")

    def test_windows_underscore_option_accepts_markdown_wrapped_url(self):
        wrapped = "[http://user:pass@example.test/live.mjpg](http://user:pass@example.test/live.mjpg)"
        args = build_parser().parse_args(["--camera_url", wrapped])
        camera = CameraConfig("camera1", "Camera 1", resolve_stream_url(args))
        camera.validate()
        self.assertEqual(camera.stream_url, "http://user:pass@example.test/live.mjpg")

    def test_environment_url_is_backward_compatible(self):
        args = build_parser().parse_args(["--camera-url-env", "TEST_CAMERA_URL"])
        with patch.dict(os.environ, {"TEST_CAMERA_URL": "http://env.example/live.mjpg"}):
            self.assertEqual(resolve_stream_url(args), "http://env.example/live.mjpg")

    def test_missing_parameters_use_code_defaults(self):
        args = build_parser().parse_args(["--camera-url-env", "MISSING_TEST_CAMERA_URL"])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_stream_url(args), DEFAULT_CAMERA_URL)
        self.assertEqual(args.camera_id, DEFAULT_CAMERA_ID)
        self.assertEqual(args.camera_name, DEFAULT_CAMERA_NAME)
        self.assertEqual(args.port, DEFAULT_WEB_PORT)
        self.assertEqual(args.ai_fps, DEFAULT_AI_FPS)
        self.assertEqual(DEFAULT_AI_FPS, 5.0)
        self.assertEqual((args.ai_frame_width, args.ai_frame_height), (1280, 720))
        self.assertEqual(args.object_input_size, DEFAULT_OBJECT_INPUT_SIZE)
        self.assertEqual(args.object_classes, DEFAULT_OBJECT_CLASSES)
        self.assertEqual(DEFAULT_OBJECT_MODEL, "person_forklift_combined.onnx")
        self.assertEqual(args.object_tile_grid, "none")
        self.assertEqual(args.object_tile_overlap, 0.20)
        self.assertEqual(args.risk_warning_gap, 0.08)
        self.assertEqual(args.risk_critical_gap, 0.03)
        self.assertEqual(args.risk_persistence_seconds, 1.0)
        self.assertEqual(args.risk_realarm_seconds, 60.0)
        self.assertEqual(args.event_clip_pre_seconds, 5.0)
        self.assertEqual(args.event_clip_post_seconds, 10.0)

    def test_two_class_training_model_options(self):
        args = build_parser().parse_args([
            "--object-model", "models/person_forklift_cpu.onnx",
            "--object-classes", "forklift, person",
        ])
        self.assertEqual(str(args.object_model), "models\\person_forklift_cpu.onnx")
        self.assertEqual(parse_object_classes(args.object_classes), ("forklift", "person"))

    def test_object_classes_reject_empty_and_duplicates(self):
        with self.assertRaises(ValueError):
            parse_object_classes(" , ")
        with self.assertRaises(ValueError):
            parse_object_classes("person,person")

    def test_tiled_detection_options(self):
        args = build_parser().parse_args([
            "--object-tile-grid", "2x2",
            "--object-tile-overlap", "0.25",
            "--object-confidence", "0.40",
        ])
        self.assertEqual(args.object_tile_grid, "2x2")
        self.assertEqual(args.object_tile_overlap, 0.25)
        self.assertEqual(args.object_confidence, 0.40)


if __name__ == "__main__":
    unittest.main()
