from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import sys
import traceback
import hashlib
from urllib.request import parse_http_list, parse_keqv_list

import cv2
import numpy as np

from edge_vision.domain import CameraConfig
from edge_vision.stream import default_source_factory, FFmpegFrameSource, HttpAutoFrameSource
from edge_vision.connection_runtime import ManagedFrameSource, ConnectionFailure


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg/FFprobe required')
class ProtocolLoopbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        cls.release = threading.Event()
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        for codec, name in (('libx264', 'h264'), ('libx265', 'hevc')):
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=64x48:rate=10',
                '-t', '2', '-an', '-c:v', codec, '-preset', 'ultrafast', '-threads', '1', '-g', '5',
                *(['-x265-params', 'pools=1:frame-threads=1:log-level=error'] if codec == 'libx265' else []),
                '-pix_fmt', 'yuv420p', str(cls.root/f'{name}.mp4')], check=True, capture_output=True, timeout=20, creationflags=flags)
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(cls.root/'h264.mp4'), '-c:v', 'copy',
            '-hls_time', '0.5', '-hls_list_size', '0', str(cls.root/'playlist.m3u8')], check=True, capture_output=True, timeout=10, creationflags=flags)
        cls.jpeg = cv2.imencode('.jpg', np.full((48, 64, 3), (20, 40, 90), np.uint8))[1].tobytes()
        jpeg, release, root = cls.jpeg, cls.release, cls.root
        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                try:
                    if self.path.startswith('/digest_'):
                        auth = self.headers.get('Authorization', '')
                        if not auth.startswith('Digest '):
                            self.send_response(401)
                            self.send_header('WWW-Authenticate', 'Digest realm="camera", nonce="fixture-nonce", qop="auth", algorithm=MD5')
                            self.end_headers()
                            return
                        fields = parse_keqv_list(parse_http_list(auth[7:]))
                        md5 = lambda value: hashlib.md5(value.encode()).hexdigest()
                        expected = md5(':'.join([md5('operator:camera:fixture-password'), fields['nonce'], fields['nc'], fields['cnonce'], 'auth', md5('GET:'+fields['uri'])]))
                        if fields['response'] != expected:
                            self.send_response(403); self.end_headers(); return
                        self.path = '/'+self.path[len('/digest_'):]
                    if self.path in ('/snapshot', '/stream', '/stall', '/untyped', '/bad'):
                        self.send_response(200)
                        content_type = 'image/jpeg' if self.path == '/snapshot' else 'video/mp4' if self.path == '/untyped' else 'text/html' if self.path == '/bad' else 'multipart/x-mixed-replace; boundary=frame'
                        self.send_header('Content-Type', content_type)
                        if self.path in ('/snapshot', '/untyped', '/bad'):
                            data = jpeg if self.path == '/snapshot' else (root/'h264.mp4').read_bytes() if self.path == '/untyped' else b'<html>Camera login</html>'
                            self.send_header('Content-Length', str(len(data)))
                            self.end_headers(); self.wfile.write(data)
                        else:
                            self.end_headers()
                            for _ in range(2 if self.path == '/stall' else 100):
                                self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(jpeg)).encode()+b'\r\n\r\n'+jpeg+b'\r\n')
                                self.wfile.flush()
                                time.sleep(.02)
                            if self.path == '/stall':
                                release.wait(10)
                        return
                    super().do_GET()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
            def log_message(self, *args):
                pass
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=cls.directory.name))
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.release.set()
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(2)
        cls.directory.cleanup()

    def test_http_content_type_selects_extensionless_mp4_and_snapshot_polling(self):
        for endpoint in ('/untyped', '/snapshot', '/stream'):
            with self.subTest(endpoint=endpoint):
                camera = CameraConfig('cam', 'Cam', self.base+endpoint, connect_timeout_seconds=2,
                    connection={'enabled': True, 'read_timeout_seconds': 2, 'transport_fallback': False})
                source = default_source_factory(camera)
                try:
                    source.open()
                    frames = [source.read() for _ in range(3)]
                    self.assertEqual([(f.width, f.height) for f in frames], [(64, 48)]*3)
                    self.assertLess(frames[0].captured_at, frames[2].captured_at)
                finally:
                    source.close()

    def test_real_hls_h264_and_hevc_decode_through_ffmpeg(self):
        for endpoint, codec in (('/playlist.m3u8', 'h264'), ('/hevc.mp4', 'hevc')):
            with self.subTest(endpoint=endpoint):
                camera = CameraConfig('cam', 'Cam', '', connect_timeout_seconds=5,
                    connection={'enabled': True, 'read_timeout_seconds': 5, 'candidates': [
                        {'url': self.base+endpoint, 'media': 'auto' if endpoint.endswith('.m3u8') else 'ffmpeg'}]})
                source = default_source_factory(camera)
                try:
                    source.open()
                    frame = source.read()
                    self.assertEqual((frame.codec, len(frame.payload)), ('rgb24', 64*48*3))
                    adapter = source._session.source
                    adapter = getattr(adapter, '_delegate', None) or adapter
                    self.assertEqual(adapter.codec_name, codec)
                finally:
                    source.close()

    def test_actual_stalled_http_read_is_interrupted_then_alternate_connects(self):
        camera = CameraConfig('cam', 'Cam', self.base+'/stall', connect_timeout_seconds=5,
            connection={'enabled': True, 'read_timeout_seconds': .3, 'transport_fallback': False,
                        'candidates': [{'url': self.base+'/stream'}]})
        history = {}
        first = ManagedFrameSource(camera)
        first.set_history(history)
        started = time.monotonic()
        try:
            first.open(); first.read(); first.read()
            with self.assertRaisesRegex(ConnectionFailure, 'frame_timeout'):
                first.read()
        finally:
            first.close()
        self.assertLess(time.monotonic()-started, 2.5)
        stack = sys._current_frames().get(first._session.thread.ident)
        cleanup_stack = sys._current_frames().get(first._session.cleanup.ident)
        self.assertFalse(first._session.thread.is_alive(), (''.join(traceback.format_stack(stack)) if stack else '') + ('\nCLEANUP\n'+''.join(traceback.format_stack(cleanup_stack)) if cleanup_stack else ''))
        second = ManagedFrameSource(camera)
        second.set_history(history)
        try:
            second.open()
            self.assertTrue(second.status()['selected_url'].endswith('/stream'))
        finally:
            second.close()

    def test_management_html_is_not_a_video_connection(self):
        source = ManagedFrameSource(CameraConfig('cam', 'Cam', self.base+'/bad',
            connection={'enabled': True, 'transport_fallback': False}))
        try:
            with self.assertRaisesRegex(ConnectionFailure, 'unsupported_http_media'):
                source.open()
        finally:
            source.close()

    def test_actual_http_digest_snapshot_and_mp4(self):
        for endpoint in ('/digest_snapshot', '/digest_untyped'):
            with self.subTest(endpoint=endpoint):
                url = self.base.replace('http://', 'http://operator:fixture-password@')+endpoint
                source = ManagedFrameSource(CameraConfig('cam', 'Cam', url,
                    connection={'enabled': True, 'transport_fallback': False}))
                try:
                    source.open()
                    self.assertEqual(source.read().width, 64)
                    self.assertNotIn('fixture-password', str(source.status()))
                finally:
                    source.close()

    def test_real_rtsp_tcp_and_udp_h264_decode(self):
        from tests.rtsp_fixture import RtspFixture
        from edge_vision.domain import Transport
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(self.root/'h264.mp4'), '-c:v', 'copy',
            '-bsf:v', 'h264_mp4toannexb', '-f', 'h264', '-y', str(self.root/'fixture.h264')],
            check=True, capture_output=True, timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        fixture = RtspFixture((self.root/'fixture.h264').read_bytes())
        try:
            diagnostic = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-rtsp_transport', 'tcp',
                '-analyzeduration', '1000000', '-timeout', '5000000', '-i', fixture.url, '-frames:v', '2',
                '-f', 'null', '-'], capture_output=True, timeout=8, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(diagnostic.returncode, 0, diagnostic.stderr.decode(errors='replace'))
            for transport in (Transport.TCP, Transport.UDP):
                with self.subTest(transport=transport):
                    source = ManagedFrameSource(CameraConfig('cam', 'Cam', fixture.url, transport=transport,
                        connect_timeout_seconds=5, connection={'enabled': True, 'transport_fallback': False, 'read_timeout_seconds': 5}))
                    try:
                        source.open()
                        frame = source.read()
                        self.assertEqual((frame.width, frame.height, len(frame.payload)), (64, 48, 64*48*3))
                        self.assertEqual(source._session.source.codec_name, 'h264')
                    finally:
                        source.close()
            self.assertTrue(any('interleaved' in t for t in fixture.setups))
            self.assertTrue(any('client_port' in t for t in fixture.setups))
        finally:
            fixture.close()
