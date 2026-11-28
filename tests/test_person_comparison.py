import sys
import tempfile
import json
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "training" / "cpu"))
from compare_person_candidates import Box, reference_size, score_image, latency_stats, validated_labels
from compare_person_candidates import sha256
from validate_offline_comparison import verify
from audit_and_tune_cpu import audit, same_predictions


class PersonComparisonTests(unittest.TestCase):
    def test_duplicate_and_low_iou_predictions_are_false_positives(self):
        gt = [Box(.1, .1, .2, .3), Box(.6, .1, .7, .3)]
        predictions = [(gt[0], .9), (gt[0], .8), (Box(.6, .1, .7, .15), .9)]
        metrics, failures = score_image(gt, predictions, 640, 640, .25)
        self.assertEqual([metrics["all"][key] for key in ("tp", "fp", "fn")], [1, 2, 1])
        self.assertEqual(failures[0]["status"], "low_iou")

    def test_small_subset_keeps_large_matches_out_of_false_positives(self):
        small = Box(.1, .1, .2, .13)
        large = Box(.5, .1, .7, .7)
        extra = Box(.8, .1, .85, .13)
        metrics, _ = score_image([small, large], [(small, .9), (large, .9), (extra, .8)], 640, 640, .25)
        subset = metrics["small_lt32"]
        self.assertEqual([subset[key] for key in ("tp", "fp", "fn")], [1, 1, 0])
        self.assertEqual(subset["precision"], .5)

    def test_reference_size_uses_letterbox_and_strict_boundaries(self):
        self.assertEqual(reference_size(Box(0, 0, .1, .09), 640, 320), "tiny_lt16")
        self.assertEqual(reference_size(Box(0, 0, .1, .1), 640, 320), "small_16_32")
        self.assertEqual(reference_size(Box(0, 0, .1, .1), 640, 640), "medium_32_64")
        self.assertEqual(reference_size(Box(0, 0, .1, .05), 640, 640), "small_16_32")

    def test_threshold_filters_predictions_and_unmatched_gt_is_fn(self):
        gt = Box(.1, .1, .2, .2)
        metrics, failures = score_image([gt], [(gt, .2)], 640, 640, .25)
        self.assertEqual(metrics["all"]["fn"], 1)
        self.assertEqual(metrics["all"]["fp"], 0)
        self.assertEqual(failures[0]["status"], "fn")

    def test_latency_throughput_is_serial_service_rate(self):
        result = latency_stats([10, 20, 30])
        self.assertEqual(result["mean_ms"], 20)
        self.assertEqual(result["serial_images_per_second"], 50)

    def test_invalid_or_missing_labels_are_not_silently_negative_images(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            with self.assertRaises(FileNotFoundError):
                validated_labels(path)
            for content in ("1 .5 .5 .2", "2 .5 .5 .2 .2", "1 nan .5 .2 .2", "1 .5 .5 0 .2"):
                path.write_text(content)
                with self.assertRaises(ValueError):
                    validated_labels(path)
            path.write_text("1 .5 .5 .2 .2")
            self.assertEqual(len(validated_labels(path)[1]), 1)

    def test_evidence_gate_rejects_failed_parity_and_changed_models(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "model.onnx"
            model.write_bytes(b"model fixture")
            historical = root / "historical.json"
            historical.write_text("{}")
            reproduction = dict(old_summary=str(historical), old_summary_sha256=sha256(historical), counts_match=True)
            candidate = dict(model=str(model), sha256=sha256(model),
                             accuracy={"0.25": {"all": {"tp": 1, "fn": 1}, "small_lt32": {"tp": 1, "fn": 0}}},
                             latency={"by_threshold": {"0.25": {"samples": 4}}})
            summary = dict(candidates={name: candidate for name in ("full_320", "tiled_320_2x2", "full_640_same_weights")},
                           parity={"status": "passed"}, blockers=[],
                           historical_reproduction={name: reproduction for name in ("full_320", "tiled_320_2x2")},
                           dataset={"persons": 2, "images": 2, "gt_size_counts": {"tiny_lt16": 1}},
                           configuration={"repeats": 2}, checkpoint=None, source_sha256={})
            (root / "summary.json").write_text(json.dumps(summary))
            self.assertEqual(verify(root)["status"], "passed")
            summary["parity"]["status"] = "failed"
            (root / "summary.json").write_text(json.dumps(summary))
            self.assertEqual(verify(root)["status"], "failed")
            summary["parity"]["status"] = "passed"
            (root / "summary.json").write_text(json.dumps(summary))
            model.write_bytes(b"changed")
            self.assertTrue(any("Model hash changed" in issue for issue in verify(root)["issues"]))

    def test_split_audit_detects_duplicates_and_sequence_leakage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for split in ("train", "val", "test", "external_test"):
                (root / "images" / split).mkdir(parents=True)
            (root / "images/train/rf_frame_shared_1_jpg_one.jpg").write_bytes(b"one")
            (root / "images/val/rf_frame_shared_2_jpg_two.jpg").write_bytes(b"two")
            (root / "images/external_test/copy.jpg").write_bytes(b"one")
            result = audit(root)
            self.assertEqual(len(result["cross_split_exact_duplicates"]), 1)
            self.assertEqual(result["known_sequence_intersections"]["train__val"], ["shared"])

    def test_thread_equivalence_rejects_missing_detection_and_coordinate_drift(self):
        row = ("person", .1, .2, .3, .4, .9)
        self.assertTrue(same_predictions([row], [row]))
        self.assertFalse(same_predictions([row], []))
        self.assertFalse(same_predictions([row], [("person", .1, .2, .3, .5, .9)]))


if __name__ == "__main__":
    unittest.main()
