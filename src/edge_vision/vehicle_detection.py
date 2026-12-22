"""Supplement the field person/forklift model with COCO vehicle detections."""
from dataclasses import dataclass,replace,asdict
import math
from pathlib import Path
from .person_detection import YoloXPersonDetector
from .inference_scheduler import SampleInterval

VEHICLE_CLASS_IDS={1:'bicycle',2:'car',3:'motorcycle',5:'bus',7:'truck'}
VEHICLE_CLASSES=tuple(VEHICLE_CLASS_IDS.values())


@dataclass(frozen=True)
class VehicleDetectionConfig:
    enabled: bool=False
    model_path: str='models/yolox_tiny.onnx'
    confidence: float=.25

    def __post_init__(self):
        if type(self.enabled) is not bool:raise ValueError('vehicle enabled must be boolean')
        if not isinstance(self.model_path,str) or not self.model_path.strip():raise ValueError('vehicle model_path required')
        if isinstance(self.confidence,bool) or not isinstance(self.confidence,(int,float)) or not math.isfinite(self.confidence) or not 0<self.confidence<=1:
            raise ValueError('vehicle confidence must be in (0,1]')


class YoloXVehicleDetector(YoloXPersonDetector):
    def __init__(self,model_path,confidence=.25,*,threads=None):
        super().__init__(Path(model_path),confidence=confidence,class_ids=VEHICLE_CLASS_IDS,threads=threads)
        self._descriptor=replace(self._descriptor,model_id='yolox-vehicles',task='object-detection')

    def infer(self,frame):
        import cv2
        import numpy as np
        detections=super().infer(frame)
        if not detections:return []
        # A single vehicle must not get both car and truck labels.
        boxes=[[d.box.x1,d.box.y1,d.box.x2-d.box.x1,d.box.y2-d.box.y1] for d in detections]
        keep=cv2.dnn.NMSBoxes(boxes,[d.confidence for d in detections],self.confidence,self.nms_threshold)
        return [detections[int(i)] for i in np.asarray(keep).reshape(-1)]

    def close(self):
        self._session=None


class VehicleAugmentedDetector:
    def __init__(self,base,vehicles,*,max_fps=None):
        self.interval = SampleInterval(max_fps)
        self.base=base;self.vehicles=vehicles;self.last_prediction_trace={}
        self._descriptor=replace(base.descriptor,model_id=base.descriptor.model_id+'-vehicles',
            version=base.descriptor.version+'+'+vehicles.descriptor.version,
            labels=tuple(dict.fromkeys((*base.descriptor.labels,*vehicles.descriptor.labels))))

    @property
    def descriptor(self):return self._descriptor

    def infer(self,frame):
        base=self.base.infer(frame)
        # Keep base classes authoritative (e.g. a custom base already handles trucks).
        sampled = self.interval.due(frame)
        vehicle=[d for d in self.vehicles.infer(frame) if d.class_name not in self.base.descriptor.labels] if sampled else []
        trace=getattr(self.base,'last_prediction_trace',{})
        self.last_prediction_trace={**trace,'supplemental_vehicles':{
            'model':asdict(self.vehicles.descriptor),'sampled':sampled,'post_nms':[asdict(d) for d in vehicle]}} if trace else {}
        return [*base,*vehicle]
