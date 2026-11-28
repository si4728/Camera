import unittest

from edge_vision.inference import BoundingBox, Detection
from edge_vision.risk import ForkliftPersonRiskEvaluator, normalized_box_gap


class RiskTests(unittest.TestCase):
    def test_box_gap_is_zero_when_boxes_overlap(self):
        self.assertEqual(
            normalized_box_gap(
                BoundingBox(0.1, 0.1, 0.4, 0.4),
                BoundingBox(0.3, 0.3, 0.6, 0.6),
            ),
            0.0,
        )

    def test_close_pair_creates_tracked_risk(self):
        evaluator = ForkliftPersonRiskEvaluator(warning_gap=0.1, critical_gap=0.02)
        person = Detection(
            "person", 0.8, BoundingBox(0.31, 0.1, 0.41, 0.4), "cam-000002"
        )
        forklift = Detection(
            "forklift", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.4), "cam-000001"
        )
        risks = evaluator.evaluate([person, forklift])
        self.assertEqual(len(risks), 1)
        self.assertEqual(risks[0].class_name, "forklift_person_risk")
        self.assertEqual(risks[0].track_id, "cam-000001+cam-000002")
        self.assertEqual(risks[0].metadata["severity"], "critical")

    def test_distant_pair_is_not_a_risk(self):
        evaluator = ForkliftPersonRiskEvaluator(warning_gap=0.05)
        person = Detection("person", 0.8, BoundingBox(0.8, 0.1, 0.9, 0.4))
        forklift = Detection("forklift", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.4))
        self.assertEqual(evaluator.evaluate([person, forklift]), [])

    def test_invalid_thresholds_are_rejected(self):
        with self.assertRaises(ValueError):
            ForkliftPersonRiskEvaluator(warning_gap=0.02, critical_gap=0.03)


if __name__ == "__main__":
    unittest.main()
