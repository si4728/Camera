from dataclasses import replace
import json,tempfile,unittest,time
from pathlib import Path
import cv2,numpy as np
from edge_vision.confidence_policy import ConfidencePolicy
from edge_vision.config import JsonConfigStore
from edge_vision.local_confidence_events import LocalConfidenceEvents
from edge_vision.detection_images import DetectionImageRecorder
from edge_vision.detection_storage_config import DetectionStorageConfig
from edge_vision.safety_pipelines import PpeResult,PpeState,FallResult,Posture
from edge_vision.web import WebApplication
from edge_vision.person_detection import DetectionSnapshot
from tests.test_detection_images import sample
from tests.test_video_judgment import video_processor

class ConfidenceTests(unittest.TestCase):
    def observation(self,t,score,camera='a'):
        f,j=sample(t,camera=camera);d=replace(j.objects[0],confidence=score)
        return f,replace(j,objects=(d,),ppe=(),postures=())

    def test_camera_overrides_fallback_and_exact_boundaries(self):
        policy=ConfidencePolicy(camera_box_min_confidence={'camera5':.50,'camera6':.45})
        web=WebApplication([],None,confidence_policy=policy)
        for camera,threshold in [('camera1',.55),('camera5',.50),('camera6',.45)]:
            for score in (threshold-.00001,threshold):
                f,j=self.observation(0,score,camera)
                snap=DetectionSnapshot(camera,0,j.objects,0,'fixture','fixture')
                self.assertEqual(len(web.visible_detections(snap)),int(score>=threshold))
            self.assertEqual(web.video_status(camera)['confidence_policy']['effective_box_min_confidence'],threshold)
        self.assertEqual(policy.event_min_confidence,.70)

    def test_camera_override_validation_and_config_round_trip(self):
        for overrides in ([],None,{'':.4},{'camera6':True},{'camera6':'0.45'},{'camera6':-.1},{'camera6':.71},{'camera6':float('nan')}):
            with self.assertRaises(ValueError):ConfidencePolicy(camera_box_min_confidence=overrides)
        with tempfile.TemporaryDirectory() as directory:
            store=JsonConfigStore(Path(directory)/'cameras.json')
            policy=ConfidencePolicy(camera_box_min_confidence={'camera6':.45})
            store.save_confidence_policy(policy)
            self.assertEqual(store.load_confidence_policy(),policy)
            web=WebApplication([],None,config_store=store)
            self.assertEqual(web.confidence_policy.box_threshold_for('camera6'),.45)
            store.save_confidence_policy(ConfidencePolicy())
            self.assertEqual(store.load_confidence_policy().box_threshold_for('camera6'),.55)

    def test_camera_override_applies_to_saved_images_but_not_events(self):
        policy=ConfidencePolicy(local_events_enabled=True,camera_box_min_confidence={'camera6':.45})
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            recorder=DetectionImageRecorder(DetectionStorageConfig(save_images=True),image_directory=root/'images',record_database=root/'records.db',confidence_policy=policy)
            events=LocalConfidenceEvents(policy,root/'events.db')
            for camera,drawn in [('camera6',True),('camera1',False)]:
                f,j=self.observation(0,.50,camera)
                from unittest.mock import patch
                with patch('edge_vision.detection_images.cv2.rectangle',wraps=cv2.rectangle) as rectangle:
                    recorder._image(f,j)
                    self.assertEqual(rectangle.called,drawn)
                self.assertEqual(events.process(f,j),[])

    def test_camera_override_applies_to_event_evidence_annotations(self):
        from edge_vision.evidence import EventEvidenceStore
        from edge_vision.events import Event
        from edge_vision.field_capture import frame_as_jpeg
        from unittest.mock import patch
        policy=ConfidencePolicy(camera_box_min_confidence={'camera6':.45})
        with tempfile.TemporaryDirectory() as directory:
            evidence=EventEvidenceStore(Path(directory),confidence_policy=policy)
            for camera,drawn in [('camera6',True),('camera1',False)]:
                f,j=self.observation(0,.50,camera)
                f=replace(f,payload=frame_as_jpeg(f),codec='mjpeg')
                event=Event(camera,camera,'camera','rule','person',f.captured_at,.8,None)
                with patch('edge_vision.evidence.cv2.rectangle',wraps=cv2.rectangle) as rectangle:
                    evidence.save(event,f,list(j.objects))
                    self.assertEqual(rectangle.called,drawn)

    def test_exact_display_event_boundaries_keep_raw_predictions(self):
        policy=ConfidencePolicy(local_events_enabled=True)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);events=LocalConfidenceEvents(policy,root/'events.db')
            recorder=DetectionImageRecorder(DetectionStorageConfig(save_images=True,save_raw_images=True,save_predictions=True,record_links=True,cooldown_seconds=0,minimum_interval_seconds=0),
                image_directory=root/'images',record_database=root/'records.db',confidence_policy=policy)
            web=WebApplication([],None,confidence_policy=policy)
            for t,score in enumerate((.5499,.55,.6999,.70)):
                f,j=self.observation(t,score);local=events.process(f,j);j=replace(j,local_events=tuple(local))
                records=recorder.record(f,j);assets=records[0]['metadata']['frame_assets']
                snap=DetectionSnapshot('a',t,j.objects,0,'fixture','fixture')
                self.assertEqual(len(web.visible_detections(snap)),int(score>=.55))
                self.assertEqual(len(local),int(score>=.70))
                pred=json.loads((root/'images'/assets['prediction_path']).read_text(encoding='utf-8'))
                self.assertEqual(pred['final_objects'][0]['confidence'],score)
                raw=cv2.imread(str(root/'images'/assets['raw_path']));ann=cv2.imread(str(root/'images'/assets['annotated_path']))
                self.assertEqual(bool(np.any(raw!=ann)),score>=.55)
                if local:self.assertEqual(records[0]['event_id'],local[0]['event_id'])
            self.assertEqual(len(events.store.search()),1)

    def test_no_rounding_promotes_sub_boundary_display_score(self):
        f,j=self.observation(0,.54999);snap=DetectionSnapshot('a',0,j.objects,0,'fixture','fixture')
        self.assertEqual(snap.to_dict()['detections'][0]['confidence'],.55)
        self.assertEqual(WebApplication([],None).visible_detections(snap),[])

    def test_valid_states_and_actual_confidence_basis_unknown_never_becomes_safety_event(self):
        with tempfile.TemporaryDirectory() as directory:
            events=LocalConfidenceEvents(ConfidencePolicy(local_events_enabled=True),Path(directory)/'events.db')
            f,j=self.observation(0,.9)
            j=replace(j,ppe=(PpeResult('a','1',{'helmet':PpeState.UNKNOWN},{'helmet':None}),),
                postures=(FallResult('a','1',Posture.UNKNOWN,True),))
            self.assertEqual([e['event_type'] for e in events.process(f,j)],['person'])
            f,j=self.observation(31,.9);j=replace(j,ppe=(PpeResult('a','1',{'helmet':PpeState.NOT_WORN},{'helmet':.6999}),),
                postures=(FallResult('a','1',Posture.LYING,False),))
            self.assertEqual([e['event_type'] for e in events.process(f,j)],['person'])
            f,j=self.observation(62,.9);j=replace(j,ppe=(PpeResult('a','1',{'helmet':PpeState.NOT_WORN},{'helmet':.70}),),
                postures=(FallResult('a','1',Posture.LYING,True),))
            result=events.process(f,j);ppe=next(e for e in result if e['event_type'].startswith('ppe_'))
            self.assertEqual(ppe['confidence'],.70);self.assertIn('known_not_worn',ppe['metadata']['confidence_basis'])
            fall=next(e for e in result if e['event_type']=='fall_confirmed');self.assertIn('not_fall_probability',fall['metadata']['confidence_basis'])
            self.assertTrue(all(not e['metadata']['alarm_eligible'] and e['metadata']['delivery']=='local_sqlite_only' for e in result))

    def test_durable_cooldown_confidence_flicker_state_recovery_and_camera_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'events.db';policy=ConfidencePolicy(local_events_enabled=True)
            e=LocalConfidenceEvents(policy,path);self.assertEqual(len(e.process(*self.observation(0,.70))),1)
            e=LocalConfidenceEvents(policy,path);self.assertEqual(e.process(*self.observation(1,.70)),[])
            e.process(*self.observation(2,.6999));self.assertEqual(e.process(*self.observation(3,.70)),[])
            self.assertEqual(len(e.process(*self.observation(30,.70))),1)
            self.assertEqual(len(e.process(*self.observation(30,.70,'camera2'))),1)

    def test_new_local_event_forces_same_frame_record_instead_of_linking_prior_cooldown_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);policy=ConfidencePolicy(local_events_enabled=True)
            service=LocalConfidenceEvents(policy,root/'events.db')
            recorder=DetectionImageRecorder(DetectionStorageConfig(save_images=True,save_raw_images=True,save_predictions=True,record_links=True),
                image_directory=root/'images',record_database=root/'records.db',confidence_policy=policy)
            f,j=self.observation(0,.55);old=recorder.record(f,j)[0]
            f,j=self.observation(1,.70);result=service.process(f,j);j=replace(j,local_events=tuple(result));saved=recorder.record(f,j)[0]
            self.assertNotEqual(old['metadata']['frame_id'],saved['metadata']['frame_id'])
            self.assertEqual(saved['metadata']['frame_id'],result[0]['metadata']['frame_id'])
            self.assertEqual(saved['event_id'],result[0]['event_id']);service.attach_assets(saved['metadata']['frame_id'],saved['metadata']['frame_assets'])
            event=service.store.get(result[0]['event_id']);self.assertEqual(event.metadata['evidence_image'],saved['metadata']['frame_assets']['annotated_path'])

    def test_config_three_cameras_preserved_and_processor_storage_failure_isolated(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=JsonConfigStore(root/'cameras.json')
            store.path.write_text(json.dumps({'schema_version':1,'cameras':[],'other':{'preserved':True}}))
            policy=ConfidencePolicy(local_events_enabled=True);store.save_confidence_policy(policy)
            self.assertEqual(store.load_confidence_policy(),policy);self.assertTrue(json.loads(store.path.read_text())['other']['preserved'])
            processor=video_processor();processor.local_event_service=LocalConfidenceEvents(policy,root/'events.db')
            class Failed:
                def record(self,*args):raise OSError('fixture storage failure')
            processor.image_recorder=Failed();f,j=self.observation(0,.70);result=processor.process(f,j.objects)
            self.assertTrue(result.local_events);self.assertEqual(processor.last_storage_error,'OSError');self.assertIsNone(processor.last_event_error)

    def test_three_camera_runtime_local_events_pair_links_and_no_external_delivery(self):
        from edge_vision.application_runtime import VideoApplicationRuntime
        from edge_vision.domain import CameraConfig
        from tests.test_application_runtime import Model,Source
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=JsonConfigStore(root/'config/cameras.json')
            cameras=[CameraConfig(f'camera{i}',f'fixture{i}',f'http://example.test/{i}',ai_fps=15) for i in (1,2,3)]
            store.save_cameras(cameras);store.save_confidence_policy(ConfidencePolicy(local_events_enabled=True))
            store.save_detection_storage(DetectionStorageConfig(save_images=True,save_raw_images=True,save_predictions=True,record_links=True))
            runtime=VideoApplicationRuntime(store,root,cameras,existing_camera=cameras[0],source_factory=Source,model_factory=lambda kind,path:Model(kind))
            runtime.start()
            try:
                deadline=time.monotonic()+3
                while len({e.camera_id for e in runtime.local_event_service.store.search()})<3 and time.monotonic()<deadline:time.sleep(.01)
            finally:runtime.close()
            events=runtime.local_event_service.store.search()
            self.assertEqual({e.camera_id for e in events},{'camera1','camera2','camera3'})
            self.assertTrue(all(e.confidence>=.70 and not e.metadata['alarm_eligible'] for e in events))
            self.assertTrue(all(e.event_type!='fall_confirmed' for e in events))
            self.assertTrue(any('frame_assets' in e.metadata for e in events))
            self.assertFalse(list(root.rglob('*outbox*')))

    def test_rate_limit_preserves_ppe_persistence_only_for_same_track_and_roi(self):
        for change_roi in (False, True):
            with self.subTest(change_roi=change_roi), tempfile.TemporaryDirectory() as directory:
                events = LocalConfidenceEvents(ConfidencePolicy(local_events_enabled=True,
                    event_persistence_seconds=2), Path(directory)/'events.db')
                events.process(*sample(0))
                f, j = sample(1, roi=not change_roi)
                skipped = replace(j, ppe=(), ppe_rate_limited=True)
                self.assertFalse(events.process(f, skipped))
                result = events.process(*sample(2))
                self.assertEqual(any(e['event_type'].startswith('ppe_') for e in result), not change_roi)

    def test_forklift_gate_persistence_and_known_ppe_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            e=LocalConfidenceEvents(ConfidencePolicy(local_events_enabled=True,event_persistence_seconds=1),Path(directory)/'events.db')
            f,j=self.observation(0,.70);j=replace(j,objects=(replace(j.objects[0],class_name='forklift'),))
            self.assertEqual(e.process(f,j),[])
            f2,j2=self.observation(1,.70);j2=replace(j2,objects=(replace(j2.objects[0],class_name='forklift'),))
            self.assertEqual(e.process(f2,j2)[0]['event_type'],'forklift')
            e=LocalConfidenceEvents(ConfidencePolicy(local_events_enabled=True),Path(directory)/'ppe.db')
            def observation(t,state):
                f,j=self.observation(t,.9)
                return f,replace(j,ppe=(PpeResult('a','1',{'helmet':state},{'helmet':.9}),))
            self.assertTrue(any(v['event_type'].startswith('ppe_') for v in e.process(*observation(0,PpeState.NOT_WORN))))
            e.process(*observation(1,PpeState.WORN))
            self.assertFalse(any(v['event_type'].startswith('ppe_') for v in e.process(*observation(2,PpeState.NOT_WORN))))
            e.process(*observation(3,PpeState.WORN))
            self.assertTrue(any(v['event_type'].startswith('ppe_') for v in e.process(*observation(6,PpeState.NOT_WORN))))
