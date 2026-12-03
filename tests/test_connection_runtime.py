from dataclasses import replace
from datetime import timedelta
import threading
import time
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

from edge_vision.domain import CameraConfig, Frame, utc_now, WorkerState
from edge_vision.connection_runtime import ManagedFrameSource, ConnectionFailure
from edge_vision.stream import StreamWorker, FrameBroker, BackoffPolicy


class Frames:
    def __init__(self, camera_id='cam', count=100, *, bad=False, stalled=False, repeated=False):
        self.camera_id = camera_id
        self.count = count
        self.bad, self.stalled, self.repeated = bad, stalled, repeated
        self.sequence = 0
        self.origin = utc_now()
        self.stop = threading.Event()
    def open(self):
        pass
    def read(self):
        self.stop.wait(.001)
        if self.sequence >= self.count:
            if self.stalled:
                self.stop.wait(5)
                raise ConnectionError('closed')
            raise EOFError()
        self.sequence += 1
        number = 1 if self.repeated else self.sequence
        return Frame(self.camera_id, number, self.origin+timedelta(milliseconds=number), b'x' if self.bad else b'\x00'*12, 2, 2, 'rgb24')
    def close(self):
        self.stop.set()


def camera(**changes):
    connection = {'enabled': True, 'transport_fallback': False, 'read_timeout_seconds': .1,
                  'candidates': [{'url': 'rtsp://camera.test/sub'}]}
    connection.update(changes)
    return CameraConfig('cam', 'Cam', 'rtsp://camera.test/main', connection=connection)


class ConnectionRuntimeTests(unittest.TestCase):
    def test_failure_falls_back_and_last_good_is_reused(self):
        calls, history = [], {}
        def factory(cam, candidate):
            calls.append(candidate.url)
            if candidate.url.endswith('/main'):
                raise ConnectionError('private://user:secret@host?token=secret')
            return Frames()
        first = ManagedFrameSource(camera(), source_factory=factory)
        first.set_history(history)
        try:
            first.open()
            self.assertEqual(first.read().sequence, 1)
            self.assertTrue(first.status()['selected_url'].endswith('/sub'))
            self.assertNotIn('secret', str(first.status()))
        finally:
            first.close()
        calls.clear()
        second = ManagedFrameSource(camera(), source_factory=factory)
        second.set_history(history)
        try:
            second.open()
            self.assertEqual(calls, ['rtsp://camera.test/sub'])
        finally:
            second.close()

    def test_invalid_decoded_frame_and_frame_order_fall_back(self):
        for options in ({'bad': True}, {'repeated': True}):
            with self.subTest(options=options):
                source = ManagedFrameSource(camera(), source_factory=lambda cam, c: Frames(**options) if c.url.endswith('/main') else Frames())
                try:
                    source.open()
                    self.assertTrue(source.status()['selected_url'].endswith('/sub'))
                    self.assertEqual(source.status()['attempts'][0]['error'], 'invalid_frame' if options.get('bad') else 'invalid_frame_order')
                finally:
                    source.close()

    def test_frame_watchdog_demotes_failed_source_on_reconnect(self):
        history = {}
        def factory(cam, candidate):
            return Frames(count=2, stalled=True) if candidate.url.endswith('/main') else Frames()
        first = ManagedFrameSource(camera(), source_factory=factory)
        first.set_history(history)
        try:
            first.open()
            first.read(); first.read()
            with self.assertRaisesRegex(ConnectionFailure, 'frame_timeout'):
                first.read()
        finally:
            first.close()
        second = ManagedFrameSource(camera(), source_factory=factory)
        second.set_history(history)
        try:
            second.open()
            self.assertTrue(second.status()['selected_url'].endswith('/sub'))
        finally:
            second.close()

    def test_transport_fallback_and_no_implicit_tls_downgrade(self):
        calls = []
        def factory(cam, candidate):
            calls.append(candidate.transport)
            if candidate.transport == 'tcp':
                raise ConnectionError()
            return Frames()
        source = ManagedFrameSource(camera(transport_fallback=True), source_factory=factory)
        try:
            source.open()
            self.assertEqual(calls, ['tcp', 'udp'])
        finally:
            source.close()
        secure = replace(camera(), stream_url='rtsps://camera.test/main')
        managed = ManagedFrameSource(secure, source_factory=lambda *args: Frames())
        candidates = managed._candidates(time.monotonic()+1)
        self.assertEqual([c.url for c in candidates], ['rtsps://camera.test/main'])

    def test_auth_failure_does_not_retry_every_transport(self):
        calls = []
        def factory(cam, candidate):
            calls.append(candidate)
            raise HTTPError(candidate.url, 401, 'private', {}, None)
        source = ManagedFrameSource(camera(transport_fallback=True), source_factory=factory)
        with self.assertRaisesRegex(ConnectionFailure, 'authentication_failed'):
            source.open()
        self.assertEqual(len(calls), 1)

    def test_worker_pauses_after_auth_failure_until_reconfigured(self):
        calls = []
        def factory(cam):
            calls.append(cam.id)
            raise ConnectionFailure('authentication_failed')
        worker = StreamWorker(camera(), factory, FrameBroker(), BackoffPolicy(.001, .001, 1, 0))
        worker.start()
        deadline = time.monotonic()+1
        while time.monotonic() < deadline and worker.health().state != WorkerState.AUTH_REQUIRED:
            time.sleep(.01)
        self.assertEqual(worker.health().state, WorkerState.AUTH_REQUIRED)
        self.assertEqual(calls, ['cam'])
        worker.stop()

    def test_onvif_candidates_flow_into_runtime_and_cache(self):
        from edge_vision.onvif_client import MediaProfile
        cam = replace(camera(onvif_url='http://camera.test/device', candidates=[]), stream_url='')
        client = Mock()
        client.profiles.return_value = [MediaProfile('sub', 'Sub', 'rtsp://camera.test/sub', 'H264', 640, 360, 15, 'Media2')]
        constructor = Mock(return_value=client)
        history = {}
        for _ in range(2):
            source = ManagedFrameSource(cam, source_factory=lambda *args: Frames(), onvif_factory=constructor)
            source.set_history(history)
            try:
                source.open()
                self.assertEqual(source.status()['profile'], 'Sub')
            finally:
                source.close()
        self.assertEqual(client.profiles.call_count, 1)

    def test_nvr_sources_require_explicit_selection(self):
        from edge_vision.onvif_client import MediaProfile
        profiles = [MediaProfile('a', 'A', 'rtsp://camera.test/a', 'H264', 640, 360, 15, 'Media2', 'channel1'),
                    MediaProfile('b', 'B', 'rtsp://camera.test/b', 'H264', 640, 360, 15, 'Media2', 'channel2')]
        client = Mock(); client.profiles.return_value = profiles
        cam = replace(camera(onvif_url='http://camera.test/device', candidates=[]), stream_url='')
        source = ManagedFrameSource(cam, source_factory=lambda *args: Frames(), onvif_factory=Mock(return_value=client))
        with self.assertRaisesRegex(ConnectionFailure, 'onvif_source_selection_required'):
            source.open()
        selected = replace(cam, connection={**cam.connection, 'onvif_source_token': 'channel2'})
        source = ManagedFrameSource(selected, source_factory=lambda *args: Frames(), onvif_factory=Mock(return_value=client))
        try:
            source.open()
            self.assertTrue(source.status()['selected_url'].endswith('/b'))
        finally:
            source.close()

    def test_finite_mp4_ends_without_reconnect(self):
        cam = replace(camera(candidates=[]), stream_url='http://camera.test/file.mp4')
        source = ManagedFrameSource(cam, source_factory=lambda *args: Frames(count=2))
        try:
            source.open(); source.read(); source.read()
            with self.assertRaises(EOFError):
                source.read()
            self.assertEqual(source.status()['state'], 'finished')
        finally:
            source.close()

    def test_worker_reconnects_from_stall_and_keeps_health(self):
        instances = []
        def factory(cam):
            managed = ManagedFrameSource(cam, source_factory=lambda c, candidate: Frames(count=2, stalled=True) if candidate.url.endswith('/main') else Frames(count=100000))
            instances.append(managed)
            return managed
        worker = StreamWorker(camera(), factory, FrameBroker(), BackoffPolicy(.001, .001, 1, 0))
        worker.start()
        deadline = time.monotonic()+2
        while time.monotonic() < deadline:
            health = worker.health()
            if health.connection.get('selected_url', '').endswith('/sub'):
                break
            time.sleep(.01)
        worker.stop()
        self.assertGreaterEqual(health.reconnects, 1)
        self.assertTrue(health.connection['selected_url'].endswith('/sub'))
        self.assertIsNone(health.last_error)
        self.assertFalse(any(s._session.thread.is_alive() for s in instances if s._session))

    def test_no_streaming_state_before_first_frame_and_backoff_is_bounded(self):
        source = Frames(count=0, stalled=True)
        worker = StreamWorker(camera(), lambda c: source, FrameBroker())
        worker.start()
        try:
            time.sleep(.02)
            self.assertEqual(worker.health().state, WorkerState.CONNECTING)
        finally:
            worker.stop()
        self.assertEqual(BackoffPolicy().delay(100000, .5), 30)

    def test_stuck_adapter_is_quarantined_instead_of_leaking_new_threads(self):
        release = threading.Event()
        class Stuck:
            def open(self):
                release.wait(10)
            def read(self):
                raise ConnectionError()
            def close(self):
                pass
        factory = Mock(return_value=Stuck())
        history = {}
        first = ManagedFrameSource(camera(), source_factory=factory)
        first.set_history(history)
        try:
            with self.assertRaisesRegex(ConnectionFailure, 'cleanup_incomplete'):
                first.open()
            second = ManagedFrameSource(camera(), source_factory=factory)
            second.set_history(history)
            with self.assertRaisesRegex(ConnectionFailure, 'cleanup_incomplete'):
                second.open()
            self.assertEqual(factory.call_count, 1)
        finally:
            release.set()
            history['retired_session'].close(1)
