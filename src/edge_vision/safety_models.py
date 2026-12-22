"""Explicit CPU adapters for the existing PPE and end-to-end COCO pose exports."""
import ast
from dataclasses import replace

import cv2
import numpy as np

from .field_capture import frame_as_jpeg
from .inference import BoundingBox, Detection
from .object_detection import YoloObjectDetector


PPE_LABELS = ("belt_wear", "belt_no_wear", "hook_connected", "hook_not_connected",
              "shoes_wear", "shoes_no_wear", "helmet_wear", "helmet_no_wear")


class CpuPpeDetector(YoloObjectDetector):
    def __init__(self, model_path, *, confidence, nms_threshold, input_size=640, threads=4):
        super().__init__(model_path, PPE_LABELS, confidence, nms_threshold, input_size, "rgb", threads=threads)
        metadata = self._session.get_modelmeta().custom_metadata_map
        names = ast.literal_eval(metadata.get("names", "{}"))
        if tuple(names.get(i) for i in range(8)) != PPE_LABELS or metadata.get("task") != "detect":
            raise ValueError("PPE export label/task contract mismatch")
        self._descriptor = replace(self._descriptor, model_id="ppe-detector", version="existing-export-v1")

    def infer(self, frame):
        return super().infer(replace(frame, payload=frame_as_jpeg(frame), codec="mjpeg"))


class CpuPoseDetector(YoloObjectDetector):
    def __init__(self, model_path, *, confidence, input_size=640, threads=4):
        super().__init__(model_path, ("person",), confidence, 0.45, input_size, "rgb", threads=threads)
        metadata = self._session.get_modelmeta().custom_metadata_map
        if (metadata.get("task") != "pose" or metadata.get("end2end") != "True"
                or ast.literal_eval(metadata.get("kpt_shape", "[]")) != [17, 3]
                or ast.literal_eval(metadata.get("names", "{}")) != {0: "person"}):
            raise ValueError("expected end-to-end 17-keypoint person pose export")
        self._descriptor = replace(self._descriptor, model_id="pose-detector", task="pose",
                                   version="existing-export-v1")

    def infer(self, frame):
        image = cv2.imdecode(np.frombuffer(frame_as_jpeg(frame), dtype=np.uint8), cv2.IMREAD_COLOR)
        tensor, ratio, px, py = self._preprocess(image)
        with self._lock:
            raw = self._session.run([self._output_name], {self._input_name: tensor})[0]
        return self.decode(raw, image.shape[:2], ratio, px, py)

    def decode(self, raw, image_shape, ratio, px, py):
        if raw.ndim != 3 or raw.shape[0] != 1 or raw.shape[2] != 57 or not np.isfinite(raw).all():
            raise ValueError("invalid end-to-end pose output")
        height, width = image_shape
        result = []
        for row in raw[0]:
            if row[4] < self.confidence:
                continue
            if not 0 <= row[4] <= 1 or row[5] != 0:
                raise ValueError("invalid person pose score/class")
            box = row[:4].copy()
            box[[0, 2]] = ((box[[0, 2]]-px)/ratio/width).clip(0, 1)
            box[[1, 3]] = ((box[[1, 3]]-py)/ratio/height).clip(0, 1)
            if box[0] >= box[2] or box[1] >= box[3]:
                continue
            keypoints = row[6:].reshape(17, 3).copy()
            keypoints[:, 0] = (keypoints[:, 0]-px)/ratio/width
            keypoints[:, 1] = (keypoints[:, 1]-py)/ratio/height
            result.append(Detection("person", float(row[4]), BoundingBox(*map(float, box)),
                                    metadata={"keypoints": keypoints.tolist()}))
        return result
