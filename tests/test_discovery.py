import io
import json
import threading
import time
import unittest
from unittest.mock import Mock, patch

from edge_vision.discovery import VideoDiscovery, inspect_url, local_networks, safe_url, validate_networks
from edge_vision.domain import CameraConfig
from edge_vision.stream import StreamSupervisor
from edge_vision.web import WebApplication


class DiscoveryTests(unittest.TestCase):
    def test_limits_and_non_lan_ranges(self):
        self.assertEqual(validate_networks(['192.168.1.7/32']), ['192.168.1.7'])
        self.assertEqual(len(validate_networks(['192.168.1.0/24'])), 254)
        for values in (['8.8.8.0/24'], ['127.0.0.0/24'], ['192.168.0.0/23'], ['::1/128'],
                       ['192.168.0.0/24', '192.168.1.0/24', '192.168.2.0/24'], '192.168.1.0/24'):
            with self.subTest(values=values), self.assertRaises(ValueError):
                validate_networks(values)

    def test_auto_networks_limit_large_interfaces_to_local_24(self):
        values = [{'IPAddress':'192.168.42.20','PrefixLength':16}, {'IPAddress':'127.0.0.1','PrefixLength':8}]
        with patch('edge_vision.discovery.os.name','nt'), patch('edge_vision.discovery.subprocess.check_output',return_value=json.dumps(values).encode()):
            self.assertEqual(local_networks(), ['192.168.42.0/24'])

    def test_urls_hide_auth_and_tokens(self):
        self.assertEqual(safe_url('http://user:password@camera.test:84/live?token=private#secret'), 'http://camera.test:84/live')
        self.assertEqual(safe_url('http://user:password@[::1]:84/live'), 'http://[::1]:84/live')

    def http_result(self, status=200, content='multipart/x-mixed-replace', url='http://user:password@camera.test/live?token=private'):
        connection=Mock()
        connection.getresponse.return_value.status=status
        connection.getresponse.return_value.getheader.return_value=content
        with patch('edge_vision.discovery.http.client.HTTPConnection',return_value=connection):
            result=inspect_url(url,'config','camera1')
        return result,connection

    def test_http_media_and_private_basic_auth(self):
        result,conn=self.http_result()
        self.assertEqual(result['status'],'media_confirmed')
        self.assertTrue(result['supported'])
        self.assertIn('Authorization',conn.request.call_args.kwargs['headers'])
        self.assertNotIn('password',json.dumps(result))
        self.assertNotIn('private',json.dumps(result))
        conn.getresponse.return_value.read.assert_not_called()
        conn.close.assert_called_once()

    def test_auth_redirect_html_and_hls_not_claimed_as_video(self):
        for code,content,status in [(401,'text/html','auth_required'),(302,'text/html','protocol_confirmed'),
                                    (200,'text/html','protocol_confirmed'),(200,'application/vnd.apple.mpegurl','protocol_confirmed')]:
            with self.subTest(code=code,content=content):
                result,_=self.http_result(code,content)
                self.assertEqual(result['status'],status)
                self.assertFalse(result['supported'])

    def test_mp4_requires_supported_url_route(self):
        for url,supported in [('http://camera.test/video.mp4?x=1',True),('http://camera.test/video',False)]:
            result,_=self.http_result(content='video/mp4',url=url)
            self.assertEqual(result['supported'],supported)

    def test_rtsp_protocol_and_auth_requirement(self):
        connection=Mock()
        connection.recv.return_value=b'RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\n\r\n'
        with patch('edge_vision.discovery.socket.create_connection') as connect:
            connect.return_value.__enter__.return_value=connection
            result=inspect_url('rtsp://user:password@camera.test:554/video?token=private')
        self.assertEqual(result['status'],'auth_required')
        self.assertTrue(result['supported'])
        request=connection.sendall.call_args.args[0]
        self.assertNotIn(b'password',request)
        self.assertNotIn(b'private',request)
        self.assertTrue(request.startswith(b'OPTIONS '))

    def test_probe_failure_does_not_expose_exception(self):
        with patch('edge_vision.discovery.http.client.HTTPConnection',side_effect=OSError('secret-token')):
            result=inspect_url('http://camera.test/live')
        self.assertEqual(result['status'],'unreachable')
        self.assertNotIn('secret-token',json.dumps(result))

    def test_config_scan_preserves_disabled_unreachable_and_progress(self):
        cameras=[CameraConfig('camera1','one','http://camera.test/live',enabled=False),CameraConfig('camera4','pending','',enabled=False)]
        scanner=VideoDiscovery(lambda:cameras)
        row={'source':'config','status':'unreachable'}
        with patch('edge_vision.discovery.inspect_url',return_value=row) as probe:
            scanner.start([])
            deadline=time.monotonic()+2
            while scanner.snapshot()['running'] and time.monotonic()<deadline:time.sleep(.005)
        result=scanner.snapshot()
        self.assertFalse(result['running'])
        self.assertEqual((result['completed'],result['total']),(9,9))
        self.assertEqual(result['results'],[row])
        self.assertIn(unittest.mock.call('http://camera.test/live','config','camera1'), probe.call_args_list)
        self.assertIn(unittest.mock.call('rtsp://camera.test:554/','config_host','camera1'), probe.call_args_list)
        result['results'].clear()
        self.assertEqual(len(scanner.snapshot()['results']),1)

    def test_rejects_overlapping_scan(self):
        scanner=VideoDiscovery(lambda:[])
        scanner._state['running']=True
        with self.assertRaises(RuntimeError):scanner.start([])

    def handler(self, app, body, extra=None):
        handler=app.handler_type().__new__(app.handler_type())
        handler.path='/api/v1/discovery'
        handler.headers={'Content-Length':str(len(body)),'Host':'127.0.0.1:8080',**(extra or {})}
        handler.rfile=io.BytesIO(body)
        handler._json=Mock()
        return handler

    def test_api_start_conflict_validation_and_cross_origin(self):
        app=WebApplication([],StreamSupervisor(lambda camera:None))
        app.discovery=Mock()
        app.discovery.start.return_value={'running':True}
        handler=self.handler(app,b'{"networks":[]}')
        handler.do_POST()
        app.discovery.start.assert_called_once_with([])
        self.assertEqual(handler._json.call_args.args[1],202)
        app.discovery.start.side_effect=RuntimeError('busy')
        handler=self.handler(app,b'{"networks":[]}')
        handler.do_POST()
        self.assertEqual(handler._json.call_args.args[1],409)
        handler=self.handler(app,b'[]')
        handler.do_POST()
        self.assertEqual(handler._json.call_args.args[1],400)
        handler=self.handler(app,b'{}',{'Origin':'http://other.test'})
        handler.do_POST()
        self.assertEqual(handler._json.call_args.args[1],403)

    def test_api_status_and_interface_list(self):
        app=WebApplication([],StreamSupervisor(lambda camera:None))
        app.discovery=Mock()
        app.discovery.snapshot.return_value={'running':False,'results':[]}
        app.discovery.network_provider.return_value=['192.168.1.0/24']
        handler=self.handler(app,b'{}')
        handler.do_GET()
        self.assertEqual(handler._json.call_args.args[0],{'running':False,'results':[]})
        handler.path='/api/v1/discovery/networks'
        handler.do_GET()
        self.assertEqual(handler._json.call_args.args[0],{'networks':['192.168.1.0/24']})

    def test_all_config_addresses_including_disabled_are_discovered(self):
        active=CameraConfig('a','active','http://active.test/live')
        disabled=CameraConfig('b','disabled','rtsp://disabled.test/video',enabled=False)
        store=Mock()
        store.load_cameras.return_value=[active,disabled]
        app=WebApplication([active],StreamSupervisor(lambda camera:None),config_store=store)
        self.assertEqual({c.id for c in app.discovery.camera_provider()},{'a','b'})

    def test_common_video_paths_are_confirmed_not_assumed(self):
        scanner=VideoDiscovery(lambda:[])
        def probe(url,source,camera_id):
            found=url.endswith('/video.mjpg')
            return dict(source=source,protocol='HTTP',url=url,status='media_confirmed' if found else 'protocol_confirmed')
        with patch('edge_vision.discovery.PORTS',(80,)),patch('edge_vision.discovery.inspect_url',side_effect=probe):
            scanner.start(['192.168.1.7/32'])
            deadline=time.monotonic()+2
            while scanner.snapshot()['running'] and time.monotonic()<deadline:time.sleep(.005)
        result=scanner.snapshot()
        self.assertEqual((result['completed'],result['total']),(4,4))
        self.assertEqual(len(result['results']),3)
        self.assertEqual(sum(r['status']=='media_confirmed' for r in result['results']),2)
