import tempfile
import unittest
from pathlib import Path

from edge_vision.roi_config import JsonRoiStore, RoiConfig


class RoiConfigTests(unittest.TestCase):
    def test_round_trip_multiple_include_and_exclude_rois(self):
        with tempfile.TemporaryDirectory() as directory:
            store = JsonRoiStore(Path(directory) / "roi.json")
            rois = [
                RoiConfig("work", "작업구역", ((0.1, 0.1), (0.9, 0.1), (0.5, 0.8))),
                RoiConfig("mask", "제외구역", ((0.0, 0.0), (0.2, 0.0), (0.1, 0.2)), True),
            ]
            store.replace("camera1", rois)
            self.assertEqual(store.get("camera1"), rois)

    def test_rejects_invalid_and_duplicate_rois(self):
        with tempfile.TemporaryDirectory() as directory:
            store = JsonRoiStore(Path(directory) / "roi.json")
            with self.assertRaises(ValueError):
                store.replace("camera1", [RoiConfig("bad", "Bad", ((0, 0), (1, 1)))])
            roi = RoiConfig("same", "Same", ((0, 0), (1, 0), (0, 1)))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                store.replace("camera1", [roi, roi])


if __name__ == "__main__":
    unittest.main()

