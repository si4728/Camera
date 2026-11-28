"""Mock-only channel isolation tests: no network, codecs or production devices."""
import threading
import time
import unittest

from edge_vision.domain import CameraConfig, Frame, WorkerState, utc_now
from edge_vision.stream import BackoffPolicy, StreamSupervisor


class ControlledSource:
    def __init__(self, camera_id, fail_first_read=False):
        self.camera_id = camera_id
        self.fail_first_read = fail_first_read
        self.sequence = 0
        self.closed = threading.Event()

    def open(self):
        pass

    def read(self):
        if self.fail_first_read:
            self.fail_first_read = False
            raise ConnectionError("mock disconnect")
        if self.closed.wait(.003):
            raise ConnectionError("mock closed")
        self.sequence += 1
        return Frame(self.camera_id, self.sequence, utc_now(), b"mock-no-device")

    def close(self):
        self.closed.set()


def wait_until(condition, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(.005)
    return condition()


class MultiChannelStreamTests(unittest.TestCase):
    def test_four_and_eight_channel_disconnect_isolation_and_bounded_queues(self):
        for channels in (4, 8):
            with self.subTest(channels=channels):
                attempts = {}
                sources = []
                lock = threading.Lock()

                def factory(camera):
                    with lock:
                        attempts[camera.id] = attempts.get(camera.id, 0) + 1
                        fail = camera.id == "cam0" and attempts[camera.id] == 1
                        source = ControlledSource(camera.id, fail)
                        sources.append(source)
                        return source

                supervisor = StreamSupervisor(factory, broker_capacity=2,
                    backoff=BackoffPolicy(.001, .001, 1, 0))
                cameras = [CameraConfig(f"cam{i}", f"Mock {i}", "rtsp://example.test/mock") for i in range(channels)]
                try:
                    supervisor.apply(cameras)
                    self.assertTrue(wait_until(lambda: all(h.received_frames >= 8 for h in supervisor.health())))
                    health = {h.camera_id: h for h in supervisor.health()}
                    self.assertEqual(health["cam0"].reconnects, 1)
                    for camera in cameras:
                        current = health[camera.id]
                        self.assertGreaterEqual(current.dropped_frames, 1)
                        self.assertEqual(current.state, WorkerState.STREAMING)
                        self.assertEqual(supervisor.broker(camera.id).latest().camera_id, camera.id)
                        if camera.id != "cam0":
                            self.assertEqual(current.reconnects, 0)
                    before = health["cam1"].received_frames
                    supervisor.apply(cameras[1:])
                    with self.assertRaises(KeyError):
                        supervisor.broker("cam0")
                    self.assertTrue(wait_until(lambda: next(h for h in supervisor.health() if h.camera_id == "cam1").received_frames > before))
                finally:
                    supervisor.stop_all()
                self.assertTrue(all(source.closed.is_set() for source in sources))
                self.assertTrue(all(h.state == WorkerState.STOPPED for h in supervisor.health()))

    def test_source_factory_failure_recovers_without_affecting_other_channels(self):
        attempts = {}

        def factory(camera):
            attempts[camera.id] = attempts.get(camera.id, 0) + 1
            if camera.id == "recover" and attempts[camera.id] == 1:
                raise RuntimeError("mock source construction failure")
            return ControlledSource(camera.id)

        supervisor = StreamSupervisor(factory, backoff=BackoffPolicy(.001, .001, 1, 0))
        try:
            supervisor.apply([CameraConfig(name, name, "rtsp://example.test/mock") for name in ("recover", "healthy")])
            self.assertTrue(wait_until(lambda: all(h.received_frames >= 2 for h in supervisor.health())))
            health = {h.camera_id: h for h in supervisor.health()}
            self.assertEqual(health["recover"].reconnects, 1)
            self.assertEqual(health["healthy"].reconnects, 0)
        finally:
            supervisor.stop_all()


if __name__ == "__main__":
    unittest.main()
