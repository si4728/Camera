from dataclasses import replace
import hashlib,io,json,tempfile,time,unittest
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import patch
import numpy as np

from edge_vision.application_runtime import VideoApplicationRuntime,existing_auth_for_same_origin
from edge_vision.config import JsonConfigStore
from edge_vision.domain import CameraConfig,Frame,utc_now
from edge_vision.detection_storage_config import DetectionStorageConfig
from edge_vision.video_recording import VideoRecordingConfig
from edge_vision.inference import ModelDescriptor
from edge_vision.roi_config import JsonRoiStore,RoiConfig
from tests.test_safety_pipelines import person
from tests.test_safety_service import Equipment
from tests.test_experimental_pose import pose


class Model:
    def __init__(self,kind):self.kind=kind;self.closed=False
    @property
    def descriptor(self):return ModelDescriptor(self.kind,'fixture','fake','object-detection',100,100,'fixture',('person','forklift'))
    def infer(self,f):
        if self.kind=='objects':return [person(track=None)]
        if self.kind=='ppe':return Equipment().infer(f)
        return [pose('standing',track=None)]
    def close(self):self.closed=True


class Source:
    def __init__(self,camera):self.camera=camera;self.sequence=0;self.closed=False
    def open(self):pass
    def read(self):
        time.sleep(.025);self.sequence+=1
        return Frame(self.camera.id,self.sequence,utc_now(),np.zeros((100,100,3),np.uint8).tobytes(),100,100,'rgb24')
    def close(self):self.closed=True


class ApplicationRuntimeTests(unittest.TestCase):
    def test_disabled_pending_camera_never_connects_or_loads_models(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=self.store(root);pending=CameraConfig('camera2','Pending camera2','',enabled=False)
            pending.validate();store.save_cameras([*store.load_cameras(),pending]);loaded=store.load_cameras();sources=[];models=[]
            def source(camera):
                self.assertNotEqual(camera.id,'camera2');item=Source(camera);sources.append(item);return item
            def model(kind,path):item=Model(kind);models.append(item);return item
            runtime=VideoApplicationRuntime(store,root,loaded,existing_camera=loaded[0],source_factory=source,model_factory=model)
            runtime.start()
            try:
                deadline=time.monotonic()+1
                while not sources and time.monotonic()<deadline:time.sleep(.01)
                self.assertNotIn('camera2',runtime.judgments)
                self.assertEqual(len(models),3)
                self.assertEqual(runtime.application.cameras['camera2'].stream_url,'')
            finally:runtime.close()
            self.assertEqual([s.camera.id for s in sources],['a'])
            with self.assertRaises(ValueError):replace(pending,enabled=True).validate()
    def test_two_mock_cameras_keep_auth_judgments_and_recording_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=self.store(root)
            store.save_cameras([*store.load_cameras(),CameraConfig('b','Second fixture','http://example.test/second',ai_fps=15)])
            store.save_video_recording(VideoRecordingConfig(enabled=True,segment_seconds=.1),camera_id='b')
            sources=[]
            def source(camera):item=Source(camera);sources.append(item);return item
            existing=CameraConfig('a','A','http://fixture-user:fixture-pass@example.test/old')
            runtime=VideoApplicationRuntime(store,root,store.load_cameras(),existing_camera=existing,source_factory=source,model_factory=lambda kind,path:Model(kind))
            runtime.start()
            try:
                deadline=time.monotonic()+2
                while any(runtime.judgments[k].get(k) is None for k in ('a','b')) and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual({runtime.judgments[k].get(k).camera_id for k in ('a','b')},{'a','b'})
                self.assertIn('fixture-user',next(s.camera.stream_url for s in sources if s.camera.id=='a'))
                self.assertNotIn('@',next(s.camera.stream_url for s in sources if s.camera.id=='b'))
            finally:runtime.close()
            paths=[Path(runtime.recorders[k].status()['segment_paths'][0]).parent.parent for k in ('a','b')]
            self.assertNotEqual(*paths)
    def store(self,root):
        path=root/'config'/'cameras.json';store=JsonConfigStore(path)
        store.save_cameras([CameraConfig('a','Fixture','http://example.test/mock',ai_fps=15)])
        store.save_detection_storage(DetectionStorageConfig(save_images=True,record_links=True))
        store.save_video_recording(VideoRecordingConfig(enabled=True,segment_seconds=.1),camera_id='a')
        document=json.loads(path.read_text());document['video_judgment']={'enabled':True};path.write_text(json.dumps(document))
        JsonRoiStore(root/'config'/'roi.json').replace('a',[RoiConfig('inside','Inside',((0,0),(1,0),(1,1),(0,1)))])
        return store

    def test_config_runtime_mock_source_to_web_judgment_storage_recording_without_events(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=self.store(root);before=store.path.read_bytes();sources=[];models=[]
            def source(c):value=Source(c);sources.append(value);return value
            def model(kind,path):value=Model(kind);models.append(value);return value
            runtime=VideoApplicationRuntime(store,root,store.load_cameras(),existing_camera=CameraConfig('other','Other','http://example.test/old'),source_factory=source,model_factory=model)
            runtime.start()
            try:
                deadline=time.monotonic()+2
                while runtime.judgments['a'].get('a') is None and time.monotonic()<deadline:time.sleep(.01)
                state=runtime.application.video_status('a');self.assertIsNotNone(state['judgment'])
                self.assertTrue(state['judgment']['ppe']);self.assertTrue(state['judgment']['postures'])
                self.assertIsNone(runtime.application.event_store);self.assertIsNone(runtime.application.evidence_store)
                self.assertIsNone(runtime.workers[0].rule_engine);self.assertIsNone(runtime.workers[0].risk_evaluator)
                self.assertTrue(runtime.judgments['a'].last_storage_records)
                self.assertTrue(all(r['event_id'] is None for r in runtime.judgments['a'].last_storage_records))
            finally:runtime.close()
            self.assertEqual(store.path.read_bytes(),before)
            self.assertTrue(all(s.closed for s in sources));self.assertTrue(all(m.closed for m in models))
            self.assertTrue(runtime.recorders['a'].status()['segment_paths'])
            self.assertTrue(list((root/'data'/'detection_images').rglob('*.jpg')))
            self.assertFalse((root/'data'/'events.db').exists())

    def test_existing_auth_is_ephemeral_same_origin_same_identity_only(self):
        existing=CameraConfig('a','A','http://fixture-user:fixture-pass@example.test:84/live.mjpg')
        target=CameraConfig('a','A','http://example.test:84/setting.cgi?object=recording')
        result=existing_auth_for_same_origin(target,existing)
        self.assertEqual(target.stream_url,'http://example.test:84/setting.cgi?object=recording')
        self.assertIn('fixture-user',result.stream_url)
        for other in (replace(target,id='b'),replace(target,stream_url='http://other.test:84/live'),replace(target,stream_url='https://example.test:84/live')):
            self.assertEqual(existing_auth_for_same_origin(other,existing).stream_url,other.stream_url)

    def test_main_uses_config_runtime_and_mock_web_without_network(self):
        from edge_vision.server import main
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=self.store(root);runtimes=[]
            def factory(config,project,cameras,**kwargs):
                runtime=VideoApplicationRuntime(config,root,cameras,existing_camera=kwargs['existing_camera'],source_factory=Source,model_factory=lambda kind,path:Model(kind));runtimes.append(runtime);return runtime
            class Server:
                address=('127.0.0.1',9999)
                def __init__(self,*args,**kwargs):pass
                def start(self):pass
                def stop(self):pass
            def stop_after_judgment():
                deadline=time.monotonic()+2
                while runtimes[0].judgments['a'].get('a') is None and time.monotonic()<deadline:time.sleep(.01)
                raise EOFError()
            with patch('edge_vision.application_runtime.VideoApplicationRuntime',side_effect=factory),patch('edge_vision.server.ManagementServer',Server),patch('builtins.input',side_effect=stop_after_judgment),redirect_stdout(io.StringIO()):
                main(['--config',str(store.path)])
            self.assertIsNotNone(runtimes[0].application.video_status('a')['judgment'])
