# General vehicle detection

The local configuration enables an additional vehicle detector:

```json
"vehicle_detection": {
  "enabled": true,
  "model_path": "models/yolox_tiny.onnx",
  "confidence": 0.25
}
```

Model paths are relative to the project root. Existing configurations without the
section keep vehicle detection disabled. The installed config enables it globally.
The existing field model remains responsible for person/forklift. A shared CPU
YOLOX Tiny session adds car, truck, bus, motorcycle, and bicycle. Class IDs follow
https://github.com/Megvii-BaseDetection/YOLOX/blob/main/yolox/data/datasets/coco_classes.py
No additional model download is required when models/yolox_tiny.onnx is present.

Vehicle boxes pass through tracking, ROI filtering, the camera-specific display
threshold, synchronized previews, and detection image storage. A class-agnostic
vehicle NMS prevents duplicate car/truck labels on the same object. Custom base
model classes remain authoritative. Existing event and collision rules are kept.
Model confidence is a candidate filter; camera display confidence still applies.

Restart the server to apply the configuration. The additional inference uses CPU;
sustained six-camera throughput must be measured on the deployment machine.

Verification uses the official YOLOX assets/dog.jpg image (contains a vehicle and
bicycle), plus blank-image inference, synthetic class decoding, and runtime tests
for shared sessions and preserved person/forklift output. These are integration
checks, not a field accuracy assessment.
