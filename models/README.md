# Model Assets

## YOLOX Tiny ONNX

- File: `yolox_tiny.onnx`
- Source: official Megvii YOLOX 0.1.1rc0 release
- Task: COCO object detection; person adapter enables class 0 (`person`); the optional vehicle adapter enables `bicycle`, `car`, `motorcycle`, `bus`, and `truck`
- Input: 416×416
- Runtime: ONNX Runtime CPU Execution Provider
- SHA-256: `427CC366D34E27FF7A03E2899B5E3671425C262EA2291F88BB942BC1CC70B0F7`
- Upstream license: Apache-2.0

This public model is for platform integration and baseline evaluation. It is not an approved product model until field validation and the AI release gate are complete.

## Legacy Field Object Detector ONNX

- File: `intrusion_collision.onnx`
- Classes: `forklift`, `person`, `truck`
- Input: dynamic shape, 640 기준 Letterbox
- Runtime: ONNX Runtime CPU Execution Provider
- SHA-256: `EDC87FCC9EEAEF5B9E5EC1B8E8C4EDB89C98F0FC768FCEE35981A25750519694`
- Origin: 기존 `onvision-main` 현장 객체/충돌 감지 자산
- License/학습 데이터/정확도: M1 및 Model Gate에서 확인 필요

이 모델은 호환성 확인을 위한 이전 자산이며 Local Dashboard의 기본 모델이 아니다.

## Person + Forklift Combined ONNX

- File: `person_forklift_combined.onnx`
- Classes: `forklift`, `person`
- Input: fixed 320×320 letterbox, RGB
- Runtime: ONNX Runtime CPU Execution Provider
- SHA-256: `4D2A85992E662CE41B1369C6B620EC8735EB09E3D4A47E2A885AD40FB7EFFA30`
- External test: person Precision 0.903, Recall 0.898 at confidence 0.25 and IoU 0.50
- Known limitation: 320 입력 환산 높이 16px 미만 person의 실패율이 높으므로 640 재학습 또는 ROI/tiled inference 검토 필요

현재 Local Dashboard의 기본 Object Model이다. OpenCV 입력은 BGR에서 RGB로 변환한 뒤 추론한다.

## CPU Model Package Contract

제품 Model은 `ModelDescriptor.device="cpu"`를 선언해야 하며 GPU/NPU 전용 Package는 기본 Registry에 등록할 수 없다. Package는 Model ID와 Version 외에 Task, 입력크기, 전처리 버전, Label 목록 및 출력 Schema를 제공해야 한다.

기능은 Model 파일과 1:1로 고정하지 않는다. `ModelBinding`의 역할 이름으로 여러 Model을 연결한다.

```python
ppe = FeatureDefinition(
    "ppe",
    (
        ModelBinding("person_detector", "person-object"),
        ModelBinding("ppe_detector", "ppe"),
    ),
)

objects = FeatureDefinition(
    "object",
    (
        ModelBinding("base_objects", "person-object"),
        ModelBinding("site_objects", "site-object-model"),
    ),
)
```

추가 객체탐지 Model은 활성 Model로 Registry에 등록한 뒤 ROI-OBJECT의 새 역할로 연결한다. Scheduler는 같은 Frame에서 동일 Model ID를 한 번만 실행하고 여러 기능에 결과를 공유한다. 실제 운영 연결 전에는 Class Mapping, 중복 Class Fusion/NMS 정책과 Model Gate를 승인해야 한다.

General vehicle detection configuration and validation: `docs/VEHICLE_DETECTION.md`.
