import tempfile
import unittest
from pathlib import Path

from edge_vision.config import CameraRegistry, JsonConfigStore, MAX_ACTIVE_CAMERAS
from edge_vision.domain import CameraConfig, Transport, normalize_stream_url


class ConfigTests(unittest.TestCase):
    def test_registry_round_trip_and_remove(self):
        with tempfile.TemporaryDirectory() as directory:
            store = JsonConfigStore(Path(directory) / "config.json")
            registry = CameraRegistry(store)
            camera = CameraConfig(
                "cam-01", "Gate", "rtsp://operator:secret@10.0.0.2/live", transport=Transport.TCP
            )
            registry.upsert(camera)
            loaded = CameraRegistry(store).get("cam-01")
            self.assertEqual(loaded.name, "Gate")
            self.assertNotIn("secret", loaded.safe_stream_url)
            registry.remove("cam-01")
            self.assertEqual(CameraRegistry(store).list(), [])

    def test_rejects_invalid_camera(self):
        with self.assertRaises(ValueError):
            CameraConfig("x", "bad", "ftp://example.test/video").validate()

        with self.assertRaises(ValueError):
            CameraConfig("x", "bad fps", "rtsp://example.test/a", ai_fps=20, display_fps=10).validate()

        with self.assertRaisesRegex(ValueError, "16:9"):
            CameraConfig(
                "x", "bad ratio", "rtsp://example.test/a",
                ai_width=1024, ai_height=768,
            ).validate()

    def test_normalizes_common_rtsp_typo_and_escaped_separator(self):
        self.assertEqual(normalize_stream_url(r"rstp\://example.test/live"), "rtsp://example.test/live")
        self.assertEqual(normalize_stream_url("rstp://example.test/live"), "rtsp://example.test/live")
        camera = CameraConfig("cam", "Camera", r"rtsp\://example.test/live")
        camera.validate()
        self.assertEqual(camera.stream_url, "rtsp://example.test/live")

    def test_normalizes_markdown_wrapped_http_url(self):
        wrapped = "[http://user:pass@example.test/live.mjpg](http://user:pass@example.test/live.mjpg)"
        camera = CameraConfig("cam", "Camera", wrapped)
        camera.validate()
        self.assertEqual(camera.stream_url, "http://user:pass@example.test/live.mjpg")

    def test_active_camera_limit_is_enforced_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            store = JsonConfigStore(Path(directory) / "config.json")
            registry = CameraRegistry(store)
            for index in range(1, MAX_ACTIVE_CAMERAS + 1):
                registry.upsert(CameraConfig(
                    f"camera{index}", f"Camera {index}",
                    f"http://example.test/live/video{index}.mjpg",
                ))
            self.assertEqual(len(registry.list()), MAX_ACTIVE_CAMERAS)
            with self.assertRaisesRegex(ValueError, f"at most {MAX_ACTIVE_CAMERAS} cameras may be enabled"):
                registry.upsert(CameraConfig(
                    "overflow", "Overflow", "http://example.test/live/overflow.mjpg"
                ))
            self.assertEqual(len(registry.list()), MAX_ACTIVE_CAMERAS)
            self.assertEqual(len(CameraRegistry(store).list()), MAX_ACTIVE_CAMERAS)

    def test_disabled_spare_camera_does_not_consume_active_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            store = JsonConfigStore(Path(directory) / "config.json")
            cameras = [
                CameraConfig(f"camera{i}", f"Camera {i}", f"rtsp://example.test/{i}")
                for i in range(1, 5)
            ]
            cameras.append(CameraConfig("spare", "Spare", "", enabled=False))
            store.save_cameras(cameras)
            self.assertEqual(len(store.load_cameras()), 5)


if __name__ == "__main__":
    unittest.main()
