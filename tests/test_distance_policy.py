import json
from pathlib import Path
import tempfile
import unittest
from edge_vision.distance_policy import DistancePolicy, DistancePolicyStore, ResolutionRequirement
from edge_vision.config import JsonConfigStore
from tests.test_video_judgment import video_processor
from tests.test_safety_pipelines import frame,person

class DistancePolicyTests(unittest.TestCase):
    def test_installation_saved_heights_unknown_positions_and_independence(self):
        store=DistancePolicyStore('config/distance_policies.json')
        policies=store.load()
        for camera_id in ('camera1','camera2','camera3'):
            policy=JsonConfigStore(Path('config/cameras.json')).load_distance_policy(camera_id)
            installation=policy.installation
            self.assertEqual(installation.camera_id,camera_id)
            self.assertEqual(installation.height_reference_floor_id,'floor1')
            self.assertEqual(installation.mounting_floor_id,'floor2')
            self.assertEqual(installation.mounting_height_m,2.0)
            self.assertEqual(installation.camera_z_m,4.4)
            self.assertEqual({f.floor_id:f.elevation_m for f in installation.floors},{'floor1':0.0,'floor2':2.4})
            self.assertIsNone(installation.camera_xy_m);self.assertIsNone(installation.direction_degrees)
            self.assertIsNone(installation.calibration_ref)
            for floor in installation.floors:
                self.assertIsNone(floor.image_roi);self.assertIsNone(floor.calibration_ref)
            self.assertEqual(policy.mode,'disabled');self.assertEqual(policy.event_action,'preserve')
            self.assertEqual(policy.calibration_status,'incomplete');self.assertEqual(policy.max_distance_m,7.0)
            self.assertEqual(policy.distance_basis,'horizontal_ground');self.assertIsNone(policy.min_distance_m)
            self.assertTrue(all(r.minimum_height_pixels is None and r.minimum_width_pixels is None for r in policy.features.values()))
            self.assertEqual(policy.observe(person(),frame()),DistancePolicy().observe(person(),frame()) | {'distance_basis':'horizontal_ground'})
        self.assertIsNot(policies['camera1'].installation,policies['camera2'].installation)
        self.assertIsNot(policies['camera1'].installation.floors[0],policies['camera2'].installation.floors[0])
        document={k:v.to_dict() for k,v in policies.items()}
        document['camera1']['installation']['camera_xy_m']=[3.0,-2.0]
        self.assertIsNone(document['camera2']['installation']['camera_xy_m'])
        self.assertIsNone(policies['camera1'].installation.camera_xy_m)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'policies.json'
            path.write_text(json.dumps({'schema_version':1,'cameras':document}))
            reread=DistancePolicyStore(path).load()
            self.assertEqual(reread['camera1'].installation.camera_xy_m,(3.0,-2.0))
            self.assertIsNone(reread['camera2'].installation.camera_xy_m)

    def test_installation_invalid_heights_references_and_owner(self):
        from copy import deepcopy
        base=DistancePolicyStore('config/distance_policies.json').get('camera1').to_dict()
        edits=[('camera_z_m',4.3),('mounting_height_m',-1),('camera_z_m',float('nan')),
               ('mounting_floor_id','missing'),('height_reference_floor_id','missing'),
               ('calibration_ref','camera2-calibration'),('direction_degrees',0),('camera_xy_m',[0]),('camera_xy_m',[False,0])]
        for key,value in edits:
            changed=deepcopy(base);changed['installation'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):DistancePolicy.from_dict(changed)
        for key,value in [('elevation_m',.1),('calibration_ref','shared'),('image_roi',{'roi_id':'unknown'})]:
            changed=deepcopy(base);changed['installation']['floors'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):DistancePolicy.from_dict(changed)
        changed=deepcopy(base);changed['installation']['floors'] += (changed['installation']['floors'][0],)
        with self.assertRaises(ValueError):DistancePolicy.from_dict(changed)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'policies.json'
            path.write_text(json.dumps({'schema_version':1,'cameras':{'camera2':base}}))
            with self.assertRaises(ValueError):DistancePolicyStore(path).load()

    def test_explicit_reference_relative_to_selected_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); selected=root/'alternate';selected.mkdir()
            policy=selected/'rules';policy.mkdir()
            (policy/'range.json').write_text(json.dumps({'schema_version':1,'cameras':{'a':{'mode':'observe'}}}))
            config=selected/'custom.json'
            config.write_text(json.dumps({'schema_version':1,'cameras':[],'distance_policy_file':'rules/range.json'}))
            self.assertEqual(JsonConfigStore(config).load_distance_policy('a').mode,'observe')
            config.write_text(json.dumps({'schema_version':1,'cameras':[]}))
            (selected/'distance_policies.json').write_text('invalid unrelated file')
            self.assertEqual(JsonConfigStore(config).load_distance_policy('a').mode,'disabled')
            for reference in ('missing.json','',False,[]):
                config.write_text(json.dumps({'schema_version':1,'cameras':[],'distance_policy_file':reference}))
                with self.assertRaises(ValueError):JsonConfigStore(config).load_distance_policy('a')

    def test_disabled_and_observe_preserve_gates_roi_unknown_states_and_storage(self):
        from dataclasses import replace
        from tests.test_confidence_policy import ConfidenceTests
        from edge_vision.confidence_policy import ConfidencePolicy
        from edge_vision.local_confidence_events import LocalConfidenceEvents
        from edge_vision.detection_images import DetectionImageRecorder
        from edge_vision.detection_storage_config import DetectionStorageConfig
        from edge_vision.web import WebApplication
        from edge_vision.person_detection import DetectionSnapshot
        from edge_vision.safety_pipelines import PpeResult,PpeState,FallResult,Posture
        with tempfile.TemporaryDirectory() as tmp:
            for score in (.5499,.55,.6999,.70):
                for mode in ('disabled','observe'):
                    f,j=ConfidenceTests().observation(0,score)
                    j=replace(j,ppe=(PpeResult('a','1',{'helmet':PpeState.UNKNOWN},{'helmet':None},{'helmet':'occluded'}),),
                        postures=(FallResult('a','1',Posture.UNKNOWN,False,('missing_keypoints',)),))
                    observed=replace(j,prediction_trace={'distance_policy':{'observations':[DistancePolicy(mode=mode,max_distance_m=7.0,distance_basis='horizontal_ground').observe(d,f) for d in j.objects]}})
                    self.assertEqual(observed.objects,j.objects);self.assertEqual(observed.ppe,j.ppe);self.assertEqual(observed.postures,j.postures)
                    snap=DetectionSnapshot('a',0,observed.objects,0,'fixture','fixture')
                    self.assertEqual(len(WebApplication([],None).visible_detections(snap)),int(score>=.55))
                    for save_unknown in (False,True):
                        records=[];events=[]
                        for index,judgment in enumerate((j,observed)):
                            root=Path(tmp)/f'{score}-{mode}-{save_unknown}-{index}'
                            service=LocalConfidenceEvents(ConfidencePolicy(local_events_enabled=True),root/'events.db')
                            events.append(service.process(f,judgment))
                            recorder=DetectionImageRecorder(DetectionStorageConfig(record_links=True,save_unknown=save_unknown),
                                image_directory=root/'images',record_database=root/'records.db')
                            records.append(recorder.record(f,judgment))
                        self.assertEqual([e['event_type'] for e in events[0]],[e['event_type'] for e in events[1]])
                        self.assertEqual(len(events[1]),int(score>=.70))
                        def signatures(rows):
                            return [(r['detection_type'],r['state'],r['roi_id'],r['confidence'],r['metadata']['unknown_reasons']) for r in rows]
                        self.assertEqual(signatures(records[0]),signatures(records[1]))
                        if mode=='disabled':
                            self.assertEqual([(r['metadata']['review_status'],r['metadata']['training_candidate']) for r in records[0]],
                                             [(r['metadata']['review_status'],r['metadata']['training_candidate']) for r in records[1]])

    def test_defaults_and_camera_file(self):
        configured=JsonConfigStore(Path('config/cameras.json'))
        for camera_id in ('camera1','camera2','camera3'):
            policy=configured.load_distance_policy(camera_id)
            self.assertEqual(policy.mode,'disabled')
            self.assertEqual(policy.max_distance_m,7.0)
            self.assertEqual(policy.distance_basis,'horizontal_ground')
            self.assertEqual(policy.calibration_status,'incomplete')
            self.assertEqual(policy.event_action,'preserve')
            self.assertEqual(policy.observe(person(),frame())['distance_status'],'disabled')
        for policy in DistancePolicyStore(Path('config/distance_policies.json')).load().values():
            self.assertEqual(policy.mode,'disabled')
            self.assertIsNone(policy.min_distance_m);self.assertEqual(policy.max_distance_m,7.0)
            self.assertTrue(all(r.minimum_height_pixels is None for r in policy.features.values()))
        self.assertEqual(DistancePolicyStore('missing.json').get('unknown'),DistancePolicy())

    def test_invalid_policies(self):
        for value in ({'mode':'enforce'},{'event_action':'suppress'},{'calibration_status':'valid'},
                      {'max_distance_m':5},{'min_distance_m':float('nan')},{'max_distance_m':True},
                      {'min_distance_m':2,'max_distance_m':1,'distance_basis':'horizontal_ground'},
                      {'min_distance_m':8,'max_distance_m':7,'distance_basis':'horizontal_ground'},
                      {'features':{'other':{}}},{'features':{'ppe':{'coordinate_space':'model_input'}}},
                      {'features':{'ppe':{'minimum_height_pixels':-1}}},{'typo':1}, {'invalidate_on_changes':[]}):
            with self.subTest(value=value),self.assertRaises(ValueError):DistancePolicy.from_dict(value)

    def test_unknown_and_resolution_are_independent(self):
        p=DistancePolicy(mode='observe',features={'ppe':ResolutionRequirement(minimum_height_pixels=10000)})
        observation=p.observe(person(),frame())
        self.assertEqual(observation['distance_status'],'distance_unknown')
        self.assertIsNone(observation['distance_m'])
        # Fixture has no dimensions: unavailable is distinct from too small.
        from dataclasses import replace
        observation=p.observe(person(),replace(frame(),width=640,height=480))
        self.assertEqual(observation['features']['ppe']['status'],'too_small')
        self.assertEqual(observation['features']['fall']['status'],'not_configured')
        self.assertTrue(observation['unknown_evidence_candidate'])

    def test_unknown_evidence_metadata_and_toggle(self):
        from dataclasses import replace
        from tests.test_detection_images import sample
        from edge_vision.detection_images import DetectionImageRecorder
        from edge_vision.detection_storage_config import DetectionStorageConfig
        f,j=sample()
        observations=[DistancePolicy(mode='observe').observe(d,f) for d in j.objects]
        j=replace(j,prediction_trace={'distance_policy':{'observations':observations}})
        for enabled in (True,False):
            with tempfile.TemporaryDirectory() as tmp:
                recorder=DetectionImageRecorder(DetectionStorageConfig(record_links=True,save_unknown=enabled),
                    image_directory=Path(tmp)/'images',record_database=Path(tmp)/'records.db')
                records=recorder.record(f,j)
                self.assertTrue(records)
                for record in records:
                    self.assertEqual(record['metadata']['distance_unknown_evidence_candidate'],enabled)
                    self.assertTrue(record['metadata']['distance_policy_observations'])
                    if enabled:self.assertEqual(record['metadata']['review_status'],'pending_human_review')
                    self.assertIsNone(record['metadata']['ground_truth_label'])

    def test_judgment_preserves_objects_ppe_and_posture(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            (directory/'distance_policies.json').write_text(json.dumps({'schema_version':1,'cameras':{'a':{'mode':'observe'}}}))
            (directory/'cameras.json').write_text(json.dumps({'schema_version':1,'cameras':[],'distance_policy_file':'distance_policies.json'}))
            baseline=video_processor().process(frame(),[person()])
            video=video_processor();video.config_store=JsonConfigStore(directory/'cameras.json')
            observed=video.process(frame(),[person()])
            self.assertEqual(observed.objects,baseline.objects)
            self.assertEqual(observed.ppe,baseline.ppe)
            self.assertEqual(observed.postures,baseline.postures)
            self.assertEqual(observed.local_events,baseline.local_events)
            self.assertEqual(observed.prediction_trace['distance_policy']['observations'][0]['distance_status'],'distance_unknown')
            (directory/'distance_policies.json').write_text('{"schema_version":1,"cameras":{"a":{"event_action":"suppress"}}}')
            with self.assertRaises(ValueError):video.process(frame(1),[person()])

if __name__=='__main__':unittest.main()
