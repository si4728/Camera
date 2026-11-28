# Model Card: Field Object Detector

상태: 개발 통합 완료 / 제품 승인 전

## 목적

HTTP/RTSP 영상에서 `forklift`, `person`을 한 번의 CPU 추론으로 검출하여 ROI-OBJECT와 향후 침입·충돌위험 Rule에 공통 결과를 제공한다.

## Package

- Model ID: `field-object-detector`
- Version: `person-forklift-combined-v1`
- File: `models/person_forklift_combined.onnx`
- SHA-256: `4D2A85992E662CE41B1369C6B620EC8735EB09E3D4A47E2A885AD40FB7EFFA30`
- Runtime: ONNX Runtime CPU Execution Provider
- Input: 고정 320×320 Letterbox, RGB, float32, 0~1 정규화
- Output: `xywh + class confidence`, Class 순서 `forklift,person`

## 현재 검증

- CPU Execution Provider Session 생성 통과
- 빈 JPEG End-to-End 추론 및 무검출 결과 통과
- ROI 필터와 Class별 Dashboard Overlay 연결
- 자동시험에서 Model Class/Device 계약 검증
- External test 667장: person Precision 0.903, Recall 0.898 (`confidence=0.25`, `IoU=0.50`)
- OpenCV BGR 입력을 RGB로 변환하는 전처리 회귀시험 추가

## 출시 전 필수 검증

- 학습 데이터 출처와 사용권한
- 실제 지게차·사람 데이터의 Class별 Precision/Recall/F1
- 최소 검출 크기, 거리, 주·야간, 가림 및 역광 조건
- 일반 차량·건설장비·적재물에 대한 Hard Negative
- 4/8채널 CPU 처리율과 지연
- Confidence 및 NMS 기준 승인
- Tracking과 충돌위험 Rule End-to-End 검증
