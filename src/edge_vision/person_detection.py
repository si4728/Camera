from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, replace, asdict, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np
import onnxruntime as ort

from .domain import Frame
from .field_capture import frame_for_ai
from .inference import BoundingBox, Detection, ModelDescriptor, PolygonRoi, filter_by_rois
from .roi_config import JsonRoiStore, MemoryRoiStore
from .tracking import IoUTracker
from .events import RuleDefinition, RuleEngine, SqliteEventStore
from .evidence import EventEvidenceStore
from .clips import EventClipRecorder
from .risk import ForkliftPersonRiskEvaluator
from .stream import FrameBroker


@dataclass(frozen=True, slots=True)
class DetectionSnapshot:
    camera_id: str
    frame_sequence: int
    detections: tuple[Detection, ...]
    inference_ms: float
    model_id: str
    model_version: str
    processing_width: int = 0
    processing_height: int = 0
    source_captured_at: datetime | None = None
    updated_monotonic: float = field(default_factory=time.monotonic)
    preview_jpeg: bytes | None = field(default=None,repr=False)

    def to_dict(self) -> dict[str, object]:
        return {
            "camera_id": self.camera_id,
            "frame_sequence": self.frame_sequence,
            "inference_ms": round(self.inference_ms, 2),
            "model_id": self.model_id,
            "model_version": self.model_version,
            "processing_width": self.processing_width,
            "processing_height": self.processing_height,
            "detections": [
                {
                    "class_name": item.class_name,
                    "confidence": round(item.confidence, 4),
                    "track_id": item.track_id,
                    "box": {
                        "x1": item.box.x1, "y1": item.box.y1,
                        "x2": item.box.x2, "y2": item.box.y2,
                    },
                }
                for item in self.detections
            ],
        }


class DetectionResultStore:
    def __init__(self):
        self._values: dict[str, DetectionSnapshot] = {}
        self._lock = threading.RLock()

    def put(self, snapshot: DetectionSnapshot) -> None:
        with self._lock:
            self._values[snapshot.camera_id] = snapshot

    def discard(self,camera_id):
        with self._lock:self._values.pop(camera_id,None)

    def get(self, camera_id: str) -> DetectionSnapshot | None:
        with self._lock:
            return self._values.get(camera_id)


class PersonDetector(Protocol):
    @property
    def descriptor(self) -> ModelDescriptor: ...
    def infer(self, frame: Frame) -> list[Detection]: ...


class YoloXPersonDetector:
    """YOLOX Tiny COCO person detector using ONNX Runtime on CPU."""

    def __init__(
        self,
        model_path: Path,
        confidence: float = 0.4,
        nms_threshold: float = 0.45,
        input_size: int = 416,
        class_ids: dict[int,str] | None = None,
        threads: int | None = None,
    ):
        if not model_path.exists():
            raise FileNotFoundError(model_path)
        if not 0 < confidence <= 1 or not 0 < nms_threshold <= 1:
            raise ValueError("confidence and NMS threshold must be in 0..1")
        self.class_ids=dict(class_ids) if class_ids is not None else {0:"person"}
        if not self.class_ids or any(type(k) is not int or not 0<=k<80 or not isinstance(v,str) or not v for k,v in self.class_ids.items()):
            raise ValueError("valid COCO class IDs and labels required")
        self.model_path = model_path
        self.confidence = confidence
        self.nms_threshold = nms_threshold
        self.input_size = input_size
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads or max(1, min(4, (os_cpu_count() or 2) // 2))
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self._input_name = self._session.get_inputs()[0].name
        self._lock = threading.Lock()
        self._descriptor = ModelDescriptor(
            model_id="yolox-person",
            version="tiny-0.1.1rc0",
            runtime=f"onnxruntime-{ort.__version__}",
            task="person-detection",
            input_width=input_size,
            input_height=input_size,
            preprocess_version="yolox-v1",
            labels=tuple(self.class_ids.values()),
        )
        self._grids, self._strides = self._make_grids(input_size)

    @property
    def descriptor(self) -> ModelDescriptor:
        return self._descriptor

    def infer(self, frame: Frame) -> list[Detection]:
        image = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("frame is not a decodable JPEG image")
        original_height, original_width = image.shape[:2]
        ratio = min(self.input_size / original_height, self.input_size / original_width)
        resized = cv2.resize(
            image,
            (int(original_width * ratio), int(original_height * ratio)),
            interpolation=cv2.INTER_LINEAR,
        )
        padded = np.full((self.input_size, self.input_size, 3), 114, dtype=np.uint8)
        padded[: resized.shape[0], : resized.shape[1]] = resized
        tensor = np.ascontiguousarray(padded.transpose(2, 0, 1), dtype=np.float32)[None, ...]
        with self._lock:
            output = self._session.run(None, {self._input_name: tensor})[0][0]
        predictions = output.copy()
        predictions[:, :2] = (predictions[:, :2] + self._grids) * self._strides
        predictions[:, 2:4] = np.exp(predictions[:, 2:4]) * self._strides
        detections: list[Detection] = []
        for class_id,class_name in self.class_ids.items():
            scores=predictions[:,4]*predictions[:,5+class_id]
            keep=scores>=self.confidence
            if not np.any(keep):continue
            boxes=predictions[keep,:4];selected_scores=scores[keep]
            boxes_xyxy=np.column_stack((boxes[:,0]-boxes[:,2]/2,boxes[:,1]-boxes[:,3]/2,
                boxes[:,0]+boxes[:,2]/2,boxes[:,1]+boxes[:,3]/2))/ratio
            boxes_xywh=np.column_stack((boxes_xyxy[:,:2],boxes_xyxy[:,2:]-boxes_xyxy[:,:2]))
            indices=cv2.dnn.NMSBoxes(boxes_xywh.tolist(),selected_scores.tolist(),self.confidence,self.nms_threshold)
            for index in np.asarray(indices).reshape(-1):
                x1,y1,x2,y2=boxes_xyxy[int(index)]
                x1,x2=np.clip([x1/original_width,x2/original_width],0,1)
                y1,y2=np.clip([y1/original_height,y2/original_height],0,1)
                if x2<=x1 or y2<=y1:continue
                detections.append(Detection(class_name,float(selected_scores[int(index)]),BoundingBox(float(x1),float(y1),float(x2),float(y2))))
        return detections

    @staticmethod
    def _make_grids(input_size: int) -> tuple[np.ndarray, np.ndarray]:
        grids, strides = [], []
        for stride in (8, 16, 32):
            height = width = input_size // stride
            yv, xv = np.meshgrid(np.arange(height), np.arange(width), indexing="ij")
            grids.append(np.stack((xv, yv), axis=2).reshape(-1, 2))
            strides.append(np.full((height * width, 1), stride))
        return np.concatenate(grids).astype(np.float32), np.concatenate(strides).astype(np.float32)


def os_cpu_count() -> int | None:
    import os
    return os.cpu_count()


class PersonDetectionWorker:
    def __init__(
        self,
        camera_id: str,
        broker: FrameBroker,
        detector: PersonDetector,
        results: DetectionResultStore,
        roi_store: JsonRoiStore | MemoryRoiStore,
        ai_fps: float = 5.0,
        tracker: IoUTracker | None = None,
        risk_evaluator: ForkliftPersonRiskEvaluator | None = None,
        rule_engine: RuleEngine | None = None,
        risk_rule: RuleDefinition | None = None,
        event_store: SqliteEventStore | None = None,
        evidence_store: EventEvidenceStore | None = None,
        clip_recorder: EventClipRecorder | None = None,
        safety_processor=None,
        judgment_processor=None,
        ai_frame_width: int = 1280,
        ai_frame_height: int = 720,
    ):
        if safety_processor is not None and judgment_processor is not None:
            raise ValueError("use one judgment mode per worker to avoid duplicate safety inference")
        self.camera_id = camera_id
        self.broker = broker
        self.detector = detector
        self.results = results
        self.roi_store = roi_store
        self.period = 1.0 / ai_fps
        self.tracker = tracker or IoUTracker(camera_id)
        self.risk_evaluator = risk_evaluator
        self.rule_engine = rule_engine
        self.risk_rule = risk_rule
        self.event_store = event_store
        self.evidence_store = evidence_store
        self.clip_recorder = clip_recorder
        self.safety_processor = safety_processor
        self.judgment_processor = judgment_processor
        if ai_frame_width <= 0 or ai_frame_height <= 0 or ai_frame_width * 9 != ai_frame_height * 16:
            raise ValueError("AI frame dimensions must be a positive 16:9 size")
        self.ai_frame_width = ai_frame_width
        self.ai_frame_height = ai_frame_height
        self.last_safety_error: str | None = None
        self.last_judgment_error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"person-{self.camera_id}", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def stop(self, timeout: float = 5.0) -> None:
        self.request_stop()
        if self._thread:
            self._thread.join(timeout)
            if self._thread.is_alive():
                raise TimeoutError("person detection worker did not stop")
        if self.clip_recorder is not None:
            self.clip_recorder.flush()

    def _run(self) -> None:
        next_allowed = 0.0
        while not self._stop.is_set():
            try:
                frame = self.broker.take(timeout=0.2)
            except queue.Empty:
                continue
            if self._stop.is_set():
                break
            now = time.monotonic()
            if now < next_allowed:
                continue
            started = time.perf_counter()
            try:
                if self.judgment_processor is not None and frame.camera_id!=self.camera_id:
                    raise ValueError("video frame belongs to a different camera")
                # FFmpeg emits RGB24 while detector/evidence/clip adapters consume
                source_frame=frame
                # JPEG. Normalize once for this AI frame and preserve source IDs.
                frame = frame_for_ai(frame, self.ai_frame_width, self.ai_frame_height)
                if self.clip_recorder is not None:
                    self.clip_recorder.observe(frame)
                detections = self.detector.infer(frame)
                object_trace=getattr(self.detector,'last_prediction_trace',{})
                detections = self.tracker.update(detections)
                before_roi=list(detections)
                configured = self.roi_store.get(self.camera_id)
                if configured:
                    rois = [PolygonRoi(roi.roi_id, roi.points, roi.excluded) for roi in configured]
                    detections = filter_by_rois(detections, rois)
                    if self.judgment_processor is not None:
                        detections=[replace(d,metadata={**(d.metadata or {}),"roi_ids":[r.roi_id for r in rois
                                    if not r.excluded and r.contains(d.box.center)]}) for d in detections]
                if self.safety_processor is not None:
                    try:
                        self.safety_processor.process(frame, detections)
                        self.last_safety_error = self.safety_processor.last_error
                    except Exception as exc:
                        # Safety failures remain observable and do not stop other features.
                        self.last_safety_error = type(exc).__name__
                if self.judgment_processor is not None:
                    try:
                        trace={**object_trace,'source':{'camera_id':source_frame.camera_id,'codec':source_frame.codec,
                            'width':source_frame.width,'height':source_frame.height,'inference_codec':frame.codec},
                            'roi_filter':{'configured_rois':[{'roi_id':r.roi_id,'points':r.points,'excluded':r.excluded} for r in rois] if configured else [],
                              'actions':[{'track_id':d.track_id,'class_name':d.class_name,'score':d.confidence,'box':asdict(d.box),
                                'action':'kept' if d in detections else 'excluded_by_roi'} for d in before_roi]}}
                        self.judgment_processor.process(frame,detections,source_frame=source_frame,prediction_trace=trace)
                        self.last_judgment_error = None
                    except Exception as exc:
                        self.last_judgment_error = type(exc).__name__
                if self.risk_evaluator is not None:
                    risks = self.risk_evaluator.evaluate(detections)
                    detections = [*detections, *risks]
                    if self.rule_engine and self.risk_rule and self.event_store:
                        events = self.rule_engine.evaluate(
                            self.camera_id,
                            "camera",
                            self.risk_rule,
                            risks,
                            frame.captured_at,
                        )
                        for event in events:
                            if self.evidence_store is not None:
                                try:
                                    event = self.evidence_store.save(event, frame, detections)
                                except (OSError, RuntimeError, ValueError):
                                    pass
                            if self.clip_recorder is not None:
                                try:
                                    event = self.clip_recorder.start(event)
                                except (OSError, RuntimeError, ValueError):
                                    pass
                            self.event_store.add(event)
                elapsed = (time.perf_counter() - started) * 1000
                descriptor = self.detector.descriptor
                self.results.put(DetectionSnapshot(
                    self.camera_id, frame.sequence, tuple(detections), elapsed,
                    descriptor.model_id, descriptor.version, frame.width, frame.height,
                    source_captured_at=frame.captured_at,preview_jpeg=frame.payload,
                ))
            except Exception as exc:
                self.results.discard(self.camera_id)
                # Stream health must not be affected by an individual inference failure.
                if self.judgment_processor is not None:
                    self.judgment_processor.reset_camera(self.camera_id)
                    self.last_judgment_error = type(exc).__name__
            next_allowed = now + self.period
