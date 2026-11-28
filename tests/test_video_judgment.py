from dataclasses import replace
from pathlib import Path
import tempfile
import time
import unittest

from edge_vision.inference import Detection,BoundingBox
from edge_vision.video_judgment import VideoJudgmentProcessor
from edge_vision.person_detection import PersonDetectionWorker,DetectionResultStore
from edge_vision.roi_config import MemoryRoiStore
from edge_vision.stream import FrameBroker
from edge_vision.safety_pipelines import FallPipeline,CandidateFallRunner,Posture
from tests.test_experimental_pose import pose,policy
from edge_vision.experimental_pose import ExperimentalPoseClassifier,ExperimentalCandidateSelector
from tests.test_safety_pipelines import frame,person
from tests.test_safety_service import processor
from tests.test_person_detection import FakePersonDetector


def video_processor():
    # Reuse explicit PPE fixture configuration; video processor receives no event store.
    base=processor(None)
    class PoseModel:
        def infer(self,f):return [pose("standing" if f.sequence<=2 else "bending",track=None)]
    classifier=ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:False,
                        reference_is_upright=lambda f,d:d.metadata.get("reference_upright",False))
    fall=FallPipeline(posture_classifier=classifier,lying_seconds=2,maximum_gap_seconds=2)
    return VideoJudgmentProcessor(ppe_model=base.ppe_model,ppe_pipeline=base.ppe_pipeline,
        fall_runner=CandidateFallRunner(PoseModel(),fall,minimum_overlap=.5),
        candidate_selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2),
        supported_object_classes=("person","forklift"),maximum_frame_gap_seconds=2)


class VideoJudgmentTests(unittest.TestCase):
    def test_video_worker_produces_objects_ppe_posture_without_storage(self):
        class Objects(FakePersonDetector):
            calls=0
            def infer(self,f):
                self.calls+=1
                return [person(),Detection("forklift",.9,BoundingBox(.8,.1,.95,.8))]
        model=Objects();video=video_processor();broker=FrameBroker();results=DetectionResultStore()
        worker=PersonDetectionWorker("a",broker,model,results,MemoryRoiStore(),ai_fps=1000,judgment_processor=video)
        worker.start()
        try:
            for t in (0,1,2,3):
                broker.publish(frame(t));deadline=time.monotonic()+2
                while (video.get("a") is None or video.get("a").frame_sequence!=t) and time.monotonic()<deadline:time.sleep(.005)
                self.assertEqual(video.get("a").frame_sequence,t)
            result=video.get("a")
            self.assertEqual(model.calls,4)
            self.assertEqual(result.postures[0].posture,Posture.BENDING)
            self.assertEqual({d.class_name for d in result.objects},{"person","forklift"})
            self.assertFalse(result.alarm_eligible)
            self.assertIn("Incorrect",result.unsupported_ppe_states)
            self.assertIsNone(worker.event_store);self.assertIsNone(worker.safety_processor)
        finally:worker.stop()

    def test_duplicate_time_track_gap_and_unsupported_class(self):
        video=video_processor()
        video.process(frame(),[person(),Detection("truck",.9,BoundingBox(.8,.1,.95,.8))])
        self.assertEqual(video.get("a").unsupported_object_classes,("truck",))
        with self.assertRaises(ValueError):video.process(frame(),[person()])
        self.assertIsNone(video.get("a"))
        with self.assertRaises(ValueError):video.process(frame(1),[person(),person()])
        video.process(frame(2),[person()]);video.process(frame(5),[person()])
        self.assertEqual(video.get("a").postures[0].posture,Posture.UNKNOWN)

    def test_occluded_person_metadata_survives_pose_association(self):
        video=video_processor()
        for t in (0,1,2):video.process(frame(t),[person()])
        video.process(frame(3),[person(occluded=True)])
        self.assertEqual(video.get("a").postures[0].posture,Posture.UNKNOWN)

    def test_detector_failure_invalidates_video_history_and_recovers(self):
        class Fault(FakePersonDetector):
            def infer(self,f):
                if f.sequence==1:raise ValueError("synthetic decode failure")
                return [person()]
        video=video_processor();broker=FrameBroker();results=DetectionResultStore()
        worker=PersonDetectionWorker("a",broker,Fault(),results,MemoryRoiStore(),ai_fps=1000,judgment_processor=video)
        worker.start()
        try:
            broker.publish(frame());deadline=time.monotonic()+2
            while video.get("a") is None and time.monotonic()<deadline:time.sleep(.005)
            broker.publish(frame(1));deadline=time.monotonic()+2
            while worker.last_judgment_error is None and time.monotonic()<deadline:time.sleep(.005)
            self.assertIsNone(video.get("a"));self.assertEqual(worker.last_judgment_error,"ValueError")
            broker.publish(frame(2));deadline=time.monotonic()+2
            while video.get("a") is None and time.monotonic()<deadline:time.sleep(.005)
            self.assertEqual(video.get("a").postures[0].posture,Posture.UNKNOWN)
        finally:worker.stop()

    def test_no_person_or_excluded_roi_skips_ppe_and_pose(self):
        from edge_vision.inference import PolygonRoi
        video=video_processor()
        class Unexpected:
            def infer(self,f):raise AssertionError("model must not run without relevant persons")
        video.ppe_model=Unexpected();video.fall_runner.pose_model=Unexpected()
        video.process(frame(),[])
        self.assertEqual(video.get("a").ppe,());self.assertEqual(video.get("a").postures,())
        roi=PolygonRoi("empty",((.9,.9),(1,.9),(1,1),(.9,1)))
        video.ppe_pipeline.rois=[roi];video.fall_runner.pipeline.rois=[roi]
        video.process(frame(1),[person()])
        self.assertEqual(video.get("a").ppe,())
        self.assertEqual(video.get("a").postures[0].posture,Posture.UNKNOWN)

    def test_reset_is_serialized_with_in_progress_model_inference(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        video=video_processor();entered=threading.Event();release=threading.Event()
        started=threading.Event();finished=threading.Event()
        class BlockingPpe:
            def infer(self,f):
                entered.set()
                if not release.wait(2):raise TimeoutError("fixture release missing")
                return []
        video.ppe_model=BlockingPpe()
        def reset():
            started.set();video.reset_camera("a");finished.set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            process=pool.submit(video.process,frame(),[person()])
            self.assertTrue(entered.wait(2));resetting=pool.submit(reset)
            try:
                self.assertTrue(started.wait(2));self.assertFalse(finished.wait(.05))
            finally:release.set()
            process.result(2);resetting.result(2)
        self.assertIsNone(video.get("a"))

    def test_worker_rejects_wrong_camera_frame_without_model_call(self):
        class Unexpected(FakePersonDetector):
            def infer(self,f):raise AssertionError("wrong camera must be rejected before inference")
        video=video_processor();broker=FrameBroker()
        worker=PersonDetectionWorker("a",broker,Unexpected(),DetectionResultStore(),MemoryRoiStore(),
                                     judgment_processor=video)
        worker.start()
        try:
            broker.publish(frame(camera="b"));deadline=time.monotonic()+2
            while worker.last_judgment_error is None and time.monotonic()<deadline:time.sleep(.005)
            self.assertEqual(worker.last_judgment_error,"ValueError")
            self.assertIsNone(video.get("a"));self.assertIsNone(video.get("b"))
        finally:worker.stop()

    def test_rgb_video_input_is_normalized_in_video_only_mode(self):
        import cv2,numpy as np
        class JpegObjects(FakePersonDetector):
            def infer(self,f):
                if f.codec!="mjpeg":raise ValueError("JPEG required")
                image=cv2.imdecode(np.frombuffer(f.payload,np.uint8),cv2.IMREAD_COLOR)
                if image is None or tuple(image[0,0])!=(0,0,254):raise ValueError("wrong color conversion")
                return [person()]
        video=video_processor();broker=FrameBroker()
        worker=PersonDetectionWorker("a",broker,JpegObjects(),DetectionResultStore(),MemoryRoiStore(),judgment_processor=video)
        rgb=np.zeros((100,100,3),np.uint8);rgb[:,:,0]=255
        source=replace(frame(),payload=rgb.tobytes(),codec="rgb24")
        worker.start()
        try:
            broker.publish(source);deadline=time.monotonic()+2
            while video.get("a") is None and time.monotonic()<deadline:time.sleep(.005)
            self.assertIsNotNone(video.get("a"));self.assertIsNone(worker.last_judgment_error)
            self.assertEqual(source.codec,"rgb24");self.assertIsNone(worker.event_store)
        finally:worker.stop()
