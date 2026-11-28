import unittest
from datetime import datetime, timezone, timedelta
from edge_vision.domain import Frame
from edge_vision.inference import BoundingBox, Detection, ModelDescriptor, ModelRegistry, MultiModelInferenceScheduler
from edge_vision.safety_pipelines import PpePipeline, PpeState, FallPipeline, Posture, CandidateFallRunner


BOX = BoundingBox(.1,.1,.8,.9)
def frame(t=0, camera="a"):
    return Frame(
        camera,
        t,
        datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=t),
        bytes(100 * 100 * 3),
        100,
        100,
        "rgb24",
    )
def person(state="Standing", track="1", **extra):
    return Detection("person", .9, BOX, track, {"posture":state, **extra})


class SafetyTests(unittest.TestCase):
    def ppe(self):
        return PpePipeline("people", "equipment", required_items=("helmet","shoes","harness"),
                           label_map={"helmet_wear":("helmet","Worn"),"helmet_no_wear":("helmet","NotWorn")},
                           confidence=.6, minimum_person_height_pixels=20)

    def fall(self):
        return FallPipeline(posture_classifier=lambda f,d: d.metadata["posture"],
                            lying_seconds=2, maximum_gap_seconds=2)

    def test_ppe_missing_conflicting_occluded_and_ambiguous_evidence(self):
        p = self.ppe()
        worn = Detection("helmet_wear",.9,BoundingBox(.2,.2,.3,.3))
        outputs = {"persons":[person()],"equipment":[worn]}
        self.assertEqual(p.evaluate(frame(),outputs)[0].states["helmet"],PpeState.WORN)
        self.assertEqual(p.evaluate(frame(),outputs)[0].states["shoes"],PpeState.UNKNOWN)
        outputs["equipment"].append(Detection("helmet_no_wear",.9,worn.box))
        self.assertEqual(p.evaluate(frame(),outputs)[0].states["helmet"],PpeState.UNKNOWN)
        outputs["equipment"]=[worn]
        outputs["persons"]=[person(occluded=True)]
        self.assertEqual(p.evaluate(frame(),outputs)[0].states["helmet"],PpeState.UNKNOWN)
        outputs["persons"]=[person(),person(track="2")]
        self.assertTrue(all(r.states["helmet"]==PpeState.UNKNOWN for r in p.evaluate(frame(),outputs)))

    def test_fall_requires_transition_continuity_and_camera_isolation(self):
        p=self.fall()
        self.assertFalse(p.evaluate(frame(),[person("Lying")])[0].confirmed)
        p.evaluate(frame(1),[person("Falling")])
        p.evaluate(frame(2),[person("Lying")])
        self.assertFalse(p.evaluate(frame(3),[person("Lying")])[0].confirmed)
        self.assertTrue(p.evaluate(frame(4),[person("Lying")])[0].confirmed)
        self.assertFalse(p.evaluate(frame(4,"b"),[person("Lying")])[0].confirmed)
        p.evaluate(frame(5),[person("Bending")])
        self.assertFalse(p.evaluate(frame(6),[person("Lying")])[0].confirmed)

    def test_missing_unknown_gap_and_untracked_cancel_confirmation(self):
        for cancellation in ([],[person("Unknown")]):
            p=self.fall()
            p.evaluate(frame(),[person("Falling")])
            p.evaluate(frame(1),[person("Lying")])
            p.evaluate(frame(2),cancellation)
            self.assertFalse(p.evaluate(frame(3),[person("Lying")])[0].confirmed)
        p=self.fall();p.evaluate(frame(),[person("Falling")])
        self.assertFalse(p.evaluate(frame(4),[person("Lying")])[0].confirmed)
        self.assertFalse(p.evaluate(frame(5),[person("Falling",track=None)])[0].confirmed)

    def test_candidate_gate_and_association(self):
        class Pose:
            calls=0
            def infer(self,f):
                self.calls+=1
                return [person("Falling",track=None)]
        pose=Pose();runner=CandidateFallRunner(pose,self.fall(),minimum_overlap=.5)
        self.assertEqual(runner.process(frame(),[]),[]);self.assertEqual(pose.calls,0)
        self.assertEqual(runner.process(frame(1),[person()])[0].posture,Posture.FALLING)
        self.assertEqual(pose.calls,1)
        self.assertEqual(runner.process(frame(2),[person(),person(track="2")]),[])

    def test_invalid_policy_and_time_rejected(self):
        with self.assertRaises(ValueError):
            FallPipeline(posture_classifier=lambda f,d:"Unknown",lying_seconds=float("nan"),maximum_gap_seconds=2)
        p=self.fall();p.evaluate(frame(1),[person("Falling")])
        with self.assertRaises(ValueError):p.evaluate(frame(1),[person("Lying")])

    def test_ppe_connected_through_multimodel_scheduler(self):
        class Plugin:
            def __init__(self,identifier,labels,detections):
                self.descriptor=ModelDescriptor(identifier,"1","fake","object-detection",640,640,"fixture",labels)
                self.detections=detections
            def infer(self,f):return self.detections
        registry=ModelRegistry()
        for plugin in (Plugin("people",("person",),[person()]),Plugin("equipment",("helmet_wear","helmet_no_wear"),[])):
            registry.register(plugin);registry.activate(plugin.descriptor.model_id,"1")
        result=MultiModelInferenceScheduler(registry).process(frame(),[self.ppe()])
        self.assertEqual(result["ppe"][0].states["helmet"],PpeState.UNKNOWN)

    def test_pose_output_coordinates_and_invalid_shape(self):
        import numpy as np
        from edge_vision.safety_models import CpuPoseDetector
        adapter=object.__new__(CpuPoseDetector);adapter.confidence=.6
        raw=np.zeros((1,1,57),dtype=np.float32)
        raw[0,0,:6]=[10,20,80,90,.9,0];raw[0,0,6:]=np.tile([20,30,.8],17)
        detections=adapter.decode(raw,(100,100),1,0,0)
        self.assertAlmostEqual(detections[0].box.x1,.1)
        self.assertEqual(len(detections[0].metadata["keypoints"]),17)
        with self.assertRaises(ValueError):adapter.decode(raw[:,:,:56],(100,100),1,0,0)
