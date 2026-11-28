"""Read-only model smoke audit, with new output directories and no camera access."""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np

from edge_vision.domain import Frame, utc_now
from edge_vision.safety_models import CpuPpeDetector, CpuPoseDetector


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    records = []
    for filename, factory in (("ppe.onnx", CpuPpeDetector), ("yolo26n-pose.onnx", CpuPoseDetector)):
        path = args.models / filename
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        model = factory(path, confidence=.6, **({"nms_threshold": .45} if factory is CpuPpeDetector else {}))
        samples = []
        for index, (height, width) in enumerate(((360,640),(640,360),(640,640))):
            image = np.zeros((height,width,3), dtype=np.uint8)
            frame = Frame("offline-fixture", index, utc_now(), image.tobytes(), width,height,"rgb24")
            detections = model.infer(frame)
            samples.append({"height":height,"width":width,"detections":len(detections)})
        after = hashlib.sha256(path.read_bytes()).hexdigest()
        if before != after:
            raise RuntimeError("model changed during audit")
        records.append({"file":filename,"sha256":before,"descriptor":asdict(model.descriptor),
                        "metadata":model._session.get_modelmeta().custom_metadata_map,
                        "providers":model._session.get_providers(),
                        "inputs":[{"name":v.name,"shape":v.shape,"type":v.type} for v in model._session.get_inputs()],
                        "outputs":[{"name":v.name,"shape":v.shape,"type":v.type} for v in model._session.get_outputs()],
                        "samples":samples})
        model.close()
    (args.output/"audit.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"PASS: {len(records)} CPU models, 3 synthetic RGB fixtures each; {args.output}")


if __name__ == "__main__":
    main()
