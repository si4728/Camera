from __future__ import annotations

import math
from dataclasses import replace, asdict

import cv2
import numpy as np

from .domain import Frame
from .inference import BoundingBox, Detection, ModelDescriptor
from .object_detection import YoloObjectDetector


def tile_windows(
    width: int, height: int, rows: int = 2, columns: int = 2, overlap: float = 0.20
) -> list[tuple[int, int, int, int]]:
    if width <= 0 or height <= 0 or rows <= 0 or columns <= 0:
        raise ValueError("image size, rows and columns must be positive")
    if not 0 <= overlap < 1:
        raise ValueError("overlap must be in [0, 1)")
    tile_width = min(width, math.ceil(width / (1 + (columns - 1) * (1 - overlap))))
    tile_height = min(height, math.ceil(height / (1 + (rows - 1) * (1 - overlap))))
    x_positions = [0] if columns == 1 else [
        round(index * (width - tile_width) / (columns - 1)) for index in range(columns)
    ]
    y_positions = [0] if rows == 1 else [
        round(index * (height - tile_height) / (rows - 1)) for index in range(rows)
    ]
    return [
        (x, y, min(width, x + tile_width), min(height, y + tile_height))
        for y in y_positions
        for x in x_positions
    ]


class TiledYoloObjectDetector:
    """Runs a fixed-size YOLO model on overlapping crops and merges detections."""

    def __init__(
        self,
        detector: YoloObjectDetector,
        rows: int = 2,
        columns: int = 2,
        overlap: float = 0.20,
    ):
        if rows <= 0 or columns <= 0:
            raise ValueError("rows and columns must be positive")
        if not 0 <= overlap < 1:
            raise ValueError("overlap must be in [0, 1)")
        self.detector = detector
        self.rows = rows
        self.columns = columns
        self.overlap = overlap
        self.last_prediction_trace={}
        base = detector.descriptor
        self._descriptor = replace(
            base,
            model_id=f"{base.model_id}-tiled-{rows}x{columns}",
            preprocess_version=f"{base.preprocess_version}-tiled-{rows}x{columns}-o{overlap:.2f}",
        )

    @property
    def descriptor(self) -> ModelDescriptor:
        return self._descriptor

    def infer(self, frame: Frame) -> list[Detection]:
        image = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("frame is not a decodable JPEG image")
        height, width = image.shape[:2]
        detections: list[Detection] = []
        traces=[]
        for tile_index, (x1, y1, x2, y2) in enumerate(
            tile_windows(width, height, self.rows, self.columns, self.overlap)
        ):
            crop = image[y1:y2, x1:x2]
            ok, encoded = cv2.imencode(".jpg", crop)
            if not ok:
                raise RuntimeError("failed to encode inference tile")
            tile_frame = Frame(
                frame.camera_id,
                frame.sequence * 100 + tile_index,
                frame.captured_at,
                encoded.tobytes(),
                x2 - x1,
                y2 - y1,
                "jpeg",
            )
            tile_detections=self.detector.infer(tile_frame)
            if getattr(self.detector,'capture_prediction_trace',False) and len(traces)<16:
                traces.append({'tile_index':tile_index,'source_window_xyxy':[x1,y1,x2,y2],
                    'trace':self.detector.last_prediction_trace})
            for detection in tile_detections:
                box = detection.box
                mapped = BoundingBox(
                    (x1 + box.x1 * (x2 - x1)) / width,
                    (y1 + box.y1 * (y2 - y1)) / height,
                    (x1 + box.x2 * (x2 - x1)) / width,
                    (y1 + box.y2 * (y2 - y1)) / height,
                )
                detections.append(
                    Detection(
                        detection.class_name,
                        detection.confidence,
                        mapped,
                        detection.track_id,
                        {**(detection.metadata or {}), "tile": tile_index},
                    )
                )
        selected=self._global_nms(detections)
        self.last_prediction_trace={'schema':'bounded-tiled-prediction-trace-v1','model':{**asdict(self.descriptor),
            'weight_sha256':getattr(self.detector,'_weight_sha256',None)},'settings':{'rows':self.rows,'columns':self.columns,'overlap':self.overlap,
            'confidence':self.detector.confidence,'nms_threshold':self.detector.nms_threshold,'input_size':self.detector.input_size},
            'transform':{'kind':'tiled_letterbox','source_width':width,'source_height':height},'tiles':traces,'tile_trace_limit':16,
            'global_nms_actions':[{'class_name':d.class_name,'score':d.confidence,'box':asdict(d.box),
                'action':'kept_before_roi' if d in selected else 'global_nms_suppressed'} for d in detections],
            'post_nms':[{'class_name':d.class_name,'score':d.confidence,'box':asdict(d.box)} for d in selected]} if traces else {}
        return selected

    def _global_nms(self, detections: list[Detection]) -> list[Detection]:
        selected_detections: list[Detection] = []
        for class_name in self.detector.class_names:
            candidates = [item for item in detections if item.class_name == class_name]
            if not candidates:
                continue
            boxes = [
                [
                    item.box.x1 * 10_000,
                    item.box.y1 * 10_000,
                    (item.box.x2 - item.box.x1) * 10_000,
                    (item.box.y2 - item.box.y1) * 10_000,
                ]
                for item in candidates
            ]
            selected = cv2.dnn.NMSBoxes(
                boxes,
                [item.confidence for item in candidates],
                self.detector.confidence,
                self.detector.nms_threshold,
            )
            selected_detections.extend(
                candidates[int(index)] for index in np.asarray(selected).reshape(-1)
            )
        return selected_detections

    def close(self) -> None:
        self.detector.close()
