import json
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from http.server import BaseHTTPRequestHandler
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from edge_vision.domain import CameraConfig, Frame, utc_now
from edge_vision.stream import StreamSupervisor
from edge_vision.web import ManagementServer, WebApplication
from edge_vision.roi_config import JsonRoiStore
from edge_vision.events import Event, SqliteEventStore
from edge_vision.evidence import EventEvidenceStore
from edge_vision.clips import EventClipRecorder
from edge_vision.labeling import LabelingStore
import cv2
import numpy as np


class RepeatingJpegSource:
    def __init__(self, camera_id):
        self.camera_id = camera_id
        self.sequence = 0
        self.opened = False

    def open(self):
        self.opened = True

    def read(self):
        if not self.opened:
            raise RuntimeError("closed")
        time.sleep(0.01)
        self.sequence += 1
        return Frame(self.camera_id, self.sequence, utc_now(), b"\xff\xd8test\xff\xd9", 1, 1, "mjpeg")

    def close(self):
        self.opened = False


class WebTests(unittest.TestCase):
    def test_disconnected_json_client_does_not_retry_training_response(self):
        manager = Mock()
        manager.summary.return_value = {"jobs": []}
        handler_type = WebApplication([], StreamSupervisor(lambda camera: None), training_manager=manager).handler_type()
        for error in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            for stage in ("headers", "body"):
                with self.subTest(error=error, stage=stage):
                    handler = handler_type.__new__(handler_type)
                    handler._headers = Mock(side_effect=error() if stage == "headers" else None)
                    handler.wfile = Mock()
                    if stage == "body":
                        handler.wfile.write.side_effect = error()
                    handler._training_status()
                    self.assertTrue(handler.close_connection)
                    self.assertEqual(handler._headers.call_count, 1)

    def test_request_disconnect_is_quiet_but_other_errors_propagate(self):
        handler_type = WebApplication([], StreamSupervisor(lambda camera: None)).handler_type()
        handler = handler_type.__new__(handler_type)
        for error in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            with patch.object(BaseHTTPRequestHandler, "handle", side_effect=error()):
                handler.handle()
                self.assertTrue(handler.close_connection)
        with patch.object(BaseHTTPRequestHandler, "handle", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                handler.handle()

    def test_rtsp_rgb_frame_is_encoded_for_snapshot_and_live_without_devices(self):
        camera = CameraConfig("cam", "Mock RTSP", "rtsp://example.test/mock")
        supervisor = StreamSupervisor(lambda item: RepeatingJpegSource(item.id))
        supervisor.apply([camera])
        supervisor.stop_all()
        rgb = np.zeros((40, 60, 3), np.uint8)
        rgb[:, :, 0] = 255
        supervisor.broker("cam").publish(Frame("cam", 99, utc_now(), rgb.tobytes(), 60, 40, "rgb24"))
        server = ManagementServer(WebApplication([camera], supervisor), port=0)
        server.start()
        base = f"http://{server.address[0]}:{server.address[1]}"
        try:
            with urlopen(base + "/api/v1/cameras/cam/snapshot", timeout=2) as response:
                jpeg = response.read()
            decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(tuple(decoded[0, 0]), (0, 0, 254))
            with urlopen(base + "/live/cam.mjpg", timeout=2) as response:
                self.assertIn(b"multipart/x-mixed-replace", response.headers["Content-Type"].encode())
                boundary = response.readline()
                self.assertEqual(boundary.strip(), b"--frame")
                self.assertEqual(response.readline().strip(), b"Content-Type: image/jpeg")
                size = int(response.readline().split(b":", 1)[1])
                self.assertEqual(response.readline(), b"\r\n")
                self.assertEqual(response.read(size), jpeg)
            self.assertEqual(supervisor.broker("cam").latest().codec, "rgb24")
        finally:
            server.stop()

    def test_health_camera_snapshot_and_dashboard(self):
        camera = CameraConfig("cam", "Test Camera", "http://user:secret@example.test/live.mjpg")
        supervisor = StreamSupervisor(lambda item: RepeatingJpegSource(item.id))
        supervisor.apply([camera])
        server = ManagementServer(WebApplication([camera], supervisor), port=0)
        server.start()
        base = f"http://{server.address[0]}:{server.address[1]}"
        try:
            deadline = time.monotonic() + 1
            while supervisor.broker("cam").latest() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            with urlopen(base + "/api/v1/health") as response:
                health = json.load(response)
            self.assertEqual(health[0]["camera_id"], "cam")
            with urlopen(base + "/api/v1/cameras") as response:
                cameras = json.load(response)
            self.assertNotIn("secret", cameras[0]["stream_url"])
            with urlopen(base + "/api/v1/cameras/cam/status") as response:
                status = json.load(response)
            self.assertEqual((status["width"], status["height"], status["codec"]), (1, 1, "mjpeg"))
            with urlopen(base + "/api/v1/cameras/cam/snapshot") as response:
                self.assertEqual(response.read(), b"\xff\xd8test\xff\xd9")
            with urlopen(base + "/") as response:
                dashboard = response.read()
            self.assertIn(b"Test Camera", dashboard)
            self.assertIn(b"/assets/app.js", dashboard)
            self.assertIn("최근 지게차·사람 근접 경보".encode("utf-8"), dashboard)
            self.assertIn("라벨링".encode("utf-8"), dashboard)
            self.assertIn("스크린샷을 저장하는 중입니다.".encode("utf-8"), dashboard)
            with urlopen(base + "/assets/app.js") as response:
                script = response.read()
                self.assertIn(b"setInterval", script)
                self.assertIn(b"labeling-modal').hidden", script)
                self.assertIn(b"cards.forEach(update)", script)
                self.assertIn(b"forklift", script)
                self.assertIn(b"updateEvents", script)
                self.assertIn(b"setupLabeling", script)
                self.assertLess(
                    script.index(b"/labeling/captures"),
                    script.index(b"else await loadClasses()"),
                )
        finally:
            server.stop()
            supervisor.stop_all()

    def test_non_loopback_bind_is_rejected_before_listen(self):
        supervisor = StreamSupervisor(lambda item: RepeatingJpegSource(item.id))
        app = WebApplication([], supervisor)
        with self.assertRaises(ValueError):
            ManagementServer(app, host="0.0.0.0", port=0)

    def test_event_list_and_evidence_image_api(self):
        supervisor = StreamSupervisor(lambda item: RepeatingJpegSource(item.id))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = SqliteEventStore(root / "events.db")
            evidence = EventEvidenceStore(root / "evidence")
            clips = EventClipRecorder(root / "clips", fps=1, post_seconds=0)
            occurred_at = datetime(2026, 10, 4, tzinfo=timezone.utc)
            event = Event(
                "event-api", "cam", "camera", "risk-rule", "forklift_person_risk",
                occurred_at, 0.9, "forklift-1+person-2",
            )
            ok, jpeg = cv2.imencode(".jpg", np.zeros((40, 60, 3), dtype=np.uint8))
            self.assertTrue(ok)
            event = evidence.save(
                event, Frame("cam", 3, occurred_at, jpeg.tobytes(), 60, 40, "mjpeg"), []
            )
            clips.observe(Frame("cam", 3, occurred_at, jpeg.tobytes(), 60, 40, "mjpeg"))
            event = clips.start(event)
            events.add(event)
            server = ManagementServer(
                WebApplication(
                    [], supervisor, event_store=events, evidence_store=evidence,
                    clip_recorder=clips,
                ),
                port=0,
            )
            server.start()
            base = f"http://{server.address[0]}:{server.address[1]}"
            try:
                with urlopen(base + "/api/v1/events") as response:
                    payload = json.load(response)
                self.assertEqual(payload[0]["event_id"], "event-api")
                self.assertEqual(payload[0]["image_url"], "/api/v1/events/event-api/image")
                self.assertEqual(payload[0]["clip_url"], "/api/v1/events/event-api/clip")
                with urlopen(base + payload[0]["image_url"]) as response:
                    self.assertEqual(response.headers.get_content_type(), "image/jpeg")
                    self.assertGreater(len(response.read()), 100)
                with urlopen(base + payload[0]["clip_url"]) as response:
                    self.assertEqual(response.headers.get_content_type(), "video/mp4")
                    self.assertGreater(len(response.read()), 100)
            finally:
                server.stop()

    def test_roi_api_persists_and_validates_polygons(self):
        camera = CameraConfig("cam", "Test", "http://example.test/live.mjpg")
        supervisor = StreamSupervisor(lambda item: RepeatingJpegSource(item.id))
        with tempfile.TemporaryDirectory() as directory:
            store = JsonRoiStore(Path(directory) / "roi.json")
            server = ManagementServer(WebApplication([camera], supervisor, store), port=0)
            server.start()
            base = f"http://{server.address[0]}:{server.address[1]}"
            try:
                body = json.dumps({
                    "schema_version": 1,
                    "rois": [{
                        "roi_id": "work-zone",
                        "name": "작업 구역",
                        "excluded": False,
                        "points": [[0.1, 0.1], [0.9, 0.1], [0.5, 0.8]],
                    }],
                }).encode("utf-8")
                request = Request(
                    base + "/api/v1/cameras/cam/rois",
                    data=body,
                    method="PUT",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request) as response:
                    saved = json.load(response)
                self.assertEqual(saved["rois"][0]["name"], "작업 구역")
                with urlopen(base + "/api/v1/cameras/cam/rois") as response:
                    loaded = json.load(response)
                self.assertEqual(loaded, saved)

                invalid = Request(
                    base + "/api/v1/cameras/cam/rois",
                    data=json.dumps({"rois": [{"roi_id": "bad", "name": "Bad", "points": [[0, 0], [1, 1]]}]}).encode(),
                    method="PUT",
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(HTTPError) as error:
                    urlopen(invalid)
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
            finally:
                server.stop()

    def test_labeling_capture_class_edit_image_and_annotation_api(self):
        camera = CameraConfig("cam", "Label Camera", "http://example.test/live.mjpg")
        supervisor = StreamSupervisor(lambda item: RepeatingJpegSource(item.id))
        supervisor.apply([camera])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            labeling = LabelingStore(root / "labeling")
            server = ManagementServer(
                WebApplication([camera], supervisor, labeling_store=labeling), port=0
            )
            server.start()
            base = f"http://{server.address[0]}:{server.address[1]}"
            try:
                deadline = time.monotonic() + 1
                while supervisor.broker("cam").latest() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                with urlopen(base + "/api/v1/labeling/classes") as response:
                    self.assertEqual(json.load(response)["classes"], ["forklift", "person", "drum"])
                classes_request = Request(
                    base + "/api/v1/labeling/classes",
                    data=json.dumps({"schema_version": 1, "classes": ["forklift", "person", "drum", "truck"]}).encode(),
                    method="PUT",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(classes_request) as response:
                    self.assertEqual(json.load(response)["classes"][-1], "truck")
                capture_request = Request(
                    base + "/api/v1/cameras/cam/labeling/captures", data=b"", method="POST"
                )
                with urlopen(capture_request) as response:
                    self.assertEqual(response.status, 201)
                    capture = json.load(response)
                self.assertEqual(capture["camera_id"], "cam")
                with urlopen(base + capture["image_url"]) as response:
                    self.assertEqual(response.read(), b"\xff\xd8test\xff\xd9")
                annotation_request = Request(
                    base + f"/api/v1/labeling/captures/{capture['capture_id']}/annotations",
                    data=json.dumps({
                        "schema_version": 1,
                        "boxes": [{"class_name": "person", "x1": .1, "y1": .2, "x2": .4, "y2": .8}],
                    }).encode(),
                    method="PUT",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(annotation_request) as response:
                    labeled = json.load(response)
                self.assertEqual(labeled["review_status"], "labeled")
                self.assertEqual(len(labeled["boxes"]), 1)
                self.assertTrue((root / "labeling" / "labels" / f"{capture['capture_id']}.txt").is_file())
            finally:
                server.stop()
                supervisor.stop_all()

    def test_incremental_training_status_start_job_and_log_api(self):
        class Training:
            def summary(self):
                return {
                    "labeled_images": 5, "minimum_labeled_images": 5,
                    "classes": ["forklift", "person", "drum"],
                    "class_order_compatible": True, "checkpoint": "weights/best.pt",
                    "checkpoint_available": True, "training_runtime_available": True,
                    "latest_job": None,
                }

            def start(self, options):
                self.options = options
                return {"job_id": "a" * 32, "status": "running"}

            def job(self, job_id):
                if job_id != "a" * 32:
                    raise KeyError(job_id)
                return {"job_id": job_id, "status": "running"}

            def log_tail(self, job_id):
                if job_id != "a" * 32:
                    raise KeyError(job_id)
                return "epoch 1/3"

        supervisor = StreamSupervisor(lambda item: RepeatingJpegSource(item.id))
        training = Training()
        server = ManagementServer(WebApplication([], supervisor, training_manager=training), port=0)
        server.start()
        base = f"http://{server.address[0]}:{server.address[1]}"
        try:
            with urlopen(base + "/api/v1/training/status") as response:
                self.assertEqual(json.load(response)["labeled_images"], 5)
            request = Request(
                base + "/api/v1/training/jobs",
                data=json.dumps({"epochs": 3, "batch": 1, "imgsz": 320, "device": "cpu"}).encode(),
                method="POST", headers={"Content-Type": "application/json"},
            )
            with urlopen(request) as response:
                job = json.load(response)
            self.assertEqual(job["status"], "running")
            self.assertEqual(training.options["device"], "cpu")
            with urlopen(base + f"/api/v1/training/jobs/{job['job_id']}/log") as response:
                self.assertEqual(response.read(), b"epoch 1/3")
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
