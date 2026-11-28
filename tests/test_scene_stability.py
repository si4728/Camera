from dataclasses import replace
import unittest
import cv2,numpy as np
from edge_vision.scene_stability import BackgroundStability
from edge_vision.experimental_pose import ExperimentalPoseClassifier
from edge_vision.safety_pipelines import Posture
from tests.test_experimental_pose import policy,pose
from tests import test_experimental_pose as pose_tests
from tests.test_safety_pipelines import frame

class SceneTests(unittest.TestCase):
    def test_body_translation_needs_positive_background_evidence(self):
        for stable,expected in ((True,Posture.BENDING),(False,Posture.UNKNOWN),(None,Posture.UNKNOWN)):
            c=ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:False,
                reference_is_upright=lambda f,d:True,scene_stability_check=lambda f:True if f.sequence<3 else stable)
            pose_tests.ExperimentalPoseTests().baseline(c)
            d=pose('bending')
            d.metadata['keypoints']=[[x+.15,y,confidence] for x,y,confidence in d.metadata['keypoints']]
            self.assertEqual(c(frame(3),d),expected)

    def test_verified_scene_does_not_override_camera_motion_or_occlusion(self):
        c=ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:f.sequence==3,
            reference_is_upright=lambda f,d:True,scene_stability_check=lambda f:True)
        pose_tests.ExperimentalPoseTests().baseline(c)
        self.assertEqual(c(frame(3),pose()),Posture.UNKNOWN)
        self.assertFalse(c._tracks)

    def test_static_moving_and_textureless_background(self):
        rng=np.random.default_rng(4);image=rng.integers(0,255,(180,320,3),dtype=np.uint8)
        s=BackgroundStability();self.assertIsNone(s.observe(image,[]));self.assertIs(s.observe(image,[]),True)
        shifted=cv2.warpAffine(image,np.float32([[1,0,6],[0,1,0]]),(320,180))
        self.assertIs(s.observe(shifted,[]),False)
        blank=np.zeros_like(image);s=BackgroundStability();s.observe(blank,[]);self.assertIsNone(s.observe(blank,[]))
