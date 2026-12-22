from dataclasses import replace
import json,tempfile,time,unittest
from pathlib import Path
from edge_vision.application_runtime import VideoApplicationRuntime,existing_auth_for_same_origin
from edge_vision.config import JsonConfigStore,CameraRegistry
from edge_vision.domain import CameraConfig
from edge_vision.detection_storage_config import DetectionStorageConfig
from edge_vision.video_recording import VideoRecordingConfig
from tests.test_application_runtime import Model,Source

class Camera3Tests(unittest.TestCase):
    def test_exact_approved_path_only_existing_camera1_origin_reference(self):
        existing=CameraConfig('camera1','fixture','http://fixture-user:fixture-pass@hanjin.dvrhost.net:84/live/video1.mjpg')
        camera=CameraConfig('camera3','fixture','http://hanjin.dvrhost.net:84/live/video3.mjpg')
        self.assertNotEqual(existing_auth_for_same_origin(camera,existing).stream_url,camera.stream_url)
        for url in ('http://hanjin.dvrhost.net:85/live/video3.mjpg','http://other.test:84/live/video3.mjpg',
                    'http://hanjin.dvrhost.net:84/live/video3.mjpg?q=1','http://hanjin.dvrhost.net:84/live/video2.mjpg'):
            other=replace(camera,stream_url=url);self.assertEqual(existing_auth_for_same_origin(other,existing),other)
        self.assertEqual(existing_auth_for_same_origin(camera,replace(existing,id='other')),camera)

    def test_schema_three_cameras_failure_isolation_and_separate_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=JsonConfigStore(root/'config/cameras.json')
            cameras=[CameraConfig(f'camera{i}',f'fixture{i}',f'http://hanjin.dvrhost.net:84/live/video{i}.mjpg',ai_fps=15) for i in (1,2,3)]
            registry=CameraRegistry(store)
            for camera in cameras:registry.upsert(camera)
            store.save_detection_storage(DetectionStorageConfig(save_images=True,save_raw_images=True,save_predictions=True,record_links=True))
            for camera in cameras:store.save_video_recording(VideoRecordingConfig(enabled=True,output_directory='../segments',segment_seconds=.1),camera_id=camera.id)
            before=store.path.read_bytes();sources=[];models=[];attempts=[]
            def source(camera):
                attempts.append(camera.id)
                if camera.id=='camera3':raise ConnectionError('fixture camera3 unavailable')
                value=Source(camera);sources.append(value);return value
            def model(kind,path):value=Model(kind);models.append(value);return value
            existing=replace(cameras[0],stream_url='http://fixture-user:fixture-pass@hanjin.dvrhost.net:84/live/video1.mjpg')
            runtime=VideoApplicationRuntime(store,root,store.load_cameras(),existing_camera=existing,source_factory=source,model_factory=model)
            runtime.start()
            try:
                deadline=time.monotonic()+2
                while (any(runtime.judgments[k].get(k) is None for k in ('camera1','camera2')) or 'camera3' not in attempts) and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual({runtime.judgments[k].get(k).camera_id for k in ('camera1','camera2')},{'camera1','camera2'})
                self.assertIsNone(runtime.judgments['camera3'].get('camera3'))
                self.assertEqual(runtime.application.cameras.keys(),{'camera1','camera2','camera3'})
                self.assertTrue(all('@' in s.camera.stream_url for s in sources))
            finally:runtime.close()
            self.assertEqual(store.path.read_bytes(),before);self.assertTrue(all(s.closed for s in sources));self.assertTrue(all(m.closed for m in models))
            self.assertCountEqual([m.kind for m in models], ['objects','ppe','pose']);self.assertIn('camera3',attempts)
            assets=list((root/'data/detection_images').rglob('*_raw.png'))
            self.assertEqual(len({p.parent.parent.name for p in assets}),2)
            paths=[Path(runtime.recorders[k].status()['segment_paths'][0]).parent.parent for k in ('camera1','camera2')]
            self.assertNotEqual(*paths);self.assertEqual(runtime.recorders['camera3'].status()['segment_paths'],[])
            self.assertFalse((root/'data/events.db').exists())
