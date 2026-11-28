# Model Card: YOLOX Person Baseline

상태: Platform Integration Baseline / 제품 승인 전

## 목적

HTTP/RTSP 영상에서 COCO `person` class를 검출하여 Person/Object 공통 Pipeline, ROI 필터 및 Web Overlay를 검증한다.

## Package

- Model ID: `yolox-person`
- Version: `tiny-0.1.1rc0`
- Model: YOLOX Tiny ONNX
- Input: BGR JPEG decode → 416×416 letterbox, padding 114
- Runtime: ONNX Runtime CPU Execution Provider
- Confidence 기본값: 0.40
- NMS IoU: 0.45
- SHA-256: `427CC366D34E27FF7A03E2899B5E3671425C262EA2291F88BB942BC1CC70B0F7`
- License: Apache-2.0 upstream

## 현재 검증

- Windows/Python 3.14 모델 load/inference 통과
- Camera 1 2560×1440 MJPEG 실영상 추론 통과
- 관찰 추론시간: 46.7 ms/frame (단일 표본, Benchmark 수치 아님)
- ROI 포함/제외 필터와 Web Bounding Box Schema 통과

## 제한 및 금지 용도

- 공개 COCO 범용 모델로 현장 안전판정용 정확도 승인을 받지 않았다.
- PPE, 쓰러짐, 작업구역 침입을 이 모델 결과만으로 확정하지 않는다.
- 주야간·가림·원거리·역광·열화상 조건 성능은 미검증이다.
- M1 정확도/오탐 목표와 독립 검증 데이터 평가 전 제품 모델로 표시하지 않는다.

