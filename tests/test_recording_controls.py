import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from edge_vision.config import JsonConfigStore
from edge_vision.domain import CameraConfig
from edge_vision.stream import StreamSupervisor
from edge_vision.video_recording import AsyncVideoRecorder, RealVideoSegmentRecorder, VideoRecordingConfig
from edge_vision.web import WebApplication
from tests.test_video_recording import frame


class RecordingControlTests(unittest.TestCase):
    def test_controls_survive_camera_add_remove_and_are_outside_scaled_video(self):
        from html.parser import HTMLParser
        class LayoutParser(HTMLParser):
            def __init__(self):
                super().__init__(); self.stack=[]; self.controls=[]
            def handle_starttag(self, tag, attrs):
                attrs=dict(attrs)
                if attrs.get('class')=='recording-controls':
                    self.controls.append([item[1].get('class') for item in self.stack])
                if tag not in ('img','input','link','meta','br','hr'):
                    self.stack.append((tag,attrs))
            def handle_endtag(self, tag):
                for i in range(len(self.stack)-1,-1,-1):
                    if self.stack[i][0]==tag:
                        del self.stack[i:]; break
        for ids in (('camera1','camera6'),('camera6',),('camera6','new-camera')):
            with self.subTest(ids=ids):
                cameras=[CameraConfig(i,i,'rtsp://example.test/video') for i in ids]
                app=WebApplication(cameras,StreamSupervisor(lambda c:None))
                handler=app.handler_type().__new__(app.handler_type())
                handler._headers=Mock();handler.wfile=io.BytesIO();handler._dashboard()
                parser=LayoutParser();parser.feed(handler.wfile.getvalue().decode())
                self.assertEqual(len(parser.controls),len(ids))
                for ancestors in parser.controls:
                    self.assertIn('camera-card',ancestors)
                    self.assertIn('camera-preview',ancestors)
                    self.assertNotIn('video-wrap',ancestors)

    def test_output_fps_precision_persistence_isolation_and_encoder(self):
        import cv2
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/'cameras.json')
            a=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(),directory,camera_id='a'))
            b=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(),directory,camera_id='b'))
            app=WebApplication([CameraConfig(i,i,'rtsp://example.test/a') for i in ('a','b')],StreamSupervisor(lambda c:None),recording_consumers={'a':a,'b':b},config_store=store)
            try:
                for bad in (0,.05,.15,60.1,True,'1',float('nan')):
                    with self.assertRaises(ValueError):app.set_recording_fps('a',bad)
                for fps in (.1,1.5,29.9,60):
                    self.assertEqual(app.set_recording_fps('a',fps)['nominal_fps'],fps)
                    self.assertEqual(store.load_video_recording('a').nominal_fps,fps)
                self.assertEqual(b.status()['nominal_fps'],30)
                app.set_recording_fps('a',.1)
                app.set_recording('a',True)
                with self.assertRaises(RuntimeError):app.set_recording_fps('a',2)
                a.submit(frame(0));a.queue.join();a.close(frame(0).captured_at.timestamp()+20)
                self.assertIsNone(a.status()['last_error'])
                cap=cv2.VideoCapture(a.recorder.video_paths[0])
                try:
                    self.assertTrue(cap.isOpened())
                    self.assertAlmostEqual(cap.get(cv2.CAP_PROP_FPS),.1,places=3)
                    self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),2)
                finally:cap.release()
            finally:a.close();b.close()

    def test_file_fps_survives_toggle_and_next_recording_uses_file_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/'cameras.json')
            a=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(),directory,camera_id='a'))
            app=WebApplication([CameraConfig('a','A','rtsp://example.test/a')],StreamSupervisor(lambda c:None),recording_consumers={'a':a},config_store=store)
            try:
                store.update_video_recording('a',nominal_fps=.1,maximum_hold_seconds=7)
                store.update_video_recording('b',nominal_fps=1.5)
                app.set_recording('a',False)
                self.assertEqual(store.load_video_recording('a').nominal_fps,.1)
                app.set_recording('a',True)
                self.assertEqual(a.status()['nominal_fps'],.1)
                self.assertEqual(a.recorder.settings.maximum_hold_seconds,7)
                store.update_video_recording('a',nominal_fps=.2)
                app.set_recording('a',False);a.thread.join(3)
                self.assertEqual(store.load_video_recording('a').nominal_fps,.2)
                app.set_recording_fps('a',.3)
                self.assertEqual(store.load_video_recording('a').maximum_hold_seconds,7)
                self.assertEqual(store.load_video_recording('b').nominal_fps,1.5)
                document=json.loads(store.path.read_text())
                self.assertEqual(set(document['video_recording']['cameras']['b']),{'nominal_fps'})
            finally:a.close()

    def test_stop_finalizes_mp4_restart_and_camera_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            a=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(nominal_fps=10),directory,camera_id='a'))
            b=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(nominal_fps=10),directory,camera_id='b'))
            try:
                self.assertFalse(a.submit(frame(0)))
                a.set_enabled(True)
                self.assertEqual(a.status()['state'],'waiting')
                self.assertFalse(b.status()['enabled'])
                a.submit(frame(0));a.queue.join()
                self.assertEqual(a.status()['state'],'recording')
                first=a.recorder
                a.set_enabled(False)
                a.thread.join(3)
                self.assertEqual(a.status()['state'],'off')
                self.assertEqual(len(first.video_paths),1)
                self.assertTrue(Path(first.video_paths[0]).is_file())
                a.set_enabled(True);a.submit(frame(1));a.queue.join()
                self.assertEqual(a.status()['state'],'recording')
                second=a.recorder
                a.set_enabled(False)
                a.thread.join(3)
                self.assertEqual(len(second.video_paths),1)
                self.assertNotEqual(first.video_paths,second.video_paths)
                self.assertFalse(b.status()['enabled'])
            finally:a.close();b.close()

    def test_settings_persist_and_save_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/'cameras.json')
            recorder=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(),directory,camera_id='a'))
            app=WebApplication([CameraConfig('a','A','rtsp://example.test/a')],StreamSupervisor(lambda c:None),recording_consumers={'a':recorder},config_store=store)
            try:
                self.assertTrue(app.set_recording('a',True)['enabled'])
                self.assertTrue(store.load_video_recording('a').enabled)
                app.set_recording('a',False)
                self.assertFalse(store.load_video_recording('a').enabled)
                recorder.thread.join(3)
                app.config_store=Mock()
                app.config_store.load_video_recording.return_value=VideoRecordingConfig()
                app.config_store.update_video_recording.side_effect=OSError('disk full')
                with self.assertRaises(OSError):app.set_recording('a',True)
                self.assertFalse(recorder.status()['enabled'])
            finally:recorder.close()

    def test_off_persists_immediately_with_full_queue_and_blocked_encoder(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/'cameras.json')
            recorder=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True,queue_capacity=1,nominal_fps=10),directory,camera_id='a'))
            entered=threading.Event();release=threading.Event()
            original=recorder.recorder.consume
            def blocked(item):
                entered.set();release.wait(3);original(item)
            recorder.recorder.consume=blocked
            app=WebApplication([CameraConfig('a','A','rtsp://example.test/a')],StreamSupervisor(lambda c:None),recording_consumers={'a':recorder},config_store=store)
            try:
                recorder.submit(frame(0));self.assertTrue(entered.wait(1))
                self.assertTrue(recorder.submit(frame(.1)))
                started=time.monotonic()
                status=app.set_recording('a',False)
                self.assertLess(time.monotonic()-started,.5)
                self.assertFalse(status['enabled'])
                self.assertEqual(status['state'],'finalizing')
                self.assertFalse(store.load_video_recording('a').enabled)
                self.assertFalse(recorder.submit(frame(.2)))
                with self.assertRaises(RuntimeError):app.set_recording('a',True)
                self.assertFalse(store.load_video_recording('a').enabled)
                release.set();recorder.thread.join(3)
                self.assertFalse(recorder.thread.is_alive())
                self.assertEqual(recorder.status()['state'],'off')
                self.assertEqual(recorder.status()['accepted_frames'],2)
                self.assertEqual(len(recorder.recorder.video_paths),1)
            finally:release.set();recorder.close()

    def test_finalization_failure_is_reported_after_off(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=AsyncVideoRecorder(RealVideoSegmentRecorder(VideoRecordingConfig(enabled=True),directory,camera_id='a'))
            recorder.recorder.close=Mock(side_effect=OSError('disk full'))
            try:
                recorder.set_enabled(False);recorder.thread.join(3)
                self.assertFalse(recorder.status()['enabled'])
                self.assertFalse(recorder.status()['finalizing'])
                self.assertEqual(recorder.status()['state'],'error')
                self.assertEqual(recorder.status()['last_error'],'OSError')
            finally:recorder.close()

    def test_api_validation_unknown_camera_and_cross_site(self):
        app=WebApplication([CameraConfig('a','A','rtsp://example.test/a')],StreamSupervisor(lambda c:None))
        handler=app.handler_type().__new__(app.handler_type())
        handler._json=Mock()
        for camera,body,headers,expected in [
            ('a',{'enabled':'true'},{},400),
            ('a',[],{},400),
            ('missing',{'enabled':True},{},404),
            ('a',{'enabled':True},{'Sec-Fetch-Site':'cross-site'},403),
            ('a',{'enabled':True},{},409),
        ]:
            payload=json.dumps(body).encode()
            handler.headers={**headers,'Content-Length':str(len(payload))}
            handler.rfile=io.BytesIO(payload)
            handler._put_recording(camera)
            self.assertEqual(handler._json.call_args.args[1],expected)

    def test_api_success(self):
        app=WebApplication([CameraConfig('a','A','rtsp://example.test/a')],StreamSupervisor(lambda c:None))
        app.set_recording=Mock(return_value={'enabled':True,'state':'waiting'})
        handler=app.handler_type().__new__(app.handler_type())
        handler._json=Mock();payload=b'{"enabled":true}'
        handler.headers={'Content-Length':str(len(payload))}
        handler.rfile=io.BytesIO(payload)
        handler._put_recording('a')
        app.set_recording.assert_called_once_with('a',True)
        self.assertEqual(handler._json.call_args.args[0]['recording']['state'],'waiting')
