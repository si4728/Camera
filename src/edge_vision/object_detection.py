from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from .domain import Frame
from .inference import BoundingBox, Detection, ModelDescriptor


DEFAULT_OBJECT_CLASSES = ("forklift", "person")


class YoloObjectDetector:
    """CPU ONNX detector for the field forklift/person/truck model."""

    def __init__(
        self,
        model_path: Path,
        class_names: tuple[str, ...] = DEFAULT_OBJECT_CLASSES,
        confidence: float = 0.25,
        nms_threshold: float = 0.45,
        input_size: int = 320,
        color_order: str = "rgb",
        capture_prediction_trace: bool = False,
        threads: int = 4,
    ):
        if not model_path.exists():
            raise FileNotFoundError(model_path)
        if not class_names:
            raise ValueError("at least one object class is required")
        if not 0 < confidence <= 1 or not 0 < nms_threshold <= 1:
            raise ValueError("confidence and NMS threshold must be in 0..1")
        if color_order not in {"rgb", "bgr"}:
            raise ValueError("color_order must be 'rgb' or 'bgr'")

        self.model_path = model_path
        self.class_names = class_names
        self.confidence = confidence
        self.nms_threshold = nms_threshold
        self.input_size = input_size
        self.color_order = color_order
        self.capture_prediction_trace=capture_prediction_trace;self.last_prediction_trace={}

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(
            str(model_path), sess_options=options, providers=["CPUExecutionProvider"]
        )
        input_info=self._session.get_inputs()[0]
        shape=input_info.shape
        if len(shape)!=4 or any(isinstance(size,int) and size!=input_size for size in shape[-2:]):
            self._session=None
            raise ValueError("configured input size does not match the ONNX spatial input shape")
        self._input_name = input_info.name
        self._output_name = self._session.get_outputs()[0].name
        self._lock = threading.Lock()
        self._descriptor = ModelDescriptor(
            model_id="field-object-detector",
            version="person-forklift-combined-v1",
            runtime=f"onnxruntime-{ort.__version__}",
            task="object-detection",
            input_width=input_size,
            input_height=input_size,
            preprocess_version=f"yolo-letterbox-{color_order}-v2",
            labels=class_names,
            device="cpu",
        )

    @property
    def descriptor(self) -> ModelDescriptor:
        return self._descriptor

    def close(self) -> None:
        self._session = None

    def infer(self, frame: Frame) -> list[Detection]:
        image = cv2.imdecode(np.frombuffer(frame.payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("frame is not a decodable JPEG image")

        tensor, ratio, pad_x, pad_y = self._preprocess(image)
        with self._lock:
            raw = self._session.run([self._output_name], {self._input_name: tensor})[0]
        predictions = self._prediction_rows(raw)
        detections=self._postprocess(predictions, image.shape[:2], ratio, pad_x, pad_y)
        self.last_prediction_trace=self._trace(predictions,detections,image.shape[:2],ratio,pad_x,pad_y) if self.capture_prediction_trace else {}
        return detections

    def _trace(self,rows,detections,shape,ratio,pad_x,pad_y):
        from dataclasses import asdict
        import hashlib
        if not hasattr(self,'_weight_sha256'):self._weight_sha256=hashlib.sha256(self.model_path.read_bytes()).hexdigest()
        scores=rows[:,4:];classes=np.argmax(scores,axis=1);best=scores[np.arange(len(rows)),classes]
        selected=np.flatnonzero(best>=min(self.confidence,.05));selected=sorted(selected,key=lambda i:float(best[i]),reverse=True)[:200]
        height,width=shape;values=[]
        for index in selected:
            x,y,w,h=map(float,rows[index,:4]);score=float(best[index]);label=self.class_names[int(classes[index])]
            box=BoundingBox(float(np.clip((x-w/2-pad_x)/ratio/width,0,1)),float(np.clip((y-h/2-pad_y)/ratio/height,0,1)),
                float(np.clip((x+w/2-pad_x)/ratio/width,0,1)),float(np.clip((y+h/2-pad_y)/ratio/height,0,1)))
            kept=any(d.class_name==label and abs(d.confidence-score)<1e-5 and all(abs(getattr(d.box,k)-getattr(box,k))<1e-5 for k in ('x1','y1','x2','y2')) for d in detections)
            values.append({'row_index':int(index),'class_name':label,'score':score,'box':asdict(box),
              'action':'kept_before_roi' if kept else 'below_confidence' if score<self.confidence else 'nms_or_invalid_box'})
        return {'schema':'bounded-prediction-trace-v1','model':{**asdict(self.descriptor),'weight_sha256':self._weight_sha256},
            'settings':{'confidence':self.confidence,'nms_threshold':self.nms_threshold,'nms_scope':'per_class','input_size':self.input_size,'color_order':self.color_order},
            'transform':{'kind':'letterbox','source_width':width,'source_height':height,'ratio':ratio,'pad_x':pad_x,'pad_y':pad_y,'coordinate_space':'normalized_source_xyxy'},
            'pre_nms_candidates':values,'candidate_limit':200,'candidate_score_floor':min(self.confidence,.05),'total_raw_rows':len(rows),
            'untraced_rows':len(rows)-len(values),'post_nms':[{'class_name':d.class_name,'score':d.confidence,'box':asdict(d.box)} for d in detections]}

    def _preprocess(self, image: np.ndarray) -> tuple[np.ndarray, float, int, int]:
        height, width = image.shape[:2]
        ratio = min(self.input_size / height, self.input_size / width)
        resized_width = round(width * ratio)
        resized_height = round(height * ratio)
        # Exported ONNX models commonly have a fixed square input. Padding only
        # to the next stride boundary can produce shapes such as 320x256 and is
        # rejected by those models, so always letterbox to the configured size.
        pad_width = self.input_size - resized_width
        pad_height = self.input_size - resized_height
        left = round(pad_width / 2 - 0.1)
        right = round(pad_width / 2 + 0.1)
        top = round(pad_height / 2 - 0.1)
        bottom = round(pad_height / 2 + 0.1)

        resized = cv2.resize(image, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR)
        if self.color_order == "rgb":
            resized = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        letterboxed = cv2.copyMakeBorder(
            resized,
            top,
            bottom,
            left,
            right,
            cv2.BORDER_CONSTANT,
            value=(114, 114, 114),
        )
        tensor = np.ascontiguousarray(
            letterboxed.transpose(2, 0, 1)[None, ...], dtype=np.float32
        )
        tensor /= 255.0
        return tensor, ratio, left, top

    def _prediction_rows(self, raw: np.ndarray) -> np.ndarray:
        expected_channels = 4 + len(self.class_names)
        if raw.ndim != 3 or raw.shape[0] != 1:
            raise ValueError(f"unsupported object model output shape: {raw.shape}")
        if raw.shape[1] == expected_channels:
            return raw[0].T
        if raw.shape[2] == expected_channels:
            return raw[0]
        raise ValueError(
            f"object model output has {raw.shape} but {expected_channels} channels are required"
        )

    def _postprocess(
        self,
        rows: np.ndarray,
        image_shape: tuple[int, int],
        ratio: float,
        pad_x: int,
        pad_y: int,
    ) -> list[Detection]:
        height, width = image_shape
        class_scores = rows[:, 4:]
        class_ids = np.argmax(class_scores, axis=1)
        scores = class_scores[np.arange(len(rows)), class_ids]
        keep = scores >= self.confidence
        if not np.any(keep):
            return []

        boxes = rows[keep, :4].copy()
        scores = scores[keep]
        class_ids = class_ids[keep]
        boxes_xyxy = np.empty_like(boxes)
        boxes_xyxy[:, 0] = boxes[:, 0] - boxes[:, 2] / 2
        boxes_xyxy[:, 1] = boxes[:, 1] - boxes[:, 3] / 2
        boxes_xyxy[:, 2] = boxes[:, 0] + boxes[:, 2] / 2
        boxes_xyxy[:, 3] = boxes[:, 1] + boxes[:, 3] / 2
        boxes_xyxy[:, [0, 2]] = (boxes_xyxy[:, [0, 2]] - pad_x) / ratio
        boxes_xyxy[:, [1, 3]] = (boxes_xyxy[:, [1, 3]] - pad_y) / ratio
        boxes_xyxy[:, [0, 2]] = boxes_xyxy[:, [0, 2]].clip(0, width)
        boxes_xyxy[:, [1, 3]] = boxes_xyxy[:, [1, 3]].clip(0, height)

        detections: list[Detection] = []
        for class_id, class_name in enumerate(self.class_names):
            class_indexes = np.flatnonzero(class_ids == class_id)
            if not len(class_indexes):
                continue
            class_boxes = boxes_xyxy[class_indexes]
            xywh = np.column_stack(
                (
                    class_boxes[:, 0],
                    class_boxes[:, 1],
                    class_boxes[:, 2] - class_boxes[:, 0],
                    class_boxes[:, 3] - class_boxes[:, 1],
                )
            )
            selected = cv2.dnn.NMSBoxes(
                xywh.tolist(),
                scores[class_indexes].tolist(),
                self.confidence,
                self.nms_threshold,
            )
            for relative_index in np.asarray(selected).reshape(-1):
                index = class_indexes[int(relative_index)]
                x1, y1, x2, y2 = boxes_xyxy[index]
                if x2 <= x1 or y2 <= y1:
                    continue
                detections.append(
                    Detection(
                        class_name,
                        float(scores[index]),
                        BoundingBox(
                            float(x1 / width),
                            float(y1 / height),
                            float(x2 / width),
                            float(y2 / height),
                        ),
                    )
                )
        return detections
