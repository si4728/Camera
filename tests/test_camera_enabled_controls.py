from dataclasses import replace
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from edge_vision.application_runtime import VideoApplicationRuntime
from edge_vision.config import JsonConfigStore
from edge_vision.domain import CameraConfig
from edge_vision.stream import StreamSupervisor
from edge_vision.video_recording import VideoRecordingConfig
from edge_vision.web import WebApplication
from tests.test_application_runtime import Model, Source


def wait_for(predicate, timeout=3):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate():return
        time.sleep(.01)
    raise AssertionError('condition did not become true')


def dashboard(app):
    handler=app.handler_type().__new__(app.handler_type())
    handler._headers=Mock();handler.wfile=io.BytesIO();handler._dashboard()
    return handler.wfile.getvalue().decode('utf-8')


def make_runtime(root, enabled=(True,True), *, recording=False, vehicles=False, model_factory=None):
    root=Path(root);store=JsonConfigStore(root/'config/cameras.json')
    cameras=[CameraConfig(i,i,f'http://example.test/{i}',enabled=value,ai_fps=15) for i,value in zip(('a','b'),enabled)]
    store.save_cameras(cameras)
    store.save_video_recording(VideoRecordingConfig(enabled=recording,segment_seconds=.1))
    document=store._document();document['vehicle_detection']={'enabled':vehicles};store._write_document(document)
    models=[];sources=[]
    def model(kind,path):
        item=model_factory(kind,path) if model_factory else Model(kind)
        models.append(item);return item
    def source(camera):
        item=Source(camera);sources.append(item);return item
    runtime=VideoApplicationRuntime(store,root,cameras,existing_camera=cameras[0],source_factory=source,model_factory=model)
    runtime.start()
    return runtime,store,models,sources


class CameraEnabledControlsTests(unittest.TestCase):
    def test_disabled_cards_are_absent_and_controls_are_last_in_main(self):
        class Parser(HTMLParser):
            def __init__(self):
                super().__init__();self.main=False;self.sections=[];self.cards=[];self.rows=[];self.images=[]
            def handle_starttag(self,tag,attrs):
                attrs=dict(attrs)
                if tag=='main':self.main=True
                if tag=='section' and self.main:self.sections.append(attrs.get('class',''))
                if attrs.get('class')=='camera-card':self.cards.append(attrs['data-camera-id'])
                if attrs.get('class')=='camera-enabled-row':self.rows.append(attrs['data-camera-id'])
                if tag=='img':self.images.append(attrs.get('src',''))
            def handle_endtag(self,tag):
                if tag=='main':self.main=False
        cameras=[CameraConfig('a','A','rtsp://example.test/a',enabled=False),CameraConfig('b','B','rtsp://example.test/b')]
        app=WebApplication(cameras,StreamSupervisor(lambda c:None));app.camera_toggle_handler=Mock()
        parser=Parser();parser.feed(dashboard(app))
        self.assertEqual(parser.cards,['b'])
        self.assertEqual(parser.rows,['a','b'])
        self.assertIn('camera-toggle-console',parser.sections[-1])
        self.assertFalse(any('/cameras/a/' in url for url in parser.images))
        self.assertIn('FALSE · 미사용',dashboard(app))
        self.assertIn('TRUE · 사용',dashboard(app))

    def test_all_disabled_still_provide_enable_controls_and_no_preview(self):
        camera=CameraConfig('a','A','rtsp://example.test/a',enabled=False)
        app=WebApplication([camera],StreamSupervisor(lambda c:None));app.camera_toggle_handler=Mock()
        page=dashboard(app)
        self.assertNotIn('class="camera-card"',page)
        self.assertIn('사용 중인 카메라가 없습니다',page)
        self.assertIn('data-enabled="true" aria-pressed="false"',page)
        with self.assertRaisesRegex(RuntimeError,'camera_disabled'):app.preview('a')

    def test_starting_all_disabled_can_activate_first_camera_with_live_judgments(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime,store,models,sources=make_runtime(directory,enabled=(False,False))
            try:
                self.assertEqual(models,[]);self.assertEqual(sources,[])
                self.assertIs(runtime.application.judgment_processors,runtime.judgments)
                runtime.set_camera_enabled('a',True)
                wait_for(lambda:runtime.application.video_status('a')['judgment'] is not None)
                self.assertEqual(runtime.application.video_status('a')['judgment']['camera_id'],'a')
                runtime.set_camera_enabled('a',False)
                self.assertEqual(runtime.models,[])
                self.assertIsNone(runtime.application.video_status('a')['judgment'])
            finally:runtime.close()

    def test_store_updates_only_enabled_and_rejects_stale_or_invalid_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/'cameras.json')
            camera=CameraConfig('a','A','rtsp://example.test/a')
            store.save_cameras([camera]);store.update_video_recording('a',nominal_fps=.1)
            before=store._document()
            store.update_camera_enabled('a',False,expected=camera)
            expected=before;expected['cameras'][0]['enabled']=False
            self.assertEqual(store._document(),expected)
            with self.assertRaises(RuntimeError):store.update_camera_enabled('a',True,expected=camera)
            with self.assertRaises(ValueError):store.update_camera_enabled('a','false')
            with self.assertRaises(KeyError):store.update_camera_enabled('missing',False)

    def test_disable_enable_isolates_workers_models_and_recording(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime,store,models,sources=make_runtime(directory,recording=True)
            try:
                wait_for(lambda:all(runtime.results.get(i) is not None for i in ('a','b')))
                worker_b=runtime._camera_workers['b'];source_a=next(s for s in sources if s.camera.id=='a')
                source_b=next(s for s in sources if s.camera.id=='b');recorder=runtime.recorders['a']
                before=store._document();shared=list(runtime.models)
                result=runtime.application.set_camera_enabled('a',False)
                self.assertFalse(result['enabled']);self.assertTrue(source_a.closed)
                self.assertTrue(all(not m.closed for m in shared))
                self.assertNotIn('a',runtime._camera_workers);self.assertNotIn('a',runtime.judgments)
                self.assertIsNone(runtime.results.get('a'));self.assertEqual(recorder.status()['state'],'off')
                self.assertIs(runtime._camera_workers['b'],worker_b);self.assertFalse(source_b.closed)
                expected=before;expected['cameras'][0]['enabled']=False
                self.assertEqual(store._document(),expected)
                self.assertNotIn('data-camera-id="a"><header>',dashboard(runtime.application))
                with self.assertRaises(RuntimeError):runtime.application.set_recording('a',True)
                self.assertTrue(runtime.application.set_camera_enabled('a',True)['enabled'])
                wait_for(lambda:runtime.results.get('a') is not None)
                self.assertIsNot(runtime.recorders['a'],recorder)
                self.assertTrue(store.load_video_recording('a').enabled)
                self.assertIs(runtime._camera_workers['b'],worker_b)
                self.assertEqual(len([s for s in sources if s.camera.id=='a']),2)
                self.assertEqual(runtime.models,shared)
                self.assertEqual(len(models),3)
            finally:runtime.close()
            self.assertTrue(all(m.closed for m in models))

    def test_repeated_toggles_do_not_duplicate_workers_or_models(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime,store,models,sources=make_runtime(directory,enabled=(False,True))
            try:
                for _ in range(3):
                    runtime.set_camera_enabled('a',True)
                    wait_for(lambda:runtime.results.get('a') is not None)
                    self.assertEqual(len(runtime.workers),2);self.assertEqual(len(runtime.models),3)
                    self.assertEqual(len(models),3)
                    runtime.set_camera_enabled('a',False)
                    self.assertEqual(len(runtime.workers),1);self.assertEqual(len(runtime.models),3)
                self.assertTrue(all(s.closed for s in sources if s.camera.id=='a'))
            finally:runtime.close()

    def test_shared_vehicle_model_survives_disabling_its_first_camera(self):
        from edge_vision.vehicle_detection import VEHICLE_CLASSES
        from edge_vision.inference import Detection,BoundingBox
        class Vehicles(Model):
            @property
            def descriptor(self):return replace(super().descriptor,labels=VEHICLE_CLASSES)
            def infer(self,frame):return [Detection('car',.9,BoundingBox(.1,.1,.4,.4))]
        with tempfile.TemporaryDirectory() as directory:
            runtime,store,models,sources=make_runtime(directory,vehicles=True,
                model_factory=lambda kind,path:Vehicles(kind) if kind=='vehicles' else Model(kind))
            try:
                wait_for(lambda:runtime.results.get('b') is not None)
                shared=next(m for m in models if m.kind=='vehicles')
                runtime.set_camera_enabled('a',False)
                self.assertFalse(shared.closed)
                self.assertEqual(len(runtime.models),4)
                runtime.set_camera_enabled('a',True)
                self.assertIn(shared,runtime.models)
                self.assertEqual(sum(m.kind=='vehicles' for m in models),1)
                self.assertEqual(len(runtime.models),4)
            finally:runtime.close()
            self.assertTrue(shared.closed)

    def test_save_failure_preserves_active_state_and_cleans_prepared_models(self):
        for target_enabled in (False,True):
            with self.subTest(target_enabled=target_enabled),tempfile.TemporaryDirectory() as directory:
                runtime,store,models,sources=make_runtime(directory,enabled=(not target_enabled,True))
                try:
                    before=store.path.read_bytes();worker_b=runtime._camera_workers['b']
                    with patch.object(store,'_write_document',side_effect=OSError('disk full')):
                        with self.assertRaises(OSError):runtime.set_camera_enabled('a',target_enabled)
                    self.assertEqual(store.path.read_bytes(),before)
                    self.assertEqual(runtime.application.cameras['a'].enabled,not target_enabled)
                    self.assertIs(runtime._camera_workers['b'],worker_b)
                    self.assertEqual(len(runtime.models),3)
                    self.assertTrue(all(not m.closed for m in models))
                finally:runtime.close()

    def test_first_load_failure_cleans_up_and_reactivation_reuses_loaded_models(self):
        with tempfile.TemporaryDirectory() as directory:
            fail=[False]
            def factory(kind,path):
                if fail[0] and kind=='ppe':raise RuntimeError('fixture missing model')
                return Model(kind)
            runtime,store,models,sources=make_runtime(directory,enabled=(False,False),model_factory=factory)
            try:
                before=store.path.read_bytes();fail[0]=True
                with self.assertRaises(RuntimeError):runtime.set_camera_enabled('a',True)
                self.assertEqual(store.path.read_bytes(),before)
                self.assertFalse(runtime.application.cameras['a'].enabled)
                self.assertEqual(runtime.models,[])
                self.assertTrue(models[-1].closed)
                fail[0]=False
                runtime.set_camera_enabled('b',True)
                worker_b=runtime._camera_workers['b']
                fail[0]=True
                runtime.set_camera_enabled('a',True)
                self.assertIs(runtime._camera_workers['b'],worker_b)
                self.assertEqual(len(runtime.models),3)
                self.assertEqual(len(models),4)
            finally:runtime.close()

    def test_runtime_start_failure_rolls_back_saved_flag_and_target_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime,store,models,sources=make_runtime(directory,enabled=(False,True))
            try:
                worker_b=runtime._camera_workers['b'];original=runtime.supervisor.apply;calls=[]
                def apply(cameras):
                    original(cameras);calls.append(1)
                    if len(calls)==1:raise RuntimeError('fixture apply failure')
                with patch.object(runtime.supervisor,'apply',side_effect=apply):
                    with self.assertRaises(RuntimeError):runtime.set_camera_enabled('a',True)
                self.assertFalse(store.load_cameras()[0].enabled)
                self.assertFalse(runtime.application.cameras['a'].enabled)
                self.assertEqual(len(runtime.models),3)
                self.assertIs(runtime._camera_workers['b'],worker_b)
                self.assertTrue(all(s.closed for s in sources if s.camera.id=='a'))
            finally:runtime.close()

    def test_enabled_endpoint_validates_bool_unknown_camera_and_cross_origin(self):
        camera=CameraConfig('a','A','rtsp://example.test/a')
        app=WebApplication([camera],StreamSupervisor(lambda c:None))
        app.camera_toggle_handler=Mock(return_value={'camera_id':'a','enabled':False,'applied':True})
        cls=app.handler_type()
        def request(body,headers=None,path='/api/v1/cameras/a/enabled'):
            h=cls.__new__(cls);h.path=path;h.headers={'Host':'localhost','Content-Length':str(len(body)),**(headers or {})}
            h.rfile=io.BytesIO(body);h._json=Mock();h.do_PUT();return h._json.call_args.args
        self.assertFalse(request(b'{"enabled":false}')[0]['enabled'])
        for data in (b'{"enabled":"false"}',b'{"enabled":0}',b'[]',b'{"enabled":true,"other":1}'):
            self.assertEqual(request(data)[1],400)
        self.assertEqual(request(b'{"enabled":false}',{'Origin':'http://other.test'})[1],403)
        self.assertEqual(request(b'{"enabled":false}',path='/api/v1/cameras/missing/enabled')[1],404)
