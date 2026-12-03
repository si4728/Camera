"""Real loopback protocol tests; no physical camera or external endpoint is contacted."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
import xml.etree.ElementTree as ET
from urllib.request import parse_http_list, parse_keqv_list

from edge_vision.onvif_client import OnvifClient, OnvifError, text
from tests.test_camera_connection import fake_device


class CameraConnectionLoopbackTests(unittest.TestCase):
    def test_connection_api_real_http_job_and_status(self):
        import json
        import time
        from urllib.request import Request, urlopen
        from edge_vision.camera_connect import ConnectionDiagnostics, probe_camera
        from edge_vision.connection_runtime import ManagedFrameSource
        from edge_vision.stream import StreamSupervisor
        from edge_vision.web import WebApplication, ManagementServer
        from tests.test_connection_runtime import Frames, camera
        app = WebApplication([camera()], StreamSupervisor(lambda c: None))
        app.connection_diagnostics = ConnectionDiagnostics(probe=lambda c, **kwargs: probe_camera(c,
            source_factory=lambda cam: ManagedFrameSource(cam, source_factory=lambda *args: Frames()), **kwargs))
        server = ManagementServer(app, port=0)
        server.start()
        try:
            host, port = server.address
            url = f'http://{host}:{port}/api/v1/cameras/cam/connection'
            with urlopen(Request(url, data=b'{}', headers={'Content-Type': 'application/json'}), timeout=2) as result:
                self.assertEqual(result.status, 202)
            deadline = time.monotonic()+2
            while time.monotonic() < deadline:
                with urlopen(url, timeout=2) as result:
                    state = json.load(result)
                if not state['running']:
                    break
                time.sleep(.01)
            self.assertTrue(state['success'])
            self.assertEqual(state['frames'], 3)
        finally:
            server.stop()

    def test_onvif_real_soap_and_http_digest_round_trip(self):
        challenges, verified = [], []
        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'
            def do_POST(self):
                payload = self.rfile.read(int(self.headers['Content-Length']))
                auth = self.headers.get('Authorization', '')
                if not auth.startswith('Digest '):
                    challenges.append(1)
                    self.send_response(401)
                    self.send_header('WWW-Authenticate', 'Digest realm="camera", nonce="fixture-nonce", qop="auth", algorithm=MD5')
                    self.end_headers()
                    return
                fields = parse_keqv_list(parse_http_list(auth[7:]))
                md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
                ha1, ha2 = md5('operator:camera:fixture-password'), md5('POST:' + fields['uri'])
                expected = md5(':'.join([ha1, fields['nonce'], fields['nc'], fields['cnonce'], 'auth', ha2]))
                root = ET.fromstring(payload)
                nonce = base64.b64decode(text(root, 'Nonce'))
                digest = base64.b64encode(hashlib.sha1(nonce + text(root, 'Created').encode() + b'fixture-password').digest()).decode()
                if fields['response'] != expected or text(root, 'Password') != digest:
                    self.send_response(403)
                    self.end_headers()
                    return
                verified.append(1)
                action = self.headers['SOAPAction'].strip('"')
                data = fake_device()(self.path, action, payload).replace(b'camera.test', f'127.0.0.1:{self.server.server_port}'.encode())
                self.send_response(200)
                self.send_header('Content-Type', 'application/soap+xml')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/onvif/device_service'
            profiles = OnvifClient(url, ('operator', 'fixture-password'), timeout=2).profiles()
            self.assertEqual([p.token for p in profiles], ['sub', 'main'])
            self.assertEqual(len(verified), 4)
            self.assertEqual(len(challenges), 4)
            with self.assertRaisesRegex(OnvifError, 'authentication_failed'):
                OnvifClient(url, ('operator', 'incorrect'), timeout=2).profiles()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)
