import time
import unittest
import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from edge_vision.domain import CameraConfig, Frame, WorkerState, utc_now
from edge_vision.stream import (
    BackoffPolicy,
    FFmpegFrameSource,
    FrameBroker,
    HttpMjpegFrameSource,
    StreamSupervisor,
    StreamWorker,
    default_source_factory,
)


class FiniteSource:
    def __init__(self, camera_id: str, frames: int):
        self.camera_id = camera_id
        self.frames = frames
        self.sequence = 0

    def open(self):
        pass

    def read(self):
        if self.sequence >= self.frames:
            raise ConnectionError("planned disconnect")
        self.sequence += 1
        return Frame(self.camera_id, self.sequence, utc_now(), b"frame")

    def close(self):
        pass


class StreamTests(unittest.TestCase):
    def test_broker_drops_oldest_frame(self):
        broker = FrameBroker(capacity=2)
        for sequence in range(1, 4):
            broker.publish(Frame("cam", sequence, utc_now(), b"x"))
        self.assertEqual(broker.dropped_frames, 1)
        self.assertEqual(broker.take(0.1).sequence, 2)
        self.assertEqual(broker.take(0.1).sequence, 3)

    def test_backoff_is_bounded(self):
        policy = BackoffPolicy(1, 8, 2, 0)
        self.assertEqual([policy.delay(i) for i in range(1, 6)], [1, 2, 4, 8, 8])

    def test_worker_reconnects_and_recovers_streaming(self):
        camera = CameraConfig("cam", "Test", "rtsp://127.0.0.1/live")
        broker = FrameBroker(20)
        attempts = 0

        def factory(_camera):
            nonlocal attempts
            attempts += 1
            return FiniteSource("cam", 1 if attempts == 1 else 100000)

        worker = StreamWorker(
            camera,
            factory,
            broker,
            BackoffPolicy(0.001, 0.001, 1, 0),
        )
        worker.start()
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            health = worker.health()
            if health.reconnects >= 1 and health.received_frames >= 2:
                break
            time.sleep(0.005)
        worker.stop()
        health = worker.health()
        self.assertGreaterEqual(health.reconnects, 1)
        self.assertGreaterEqual(health.received_frames, 2)
        self.assertEqual(health.state, WorkerState.STOPPED)

    def test_disabled_camera_does_not_start(self):
        camera = CameraConfig("cam", "Off", "rtsp://127.0.0.1/live", enabled=False)
        worker = StreamWorker(camera, lambda c: FiniteSource(c.id, 1), FrameBroker())
        worker.start()
        self.assertEqual(worker.health().state, WorkerState.DISABLED)

    def test_supervisor_isolates_and_removes_workers(self):
        supervisor = StreamSupervisor(
            lambda camera: FiniteSource(camera.id, 100000),
            backoff=BackoffPolicy(0.001, 0.001, 1, 0),
        )
        first = CameraConfig("one", "One", "rtsp://127.0.0.1/one")
        second = CameraConfig("two", "Two", "rtsp://127.0.0.1/two")
        supervisor.apply([first, second])
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline and len(supervisor.health()) != 2:
            time.sleep(0.005)
        supervisor.apply([second])
        self.assertEqual([item.camera_id for item in supervisor.health()], ["two"])
        with self.assertRaises(KeyError):
            supervisor.broker("one")
        supervisor.stop_all()

    def test_http_mjpeg_with_basic_auth(self):
        jpeg = b"\xff\xd8\xff\xc0\x00\x11\x08\x00\x02\x00\x03" + (b"\x00" * 10) + b"\xff\xd9"
        expected_auth = "Basic " + base64.b64encode(b"user:pass").decode("ascii")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n")

            def log_message(self, format, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        camera = CameraConfig(
            "mjpeg", "MJPEG", f"http://user:pass@127.0.0.1:{server.server_port}/video.mjpg"
        )
        source = HttpMjpegFrameSource(camera, read_size=64)
        try:
            source.open()
            frame = source.read()
            self.assertEqual((frame.width, frame.height, frame.codec), (3, 2, "mjpeg"))
            self.assertEqual(frame.payload, jpeg)
            self.assertIsInstance(default_source_factory(camera), HttpMjpegFrameSource)
        finally:
            source.close()
            server.shutdown()
            server.server_close()

    def test_source_factory_routes_rtsp_and_http(self):
        rtsp = CameraConfig("rtsp", "RTSP", "rtsp://127.0.0.1/live")
        http = CameraConfig("http", "HTTP MJPEG", "http://127.0.0.1/live.mjpg")
        self.assertIsInstance(default_source_factory(rtsp), FFmpegFrameSource)
        self.assertIsInstance(default_source_factory(http), HttpMjpegFrameSource)


if __name__ == "__main__":
    unittest.main()
