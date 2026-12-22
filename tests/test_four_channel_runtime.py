import json
import tempfile
import time
import unittest
from pathlib import Path

from edge_vision.application_runtime import VideoApplicationRuntime
from edge_vision.config import JsonConfigStore, MAX_ACTIVE_CAMERAS
from edge_vision.domain import CameraConfig
from edge_vision.detection_storage_config import DetectionStorageConfig
from edge_vision.video_recording import VideoRecordingConfig
from tests.test_application_runtime import Model, Source


class FourChannelRuntimeTests(unittest.TestCase):
    def test_four_channels_run_ai_and_keep_state_isolated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config" / "cameras.json"
            store = JsonConfigStore(config_path)
            cameras = [
                CameraConfig(
                    f"camera{index}",
                    f"Fixture {index}",
                    f"http://example.test/live/video{index}.mjpg",
                    ai_fps=5,
                    display_fps=15,
                )
                for index in range(1, 5)
            ]
            store.save_cameras(cameras)
            store.save_detection_storage(DetectionStorageConfig())
            for camera in cameras:
                store.save_video_recording(
                    VideoRecordingConfig(enabled=False), camera_id=camera.id
                )
            document = json.loads(config_path.read_text(encoding="utf-8"))
            document["video_judgment"] = {"enabled": True}
            config_path.write_text(json.dumps(document), encoding="utf-8")

            sources = []
            models = []

            def source_factory(camera):
                value = Source(camera)
                sources.append(value)
                return value

            def model_factory(kind, path):
                value = Model(kind)
                models.append(value)
                return value

            runtime = VideoApplicationRuntime(
                store,
                root,
                store.load_cameras(),
                existing_camera=cameras[0],
                source_factory=source_factory,
                model_factory=model_factory,
            )
            runtime.start()
            try:
                deadline = time.monotonic() + 3
                while (
                    any(runtime.judgments[camera.id].get(camera.id) is None for camera in cameras)
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                snapshots = {
                    camera.id: runtime.judgments[camera.id].get(camera.id)
                    for camera in cameras
                }
                self.assertTrue(all(snapshot is not None for snapshot in snapshots.values()))
                self.assertEqual(
                    {camera_id: snapshot.camera_id for camera_id, snapshot in snapshots.items()},
                    {camera.id: camera.id for camera in cameras},
                )
                self.assertEqual(len(runtime.workers), 4)
                self.assertEqual(len(runtime.recorders), 4)
                self.assertEqual(len(runtime.supervisor.health()), 4)
                self.assertTrue(all(item.state.value == "streaming" for item in runtime.supervisor.health()))
                self.assertTrue(all(worker.period == 0.2 for worker in runtime.workers))
            finally:
                runtime.close()

            self.assertEqual(len(sources), 4)
            self.assertCountEqual([model.kind for model in models], ["objects", "ppe", "pose"])
            self.assertTrue(all(source.closed for source in sources))
            self.assertTrue(all(model.closed for model in models))


if __name__ == "__main__":
    unittest.main()
