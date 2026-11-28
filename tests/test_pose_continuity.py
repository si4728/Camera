from dataclasses import replace
import unittest
from edge_vision.pose_continuity import PoseContinuityBridge
from tests.test_experimental_pose import pose
from tests.test_safety_pipelines import frame,person

class ContinuityTests(unittest.TestCase):
    def anchored(self):
        bridge=PoseContinuityBridge()
        for t in (0,.2):self.assertEqual(bridge.update(frame(t),[person()],[pose(track=None)]),[])
        return bridge

    def test_supports_existing_identity_only_and_keeps_detector_deadline(self):
        bridge=self.anchored();r=bridge.update(frame(.4),[],[pose(track=None)])
        self.assertEqual(len(r),1);self.assertEqual(r[0].track_id,person().track_id)
        self.assertTrue(r[0].metadata['continuity_only']);self.assertTrue(r[0].metadata['person_detector_missing'])
        for t in (.6,.8,1,1.2,1.4,1.6,1.8,2,2.2):bridge.update(frame(t),[],[pose(track=None)])
        self.assertEqual(bridge.update(frame(2.4),[],[pose(track=None)]),[])

    def test_never_creates_identity_without_repeated_verified_person_pose(self):
        b=PoseContinuityBridge();self.assertEqual(b.update(frame(0),[],[pose(track=None)]),[])
        b.update(frame(.2),[person()],[pose(track=None)])
        self.assertEqual(b.update(frame(.4),[],[pose(track=None)]),[])
        b=PoseContinuityBridge()
        for t in (0,.2):b.update(frame(t),[person()],[])
        self.assertEqual(b.update(frame(.4),[],[pose(track=None)]),[])

    def test_missing_low_confidence_occluded_or_ambiguous_pose_cancels_anchor(self):
        for values in ([],[pose(confidence=.1)],[replace(pose(),metadata={'occluded':True})],[pose(track=None),pose(track=None)]):
            b=self.anchored();self.assertEqual(b.update(frame(.4),[],values),[])
            self.assertEqual(b.update(frame(.6),[],[pose(track=None)]),[])

    def test_new_primary_identity_does_not_receive_old_anchor_or_duplicate_support(self):
        b=self.anchored();self.assertEqual(b.update(frame(.4),[person(track='new')],[pose(track=None)]),[])
        self.assertEqual(b.update(frame(.6),[],[pose(track=None)]),[])

    def test_spatial_gap_time_gap_and_multiple_people_do_not_guess(self):
        b=self.anchored();self.assertEqual(b.update(frame(1),[],[pose(track=None)]),[])
        b=self.anchored();d=pose(track=None)
        d=replace(d,box=replace(d.box,x1=.91,x2=.99));self.assertEqual(b.update(frame(.4),[],[d]),[])
        b=PoseContinuityBridge()
        for t in (0,.2):b.update(frame(t),[person(track='a'),person(track='b')],[pose(track=None)])
        self.assertEqual(b.update(frame(.4),[],[pose(track=None)]),[])

    def test_camera_scope_nonmonotonic_and_large_joint_displacement_reject(self):
        b=self.anchored();self.assertEqual(b.update(frame(.4,camera='other'),[],[pose(track=None)]),[])
        b=self.anchored();self.assertEqual(b.update(frame(.2),[],[pose(track=None)]),[])
        b=self.anchored();d=pose(track=None)
        d.metadata['keypoints']=[[.95,.95,c] for x,y,c in d.metadata['keypoints']]
        self.assertEqual(b.update(frame(.21),[],[d]),[])
        b=self.anchored();self.assertEqual(b.update(replace(frame(.4),width=1280),[],[pose(track=None)]),[])
        b=self.anchored();b.update(frame(.4),[replace(person(),metadata={'occluded':True})],[pose(track=None)])
        self.assertEqual(b.update(frame(.6),[],[pose(track=None)]),[])
