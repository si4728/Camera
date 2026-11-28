from dataclasses import replace
import json,unittest
from pathlib import Path
from edge_vision.experimental_pose import ExperimentalPoseClassifier
from edge_vision.safety_pipelines import Posture
from tests.test_experimental_pose import policy,pose
from tests.test_safety_pipelines import frame

class OrientationTests(unittest.TestCase):
    def run_fixture(self,orientation,stable=True,low=False):
        fixture=json.loads((Path(__file__).parent/'fixtures/fall05_horizontal_body.json').read_text(encoding='utf-8'))
        c=ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:False,reference_is_upright=lambda f,d:f.sequence<=2,
            scene_stability_check=lambda f:True if f.sequence<=2 else stable,orientation_lying=orientation)
        def observed(t,index):
            values=fixture['frames'][index];d=pose();d.metadata['keypoints']=[list(p) for p in values['keypoints']]
            if low and index:d.metadata['keypoints'][15][2]=.1
            return replace(frame(t),width=values['width'],height=values['height']),d
        for t in (0,1,2):f,d=observed(t,0);c(f,d)
        f,d=observed(3,1);return c(f,d)

    def test_actual_horizontal_body_is_not_crouching_and_explicit_orientation_mode_resolves_it(self):
        self.assertEqual(self.run_fixture(False),Posture.UNKNOWN)
        self.assertEqual(self.run_fixture(True),Posture.LYING)

    def test_horizontal_mode_requires_stable_scene_and_reliable_joints(self):
        self.assertEqual(self.run_fixture(True,False),Posture.UNKNOWN)
        self.assertEqual(self.run_fixture(True,None),Posture.UNKNOWN)
        self.assertEqual(self.run_fixture(True,True,True),Posture.UNKNOWN)

    def test_upright_bending_crouching_and_sitting_are_not_horizontal_lying(self):
        for kind in ('standing','bending','crouching','sitting'):
            c=ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:False,reference_is_upright=lambda f,d:True,
                scene_stability_check=lambda f:True,orientation_lying=True)
            for t in (0,1,2):c(frame(t),pose())
            self.assertNotEqual(c(frame(3),pose(kind)),Posture.LYING)
