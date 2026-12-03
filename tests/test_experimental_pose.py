from dataclasses import replace
import math
import unittest

from edge_vision.experimental_pose import PosePolicy,ExperimentalPoseClassifier,ExperimentalCandidateSelector
from edge_vision.safety_pipelines import FallPipeline,Posture,CandidateFallRunner
from tests.test_safety_pipelines import frame,person


def policy(**changes):
    values=dict(keypoint_confidence=.6,minimum_body_fraction=.08,maximum_gap_seconds=2,
        baseline_samples=2,standing_leg_alignment=.85,standing_height_ratio=.8,
        bending_torso_alignment=.4,lying_axis_alignment=.35,lying_torso_leg_alignment=.7,
        lying_height_ratio=.25,falling_height_speed=1,maximum_foot_drift=.25,crouching_height_ratio=.6,
        sitting_thigh_alignment=.3,sitting_shin_alignment=.85,crouching_segment_alignment=.7,walking_speed=.2)
    return PosePolicy(**{**values,**changes})


def pose(kind="standing",*,track="1",rotation=0,confidence=.9,small=False,reference=None):
    shapes={"standing":((.5,.2),(.5,.5),(.5,.7),(.5,.9)),
            "bending":((.2,.5),(.5,.5),(.5,.7),(.5,.9)),
            "crouching":((.5,.4),(.5,.7),(.7,.8),(.5,.9)),
            "sitting":((.5,.4),(.5,.7),(.7,.7),(.7,.9)),
            "falling":((.1,.85),(.3,.85),(.4,.88),(.5,.9)),
            "lying":((.1,.9),(.3,.9),(.4,.9),(.5,.9))}
    points=[[.5,.3,confidence] for _ in range(17)]
    for (a,b),xy in zip(((5,6),(11,12),(13,14),(15,16)),shapes[kind]):
        for index in (a,b):points[index]=[*xy,confidence]
    angle=math.radians(rotation)
    for point in points:
        x,y=point[0]-.5,point[1]-.5
        if small:x,y=x*.03,y*.03
        point[0]=.5+x*math.cos(angle)-y*math.sin(angle)
        point[1]=.5+x*math.sin(angle)+y*math.cos(angle)
    return replace(person(track=track),metadata={"keypoints":points,"reference_upright":kind=="standing" if reference is None else reference})


class ExperimentalPoseTests(unittest.TestCase):
    def test_explicit_calibration_probe_does_not_wait_for_periodic_interval(self):
        selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2,
            force_probe=lambda f,d:f.sequence<=1)
        self.assertEqual(len(selector(frame(0),[person()])),1)
        from dataclasses import replace
        from datetime import timedelta
        second=replace(frame(0),sequence=1,captured_at=frame(0).captured_at+timedelta(seconds=.2))
        self.assertEqual(len(selector(second,[person()])),1)
        third=replace(second,sequence=2,captured_at=second.captured_at+timedelta(seconds=.2))
        self.assertEqual(selector(third,[person()]),[])
    def classifier(self):
        return ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:False,
                    reference_is_upright=lambda f,d:d.metadata.get("reference_upright",False))

    def baseline(self,c,rotation=0,camera="a"):
        for t in (0,1):self.assertEqual(c(frame(t,camera),pose(rotation=rotation)),Posture.UNKNOWN)
        self.assertEqual(c(frame(2,camera),pose(rotation=rotation)),Posture.STANDING)

    def test_supported_lower_body_distinguishes_bending_and_head_nod(self):
        for tilt in (0,25,-25):
            c=self.classifier();self.baseline(c,rotation=tilt)
            self.assertEqual(c(frame(3),pose("bending",rotation=tilt)),Posture.BENDING)
            nod=pose(rotation=tilt);nod.metadata["keypoints"][0]=[.45,.5,.9]
            self.assertEqual(c(frame(4),nod),Posture.STANDING)

    def test_rapid_hip_descent_lower_body_change_and_lying_duration(self):
        c=self.classifier();pipeline=FallPipeline(posture_classifier=c,lying_seconds=2,maximum_gap_seconds=2)
        for t in (0,1,2):self.assertFalse(pipeline.evaluate(frame(t),[pose()])[0].confirmed)
        falling=pipeline.evaluate(frame(2.25),[pose("falling")])[0]
        self.assertEqual(falling.posture,Posture.FALLING);self.assertFalse(falling.confirmed)
        for t in (3,4):self.assertFalse(pipeline.evaluate(frame(t),[pose("lying")])[0].confirmed)
        result=pipeline.evaluate(frame(5),[pose("lying")])[0]
        self.assertEqual(result.posture,Posture.LYING);self.assertTrue(result.confirmed)
        self.assertFalse(pipeline.evaluate(frame(6),[pose()])[0].confirmed)

    def test_crouching_sitting_and_already_lying_do_not_arm_fall(self):
        for kind in ("crouching","sitting"):
            c=self.classifier();self.baseline(c)
            self.assertEqual(c(frame(3),pose(kind)),Posture.CROUCHING if kind=="crouching" else Posture.UNKNOWN)
        c=self.classifier()
        for t in (0,1,2):self.assertEqual(c(frame(t),pose("lying")),Posture.UNKNOWN)
        c=self.classifier();self.baseline(c)
        # Gradual intentional lowering is not a fast fall; ending in Lying cannot confirm alone.
        pipeline=FallPipeline(posture_classifier=c,lying_seconds=1,maximum_gap_seconds=2)
        for t,y in ((3,.6),(4,.7),(5,.8)):
            d=pose("falling")
            for index in (11,12):d.metadata["keypoints"][index][1]=y
            self.assertFalse(pipeline.evaluate(frame(t),[d])[0].confirmed)
        for t in (6,7,8):self.assertFalse(pipeline.evaluate(frame(t),[pose("lying")])[0].confirmed)

    def test_lower_body_occlusion_low_confidence_small_and_track_change_reset(self):
        for invalid in (replace(pose(),metadata={"occluded":True}),pose(confidence=.1),pose(small=True)):
            c=self.classifier();self.baseline(c)
            self.assertEqual(c(frame(3),invalid),Posture.UNKNOWN)
            self.assertEqual(c(frame(4),pose()),Posture.UNKNOWN)
        c=self.classifier();self.baseline(c)
        occluded=pose();occluded.metadata["keypoints"][15][2]=.1
        self.assertEqual(c(frame(3),occluded),Posture.UNKNOWN)
        self.assertEqual(c(frame(4),pose(track="new")),Posture.UNKNOWN)

    def test_camera_tilt_change_scene_motion_and_time_gap_reset(self):
        c=self.classifier();self.baseline(c)
        self.assertEqual(c(frame(3),pose(rotation=30)),Posture.UNKNOWN)
        c=self.classifier();self.baseline(c)
        self.assertEqual(c(frame(5),pose()),Posture.UNKNOWN)
        c=self.classifier();self.baseline(c)
        self.assertEqual(c(frame(2),pose()),Posture.UNKNOWN)
        c=ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:f.sequence==3,
                                    reference_is_upright=lambda f,d:True)
        self.baseline(c);self.assertEqual(c(frame(3),pose()),Posture.UNKNOWN)

    def test_candidate_probe_skipping_preserves_baseline_but_missing_person_resets(self):
        c=self.classifier();pipeline=FallPipeline(posture_classifier=c,lying_seconds=2,maximum_gap_seconds=2)
        class Model:
            calls=0
            def infer(self,f):self.calls+=1;return [pose(track=None)]
        model=Model();runner=CandidateFallRunner(model,pipeline,minimum_overlap=.5)
        selector=ExperimentalCandidateSelector(probe_seconds=1,motion_rate=1,hold_seconds=.1,maximum_gap_seconds=2)
        for t in (0,.5,1,1.5,2):
            pipeline.observe_tracks(frame(t),[person()])
            result=runner.process(frame(t),selector(frame(t),[person()]))
        self.assertEqual(model.calls,3);self.assertEqual(result[0].posture,Posture.STANDING)
        pipeline.observe_tracks(frame(2.1),[])
        self.assertEqual(c(frame(3),pose()),Posture.UNKNOWN)

    def test_policy_validation_and_camera_scope(self):
        with self.assertRaises(ValueError):policy(falling_height_speed=float("nan"))
        with self.assertRaises(ValueError):policy(lying_height_ratio=.9)
        c=self.classifier();self.baseline(c)
        self.assertEqual(c(frame(3,"b"),pose("falling")),Posture.UNKNOWN)

    def test_pose_geometry_connected_to_actual_worker_and_local_event(self):
        import tempfile,time
        from pathlib import Path
        from edge_vision.events import SqliteEventStore
        from edge_vision.person_detection import PersonDetectionWorker,DetectionResultStore
        from edge_vision.roi_config import MemoryRoiStore
        from edge_vision.stream import FrameBroker
        from tests.test_safety_service import processor
        from tests.test_person_detection import FakePersonDetector
        class GeometryModel:
            def infer(self,f):
                kind="standing" if f.sequence<=2 else ("falling" if f.sequence==2.25 else "lying")
                return [pose(kind,track=None)]
        class People(FakePersonDetector):
            def infer(self,f):return [person()]
        with tempfile.TemporaryDirectory() as directory:
            store=SqliteEventStore(Path(directory)/"events.db");service=processor(store)
            service.fall_runner.pose_model=GeometryModel()
            service.fall_runner.pipeline.classify=self.classifier()
            broker,results=FrameBroker(),DetectionResultStore()
            worker=PersonDetectionWorker("a",broker,People(),results,MemoryRoiStore(),ai_fps=1000,safety_processor=service)
            worker.start()
            try:
                for t in (0,1,2,2.25,3,4,5):
                    broker.publish(frame(t));deadline=time.monotonic()+2
                    while (results.get("a") is None or results.get("a").frame_sequence!=t) and time.monotonic()<deadline:
                        time.sleep(.005)
                    self.assertEqual(results.get("a").frame_sequence,t)
                    # This integration fixture needs every temporal observation.
                    # Respect the worker's sampling interval even when a result
                    # becomes visible immediately after publish on a fast thread.
                    time.sleep(worker.period)
                falls=[e for e in store.search() if e.event_type=="fall_confirmed"]
                self.assertEqual(len(falls),1)
                self.assertFalse(falls[0].metadata["alarm_eligible"])
                self.assertEqual(falls[0].metadata["frame_sequence"],5)
            finally:worker.stop()

    def test_missing_joint_and_unstable_reference_are_unknown(self):
        c=self.classifier();self.baseline(c)
        broken=pose();broken.metadata["keypoints"][13]=None
        self.assertEqual(c(frame(3),broken),Posture.UNKNOWN)
        c=self.classifier();self.assertEqual(c(frame(),pose()),Posture.UNKNOWN)
        shifted=pose()
        for point in shifted.metadata["keypoints"]:point[0]+=.2
        self.assertEqual(c(frame(1),shifted),Posture.UNKNOWN)
        self.assertEqual(c(frame(2),pose()),Posture.UNKNOWN)

    def test_walking_sitting_and_fast_squat_lower_body_patterns(self):
        c=self.classifier();self.baseline(c)
        for t,shift in ((3,.1),(4,.2)):
            d=pose()
            for point in d.metadata["keypoints"]:point[0]+=shift
            self.assertEqual(c(frame(t),d),Posture.WALKING)
        c=self.classifier()
        for t in (0,1,2):
            d=pose()
            for point in d.metadata["keypoints"]:point[0]+=.2
            c(frame(t),d)
        self.assertEqual(c(frame(3),pose("sitting")),Posture.SITTING)
        c=self.classifier();self.baseline(c)
        self.assertEqual(c(frame(2.1),pose("crouching")),Posture.CROUCHING)
