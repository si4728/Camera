from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from edge_vision.config import JsonConfigStore,CameraRegistry
from edge_vision.detection_storage_config import DetectionStorageConfig
from edge_vision.detection_images import DetectionImageRecorder
from edge_vision.domain import CameraConfig
from edge_vision.events import Event,SqliteEventStore
from edge_vision.inference import Detection,BoundingBox
from edge_vision.safety_pipelines import PpeResult,PpeState,FallResult,Posture
from edge_vision.video_judgment import VideoJudgment
from tests.test_safety_pipelines import frame,person
from tests.test_video_judgment import video_processor


def sample(t=0,roi=True,camera="a"):
    f=replace(frame(t,camera),payload=np.zeros((100,100,3),np.uint8).tobytes(),codec="rgb24")
    p=replace(person(),metadata={"roi_ids":["inside"] if roi else []})
    forklift=Detection("forklift",.8,BoundingBox(.8,.1,.95,.8),"fork-1",{"roi_ids":["inside"]})
    judgment=VideoJudgment(camera,t,(p,forklift),
        (PpeResult(camera,p.track_id,{"helmet":PpeState.NOT_WORN},{"helmet":.9}),),
        (FallResult(camera,p.track_id,Posture.LYING,True),),(),("Incorrect",))
    return f,judgment


class DetectionImageTests(unittest.TestCase):
    def test_unknown_review_candidate_independent_of_confirmed_fall_and_toggle(self):
        f,j=sample()
        p=replace(j.objects[0],metadata={"roi_ids":["inside"],"occluded":True})
        j=replace(j,objects=(p,j.objects[1]),ppe=(PpeResult("a","1",{"helmet":PpeState.UNKNOWN},{"helmet":None},{"helmet":"occluded"}),),
            postures=(FallResult("a","1",Posture.UNKNOWN,False,("missing_keypoints",),{"keypoints":None}),),model_versions={"pose":{"version":"fixture-v1"}})
        with tempfile.TemporaryDirectory() as directory:
            recorder=self.recorder(Path(directory),save_images=True,record_links=True,save_unknown=True,fall_confirmed_only=True)
            records=recorder.record(f,j);unknown=[r for r in records if r["detection_type"] in {"ppe","fall"}]
            self.assertEqual(len(unknown),2)
            for r in unknown:
                self.assertTrue(r["metadata"]["training_candidate"])
                self.assertEqual(r["metadata"]["review_status"],"pending_human_review")
                self.assertIsNone(r["metadata"]["ground_truth_label"]);self.assertIsNone(r["event_id"])
                self.assertEqual(r["metadata"]["model_versions"]["pose"]["version"],"fixture-v1")
                self.assertTrue(r["metadata"]["unknown_reasons"])
            fall=next(r for r in unknown if r["detection_type"]=="fall")
            self.assertEqual(fall["state"],"Unknown");self.assertIsNone(fall["confidence"])
            store=SqliteEventStore(Path(directory)/"events.db")
            event=Event("real","a","inside","fall-rule","fall_confirmed",f.captured_at,.9,"1");store.add(event)
            with self.assertRaises(ValueError):recorder.link_existing_event(fall["detection_id"],"real",store)
        with tempfile.TemporaryDirectory() as directory:
            recorder=self.recorder(Path(directory),record_links=True,save_unknown=False)
            self.assertEqual({r["detection_type"] for r in recorder.record(f,j)},{"roi_person","forklift"})

    def test_concurrent_recorders_deduplicate_multiple_objects_durably(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);f,j=sample()
            second=replace(j.objects[0],track_id="second",box=BoundingBox(.5,.1,.7,.8))
            j=replace(j,objects=(*j.objects,second))
            recorders=[self.recorder(root,save_images=True,record_links=True) for _ in range(2)]
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda recorder:recorder.record(f,j),recorders))
            self.assertEqual(sorted(map(len,results)),[0,5])
            self.assertEqual(len(list((root/"images").rglob("*.jpg"))),1)

    def recorder(self,root,**values):
        return DetectionImageRecorder(DetectionStorageConfig(**values),image_directory=root/"images",record_database=root/"records.db")

    def test_independent_off_image_only_record_only_and_type_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            recorder=self.recorder(root);self.assertEqual(recorder.record(*sample()),[])
            self.assertFalse((root/"records.db").exists())
            recorder=self.recorder(root,save_images=False,record_links=True)
            records=recorder.record(*sample());self.assertEqual(len(records),4)
            self.assertTrue(all(r["image_path"] is None and r["event_id"] is None for r in records))
            self.assertFalse((root/"images").exists())
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root,save_images=True,record_links=False,
                types={"ppe":False,"roi_person":True,"forklift":False,"fall":False})
            records=recorder.record(*sample());self.assertEqual(len(records),1)
            self.assertTrue((root/"images"/records[0]["image_path"]).is_file())
            with self.assertRaises(KeyError):recorder.get(records[0]["detection_id"])

    def test_simultaneous_types_share_one_image_and_keep_distinct_correlations(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root,save_images=True,record_links=True)
            records=recorder.record(*sample(camera="../bad:camera"))
            self.assertEqual({r["detection_type"] for r in records},{"ppe","roi_person","forklift","fall"})
            self.assertEqual(len({r["correlation_id"] for r in records}),4)
            self.assertEqual(len({r["image_path"] for r in records}),1)
            image=(root/"images"/records[0]["image_path"]).resolve()
            self.assertIn((root/"images").resolve(),image.parents)
            self.assertEqual(records[0]["event_id"],None)
            ppe=next(r for r in records if r["detection_type"]=="ppe")
            self.assertEqual(ppe["confidence"],.9)

    def test_roi_inside_outside_and_restart_cooldown_state_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);settings=dict(save_images=True,record_links=True)
            first=self.recorder(root,**settings).record(*sample())
            restarted=self.recorder(root,**settings)
            self.assertEqual(restarted.record(*sample(1)),[])
            f,j=sample(6);j=replace(j,ppe=(PpeResult("a","1",{"helmet":PpeState.WORN},{"helmet":.8}),))
            changed=restarted.record(f,j)
            self.assertEqual([r["detection_type"] for r in changed],["ppe"])
            outside=restarted.record(*sample(40,roi=False))
            self.assertNotIn("roi_person",[r["detection_type"] for r in outside])
            self.assertEqual(restarted.get(first[0]["detection_id"])["event_id"],None)

    def test_failure_is_recorded_and_does_not_destroy_video_judgment(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root,save_images=True,record_links=True)
            recorder.root.write_text("blocking file")
            records=recorder.record(*sample())
            self.assertTrue(all(r["image_path"] is None and r["metadata"]["image_error"] for r in records))
            self.assertEqual(len(records),4)
            video=video_processor()
            class Failing:
                def record(self,*args):raise OSError("storage failed")
            video.image_recorder=Failing();result=video.process(frame(),[person()])
            self.assertIsNotNone(result);self.assertIsNotNone(video.get("a"))
            self.assertEqual(video.last_storage_error,"OSError")

    def test_link_only_existing_matching_event_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);recorder=self.recorder(root,record_links=True)
            records=recorder.record(*sample());target=next(r for r in records if r["detection_type"]=="roi_person")
            store=SqliteEventStore(root/"events.db")
            with self.assertRaises(KeyError):recorder.link_existing_event(target["detection_id"],"missing",store)
            event=Event("actual-event","a","inside","person-rule","person",frame().captured_at,.9,"1")
            store.add(event);recorder.link_existing_event(target["detection_id"],event.event_id,store)
            restarted=self.recorder(root,record_links=True)
            self.assertEqual(restarted.get(target["detection_id"])["event_id"],event.event_id)
            self.assertEqual(json.loads(restarted.get(target["detection_id"])["metadata_json"])["event_link_status"],"linked")
            self.assertEqual(len(store.search()),1)
            wrong=replace(event,event_id="wrong",camera_id="other");store.add(wrong)
            with self.assertRaises(ValueError):restarted.link_existing_event(target["detection_id"],wrong.event_id,store)
            old=replace(event,event_id="old",occurred_at=event.occurred_at-timedelta(seconds=100));store.add(old)
            with self.assertRaises(ValueError):restarted.link_existing_event(target["detection_id"],old.event_id,store)

    def test_config_preserves_cameras_other_settings_and_options_through_crud(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/"config"/"cameras.json";path.parent.mkdir()
            original={"schema_version":1,"cameras":[],"unrelated":{"value":7}}
            path.write_text(json.dumps(original))
            store=JsonConfigStore(path);store.save_detection_storage(DetectionStorageConfig(save_images=True,record_links=True))
            registry=CameraRegistry(store);registry.upsert(CameraConfig("c","Camera","rtsp://example.test/mock"))
            self.assertTrue(store.load_detection_storage().save_images)
            self.assertEqual(json.loads(path.read_text())["unrelated"],{"value":7})
            registry.remove("c");self.assertTrue(store.load_detection_storage().record_links)
            recorder=DetectionImageRecorder.from_config_store(store)
            self.assertEqual(recorder.root,(root/"data"/"detection_images").resolve())
            self.assertEqual(recorder.database,(root/"data"/"detection_records.db").resolve())
        with self.assertRaises(ValueError):DetectionStorageConfig(save_images="yes")
        with self.assertRaises(ValueError):DetectionStorageConfig(minimum_interval_seconds=40,cooldown_seconds=30)
