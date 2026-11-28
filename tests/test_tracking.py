import unittest

from edge_vision.inference import BoundingBox, Detection
from edge_vision.tracking import IoUTracker, box_iou


class TrackingTests(unittest.TestCase):
    def test_iou(self):
        left = BoundingBox(0.1, 0.1, 0.3, 0.3)
        self.assertEqual(box_iou(left, left), 1.0)
        self.assertEqual(box_iou(left, BoundingBox(0.5, 0.5, 0.7, 0.7)), 0.0)

    def test_same_object_keeps_track_id(self):
        tracker = IoUTracker("cam")
        first = tracker.update([Detection("person", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.5))])
        second = tracker.update([Detection("person", 0.8, BoundingBox(0.11, 0.1, 0.31, 0.5))])
        self.assertEqual(first[0].track_id, second[0].track_id)
        self.assertEqual(second[0].metadata["track_age"], 2)

    def test_classes_do_not_share_tracks(self):
        tracker = IoUTracker("cam")
        person = tracker.update([Detection("person", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.5))])
        forklift = tracker.update([Detection("forklift", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.5))])
        self.assertNotEqual(person[0].track_id, forklift[0].track_id)

    def test_stale_track_expires(self):
        tracker = IoUTracker("cam", max_missed=1)
        first = tracker.update([Detection("person", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.5))])
        tracker.update([])
        tracker.update([])
        self.assertEqual(tracker.active_track_count, 0)
        replacement = tracker.update([Detection("person", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.5))])
        self.assertNotEqual(first[0].track_id, replacement[0].track_id)


if __name__ == "__main__":
    unittest.main()
