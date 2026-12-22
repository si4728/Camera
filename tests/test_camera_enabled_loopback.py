from http.server import HTTPServer
import json
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request,urlopen

from edge_vision.web import ManagementServer
from tests.test_camera_enabled_controls import make_runtime,wait_for


class CameraEnabledLoopbackTests(unittest.TestCase):
    def test_real_http_toggle_config_runtime_and_hidden_cards(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime,store,models,sources=make_runtime(directory,enabled=(False,True))
            server=ManagementServer(runtime.application,port=0)
            server.start();host,port=server.address;base=f'http://{host}:{port}'
            def get(path):
                with urlopen(base+path,timeout=5) as response:return response.read()
            def toggle(enabled):
                request=Request(base+'/api/v1/cameras/a/enabled',data=json.dumps({'enabled':enabled}).encode(),
                    headers={'Content-Type':'application/json'},method='PUT')
                with urlopen(request,timeout=10) as response:return json.load(response)
            try:
                wait_for(lambda:runtime.results.get('b') is not None)
                metrics = json.loads(get('/api/v1/inference'))
                self.assertEqual(list(metrics['cameras']), ['b'])
                self.assertGreater(metrics['cameras']['b']['objects']['calls'], 0)
                other=runtime._camera_workers['b']
                self.assertNotIn('data-camera-id="a"><header>',get('/').decode())
                with self.assertRaises(HTTPError) as raised:get('/api/v1/cameras/a/snapshot')
                self.assertEqual(raised.exception.code,404);raised.exception.close()
                for _ in range(2):
                    self.assertTrue(toggle(True)['applied'])
                    wait_for(lambda:runtime.results.get('a') is not None)
                    self.assertTrue(store.load_cameras()[0].enabled)
                    self.assertIn('data-camera-id="a"><header>',get('/').decode())
                    self.assertTrue(get('/api/v1/cameras/a/snapshot').startswith(b'\xff\xd8'))
                    self.assertFalse(toggle(False)['enabled'])
                    self.assertFalse(store.load_cameras()[0].enabled)
                    page=get('/').decode()
                    self.assertNotIn('data-camera-id="a"><header>',page)
                    self.assertIn('class="camera-enabled-row" data-camera-id="a"',page)
                    self.assertNotIn('/api/v1/cameras/a/snapshot',page)
                    self.assertIs(runtime._camera_workers['b'],other)
                self.assertTrue(all(s.closed for s in sources if s.camera.id=='a'))
            finally:
                server.stop();runtime.close()
