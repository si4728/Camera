import sys
import unittest
from pathlib import Path


TRAINING_DIR = Path(__file__).parents[1] / "training" / "cpu"
sys.path.insert(0, str(TRAINING_DIR))
from train_cpu import resolve_device  # noqa: E402


class FakeCuda:
    def __init__(self, available: bool, count: int = 0):
        self.available = available
        self.count = count

    def is_available(self):
        return self.available

    def device_count(self):
        return self.count


class FakeTorch:
    def __init__(self, available: bool, count: int = 0):
        self.cuda = FakeCuda(available, count)


class TrainingDeviceTests(unittest.TestCase):
    def test_auto_prefers_cuda_and_falls_back_to_cpu(self):
        self.assertEqual(resolve_device(FakeTorch(True, 1), "auto"), "cuda:0")
        self.assertEqual(resolve_device(FakeTorch(False), "auto"), "cpu")

    def test_explicit_cuda_is_validated(self):
        self.assertEqual(resolve_device(FakeTorch(True, 2), "cuda:1"), "cuda:1")
        with self.assertRaises(RuntimeError):
            resolve_device(FakeTorch(False), "cuda")
        with self.assertRaises(ValueError):
            resolve_device(FakeTorch(True, 1), "cuda:2")

    def test_unknown_device_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve_device(FakeTorch(False), "gpu")


if __name__ == "__main__":
    unittest.main()
