from dataclasses import replace
import unittest
from edge_vision.experimental_pose import ExperimentalPoseClassifier
from edge_vision.safety_pipelines import FallPipeline,Posture
from tests.test_experimental_pose import policy,pose
from tests.test_safety_pipelines import frame

def folded_descent():
    d=pose()
    for (a,b),(x,y) in zip(((5,6),(11,12),(13,14),(15,16)),((.5,.3),(.5,.65),(.65,.75),(.5,.9))):
        for i in (a,b):d.metadata['keypoints'][i]=[x,y,.9]
    return d

class TemporalTests(unittest.TestCase):
    def setup_pipeline(self,enabled=True):
        c=ExperimentalPoseClassifier(policy(),camera_motion_check=lambda f:False,
            reference_is_upright=lambda f,d:d.metadata.get('reference_upright',False),
            scene_stability_check=lambda f:True,temporal_descent=enabled)
        p=FallPipeline(posture_classifier=c,lying_seconds=2,maximum_gap_seconds=2)
        for t in (0,1,2):p.evaluate(frame(t),[pose()])
        return c,p

    def test_descent_then_rotation_then_two_seconds_lying(self):
        c,p=self.setup_pipeline();r=p.evaluate(frame(2.2),[folded_descent()])[0]
        self.assertTrue(c.last_descent_candidate);self.assertNotEqual(r.posture,Posture.FALLING);self.assertFalse(r.confirmed)
        r=p.evaluate(frame(2.4),[pose('falling')])[0];self.assertEqual(r.posture,Posture.FALLING)
        for t in (3,4):self.assertFalse(p.evaluate(frame(t),[pose('lying')])[0].confirmed)
        self.assertTrue(p.evaluate(frame(5),[pose('lying')])[0].confirmed)

    def test_fast_squat_or_sit_can_be_descent_candidate_but_never_confirmed_without_rotation_and_lying(self):
        for kind in ('crouching','sitting'):
            c,p=self.setup_pipeline();p.evaluate(frame(2.2),[folded_descent()]);self.assertTrue(c.last_descent_candidate)
            for t in (2.4,3,4):self.assertFalse(p.evaluate(frame(t),[pose(kind)])[0].confirmed)
            p.evaluate(frame(4.21),[pose(kind)]);self.assertFalse(c.last_descent_candidate)

    def test_recovery_expiry_missing_pose_track_change_and_gap_cancel(self):
        for interruption in ('recovery','partial_recovery','expiry','missing','low_confidence','track_change','gap'):
            c,p=self.setup_pipeline();p.evaluate(frame(2.2),[folded_descent()])
            if interruption=='recovery':p.evaluate(frame(2.3),[pose()])
            elif interruption=='partial_recovery':
                recovering=folded_descent()
                for i in (11,12):recovering.metadata['keypoints'][i][1]=.63
                p.evaluate(frame(2.3),[recovering])
            elif interruption=='expiry':p.evaluate(frame(4.21),[pose('sitting')])
            elif interruption=='missing':p.evaluate(frame(2.3),[])
            elif interruption=='low_confidence':p.evaluate(frame(2.3),[pose(confidence=.1)])
            elif interruption=='track_change':p.observe_tracks(frame(2.3),[pose(track='new')])
            elif interruption=='gap':p.evaluate(frame(5),[pose('lying')])
            if interruption not in ('expiry','gap'):
                r=p.evaluate(frame(2.5),[pose('falling')])[0]
                self.assertFalse(r.confirmed)
            self.assertFalse(any(v.get('descent_started') is not None for v in c._tracks.values()))

    def test_bending_slow_intentional_lowering_and_no_reference_do_not_start_candidate(self):
        c,p=self.setup_pipeline()
        for t in (3,4):p.evaluate(frame(t),[pose('bending')]);self.assertFalse(c.last_descent_candidate)
        c,p=self.setup_pipeline();p.evaluate(frame(3),[folded_descent()]);self.assertFalse(c.last_descent_candidate)
        c,p=self.setup_pipeline();p.remove_camera('a')
        for t in (3,4,5):
            r=p.evaluate(frame(t),[pose('lying')])[0];self.assertEqual(r.posture,Posture.UNKNOWN);self.assertFalse(r.confirmed)

    def test_pose_identical_fast_intentional_lie_remains_known_false_confirmed_risk(self):
        # Unit-test geometry limitation, not actual video accuracy: the same
        # joint trajectory has no semantic evidence of intent or accidental fall.
        c,p=self.setup_pipeline();p.evaluate(frame(2.2),[folded_descent()]);p.evaluate(frame(2.4),[pose('falling')])
        for t in (3,4,5):r=p.evaluate(frame(t),[pose('lying')])[0]
        self.assertTrue(r.confirmed)
