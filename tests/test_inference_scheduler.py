from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from edge_vision.application_runtime import VideoApplicationRuntime
from edge_vision.config import JsonConfigStore
from edge_vision.domain import CameraConfig
from edge_vision.inference_scheduler import CameraModel, InferenceScheduler, SampleInterval
from edge_vision.roi_config import JsonRoiStore, RoiConfig
from edge_vision.server import build_parser
from edge_vision.vehicle_detection import VEHICLE_CLASSES
from tests.test_application_runtime import Model, Source
from tests.test_camera_enabled_controls import wait_for
from tests.test_safety_pipelines import frame


class SchedulerTests(unittest.TestCase):
    def test_fifo_across_models_and_release_on_failure(self):
        scheduler = InferenceScheduler(1, 1)
        order = []
        for camera in "abc":
            scheduler.activate(camera)

        def run(camera, kind):
            with scheduler.reserve(camera, kind):
                order.append(camera)
                if camera == "b":
                    raise ValueError("bad input")

        with ThreadPoolExecutor(2) as pool:
            with scheduler.reserve("a", "objects"):
                first = pool.submit(run, "b", "ppe")
                wait_for(lambda: scheduler.status()["waiting"] == 1)
                second = pool.submit(run, "c", "objects")
                wait_for(lambda: scheduler.status()["waiting"] == 2)
            with self.assertRaises(ValueError):
                first.result(timeout=2)
            second.result(timeout=2)
        self.assertEqual(order, ["b", "c"])
        self.assertEqual(scheduler.status()["cameras"]["b"]["ppe"]["errors"], 1)
        self.assertEqual(scheduler.status()["running"], [])

    def test_busy_model_allows_other_kinds_and_queued_camera_can_stop(self):
        from unittest.mock import patch
        with patch("edge_vision.inference_scheduler.os.cpu_count", return_value=4), \
             patch("edge_vision.inference_scheduler.os.process_cpu_count", return_value=4, create=True):
            scheduler = InferenceScheduler(2, 2)
            with self.assertRaises(ValueError):
                InferenceScheduler(2, 3)
        for camera in "abc":
            scheduler.activate(camera)
        def acquire(camera, kind):
            with scheduler.reserve(camera, kind):
                return sorted(scheduler.status()["running"])

        with ThreadPoolExecutor(2) as pool:
            with scheduler.reserve("a", "objects"):
                queued = pool.submit(acquire, "b", "objects")
                wait_for(lambda: scheduler.status()["waiting"] == 1)
                self.assertEqual(pool.submit(acquire, "c", "ppe").result(timeout=2), ["objects", "ppe"])
                scheduler.cancel("b")
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    queued.result(timeout=2)
        self.assertEqual(scheduler.status()["waiting"], 0)

    def test_trace_snapshot_survives_next_camera_and_wrong_camera_rejected(self):
        class Traced(Model):
            def infer(self, f):
                self.last_prediction_trace = {"camera": f.camera_id}
                return []
        scheduler = InferenceScheduler()
        shared = Traced("objects")
        a, b = [CameraModel(scheduler, c, "objects", shared) for c in "ab"]
        for camera in "ab":
            scheduler.activate(camera)
        a.infer(frame())
        b.infer(frame(camera="b"))
        self.assertEqual(a.last_prediction_trace, {"camera": "a"})
        self.assertEqual(b.last_prediction_trace, {"camera": "b"})
        with self.assertRaises(ValueError):
            b.infer(frame())

    def test_invalid_caps(self):
        for fps in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                SampleInterval(fps)


class FixtureModel(Model):
    closes = 0

    @property
    def descriptor(self):
        if self.kind == "vehicles":
            return replace(super().descriptor, labels=VEHICLE_CLASSES)
        return super().descriptor

    def infer(self, f):
        if self.kind == "vehicles":
            return []
        self.last_prediction_trace = {"owner": f.camera_id, "sequence": f.sequence}
        return super().infer(f)

    def close(self):
        self.closes += 1
        super().close()


class SharedRuntimeTests(unittest.TestCase):
    def make_runtime(self, count, *args, exclude=False):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        store = JsonConfigStore(root/"config/cameras.json")
        cameras = [CameraConfig(str(i), str(i), f"http://example.test/{i}") for i in range(count)]
        store.save_cameras(cameras)
        doc = store._document()
        doc["vehicle_detection"] = {"enabled": True}
        store._write_document(doc)
        if exclude:
            JsonRoiStore(root/"config/roi.json").replace("0", [
                RoiConfig("blocked", "Blocked", ((0, 0), (1, 0), (1, 1), (0, 1)), True)])
        models = []
        def factory(kind, path):
            models.append(FixtureModel(kind))
            return models[-1]
        runtime = VideoApplicationRuntime(store, root, cameras, existing_camera=cameras[0],
            source_factory=Source, model_factory=factory, args=build_parser().parse_args(args))
        self.addCleanup(runtime.close)
        return runtime, models

    def test_six_cameras_share_four_models_and_keep_independent_state(self):
        runtime, models = self.make_runtime(6, "--inference-slots", "1")
        runtime.start()
        wait_for(lambda: all(runtime.results.get(str(i)) for i in range(6)))
        self.assertCountEqual([m.kind for m in models], ["objects", "vehicles", "ppe", "pose"])
        self.assertEqual(len({id(w.tracker) for w in runtime.workers}), 6)
        self.assertEqual(len({id(p.fall_runner.pipeline) for p in runtime.judgments.values()}), 6)
        for camera, processor in runtime.judgments.items():
            result = processor.get(camera)
            self.assertEqual(result.prediction_trace["owner"], camera)
            self.assertEqual(result.prediction_trace["sequence"], result.frame_sequence)
            self.assertEqual(result.ppe[0].camera_id, camera)
            self.assertEqual(result.postures[0].camera_id, camera)
        for i in range(6):
            runtime.set_camera_enabled(str(i), False)
            self.assertTrue(all(m.closes == int(i == 5) for m in models))
        self.assertEqual(runtime.scheduler.status()["cameras"], {})
        runtime.set_camera_enabled("0", True)
        wait_for(lambda: runtime.results.get("0"))
        self.assertEqual(len(models), 8)
        runtime.close()
        self.assertTrue(all(m.closes == 1 for m in models))

    def test_live_roi_edit_reaches_ppe_without_restart(self):
        runtime, _ = self.make_runtime(1, exclude=True)
        runtime.start()
        processor = runtime.judgments["0"]
        wait_for(lambda: processor.get("0"))
        self.assertFalse(processor.get("0").objects)
        runtime.application.roi_store.replace("0", [])
        wait_for(lambda: processor.get("0").ppe)
        self.assertTrue(processor.get("0").objects)

    def test_optional_rate_caps_do_not_reuse_previous_frame_results(self):
        runtime, _ = self.make_runtime(2, "--vehicle-max-fps", "2", "--ppe-max-fps", "2")
        for camera in ("0", "1"):
            runtime.scheduler.activate(camera)
            detector = runtime._camera_detectors[camera]
            processor = runtime.judgments[camera]
            for seq, t in enumerate((0, .1, .5)):
                f = replace(frame(t, camera), sequence=seq)
                objects = [replace(d, track_id="1") for d in detector.infer(f)]
                result = processor.process(f, objects, prediction_trace=detector.last_prediction_trace)
                trace = result.prediction_trace
                self.assertEqual(trace["supplemental_vehicles"]["sampled"], seq != 1)
                self.assertEqual(trace["ppe_stage"]["rate_limited"], seq == 1)
                self.assertEqual(result.ppe_rate_limited, seq == 1)
                self.assertEqual(bool(result.ppe), seq != 1)
                self.assertTrue(result.objects)
            stats = runtime.scheduler.status()["cameras"][camera]
            self.assertEqual([stats[k]["calls"] for k in ("objects", "vehicles", "ppe")], [3, 2, 2])
