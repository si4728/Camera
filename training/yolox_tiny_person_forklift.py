"""YOLOX-Tiny experiment for the forklift/person COCO dataset.

Copy this file into a YOLOX checkout (or pass it to tools/train.py with -f).
Set PERSON_FORKLIFT_DATASET when the prepared dataset is not at the default
project-relative location.
"""

from __future__ import annotations

import os
from pathlib import Path

from yolox.exp import Exp as YoloXExp


class Exp(YoloXExp):
    def __init__(self) -> None:
        super().__init__()
        self.num_classes = 2
        self.depth = 0.33
        self.width = 0.375
        self.input_size = (416, 416)
        self.test_size = (416, 416)
        self.random_size = (10, 20)
        self.max_epoch = 100
        self.warmup_epochs = 5
        self.no_aug_epochs = 15
        self.eval_interval = 5
        self.enable_mixup = False
        self.data_num_workers = 4

        default_dataset = Path(__file__).resolve().parents[1] / "datasets" / "person_forklift"
        self.data_dir = os.environ.get("PERSON_FORKLIFT_DATASET", str(default_dataset))
        self.train_ann = "instances_train2017.json"
        self.val_ann = "instances_val2017.json"
        self.test_ann = "instances_test2017.json"
        self.exp_name = "yolox_tiny_person_forklift"
