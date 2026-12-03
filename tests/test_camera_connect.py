from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from edge_vision.camera_connect import main, probe_camera, ConnectionDiagnostics
from edge_vision.config import JsonConfigStore
from edge_vision.domain import CameraConfig
from edge_vision.connection_runtime import ManagedFrameSource
from edge_vision.stream import StreamSupervisor
from edge_vision.web import WebApplication
from tests.test_connection_runtime import Frames, camera


class CameraConnectTests(unittest.TestCase):
    def test_probe_reads_decoded_frames_without_writing_config(self):
        result = probe_camera(camera(), source_factory=lambda c: ManagedFrameSource(c, source_factory=lambda *args: Frames()))
        self.assertTrue(result['success'])
        self.assertEqual(result['frames'], 3)
        self.assertEqual(result['connection']['selected_url'], 'rtsp://camera.test/main')

    def test_register_saves_only_after_success_and_preserves_other_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory)/'cameras.json'
            config.write_text(json.dumps({'schema_version': 1, 'cameras': [], 'video_recording': {'defaults': {'nominal_fps': .1}}}), encoding='utf-8')
            args = ['--config', str(config), 'register', '--camera-id', 'new', '--onvif-url', 'http://camera.test/device']
            before = config.read_bytes()
            with patch('edge_vision.camera_connect.probe_camera', return_value={'success': False}), redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 1)
            self.assertEqual(config.read_bytes(), before)
            with patch('edge_vision.camera_connect.probe_camera', return_value={'success': True}), redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
            loaded = JsonConfigStore(config).load_cameras()[0]
            self.assertFalse(loaded.enabled)
            self.assertEqual(loaded.connection['onvif_url'], 'http://camera.test/device')
            self.assertEqual(json.loads(config.read_text())['video_recording']['defaults']['nominal_fps'], .1)

    def test_invalid_or_over_capacity_registration_does_not_probe(self):
        from edge_vision.config import MAX_ACTIVE_CAMERAS
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory)/'cameras.json'
            store = JsonConfigStore(config)
            store.save_cameras([CameraConfig(str(i), str(i), f'rtsp://camera.test/{i}') for i in range(MAX_ACTIVE_CAMERAS)])
            before = config.read_bytes()
            with patch('edge_vision.camera_connect.probe_camera') as probe, redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--config', str(config), 'register', '--camera-id', 'extra', '--url', 'rtsp://camera.test/extra', '--activate']), 1)
            probe.assert_not_called()
            self.assertEqual(config.read_bytes(), before)

    def test_diagnostics_busy_and_shutdown_interrupts_source(self):
        entered, release = threading.Event(), threading.Event()
        source = Mock()
        source.close.side_effect = release.set
        def probe(cam, on_source):
            on_source(source)
            entered.set()
            release.wait(2)
            return {'success': True}
        diagnostics = ConnectionDiagnostics(probe=probe)
        diagnostics.start(camera())
        self.assertTrue(entered.wait(1))
        with self.assertRaisesRegex(RuntimeError, 'busy'):
            diagnostics.start(camera())
        diagnostics.close()
        self.assertFalse(diagnostics.snapshot('cam')['running'])
        source.close.assert_called_once()

    def test_diagnostic_http_validation_and_dashboard_controls(self):
        app = WebApplication([camera()], StreamSupervisor(lambda c: None))
        app.connection_diagnostics = Mock()
        app.connection_diagnostics.start.return_value = {'running': True}
        handler_type = app.handler_type()
        def handler(body=b'{}', headers=None):
            h = handler_type.__new__(handler_type)
            h.path = '/api/v1/cameras/cam/connection'
            h.headers = {'Content-Length': str(len(body)), 'Host': 'localhost', **(headers or {})}
            h.rfile = io.BytesIO(body)
            h.wfile = io.BytesIO()
            h._json = Mock(); h._headers = Mock()
            return h
        h = handler(); h.do_POST()
        self.assertEqual(h._json.call_args.args[1], 202)
        app.connection_diagnostics.start.assert_called_once()
        for body, headers, expected in ((b'[]', {}, 400), (b'{"url":"http://other.test"}', {}, 400),
                                        (b'{}', {'Origin': 'http://other.test'}, 403)):
            h = handler(body, headers); h.do_POST()
            self.assertEqual(h._json.call_args.args[1], expected)
        h = handler(); h._dashboard()
        page = h.wfile.getvalue().decode()
        self.assertIn('class="connection-probe"', page)
        self.assertIn('class="onvif-discover"', page)

