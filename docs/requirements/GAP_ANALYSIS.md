# Gap Analysis

## 판정 기준

- Implemented: 코드와 자동시험 존재
- Partial: 핵심 계약은 있으나 실장비/운영 시험 미완료
- Not implemented: 후속 Phase
- Unknown: 외부 입력 필요

| 영역 | 상태 | 근거/다음 작업 |
|---|---|---|
| 기존 프로그램/AI 모델 | Partial | `ai-edge-server`와 `onvision-main`, YOLOX/PPE/Object/Pose 모델 존재. CPU 제품 기준 재사용·통합 검증 필요 |
| Camera CRUD/설정 영속화 | Implemented | `CameraRegistry`, `JsonConfigStore` 및 Unit Test |
| RTSP/MJPEG 수신 | Partial | FFmpeg RTSP 및 HTTP MJPEG Adapter 구현. Camera 1 HTTP 연결 확인, 장기/부하 검증 필요 |
| ONVIF | Not implemented | 장치/SDK 선정 후 Adapter 구현 |
| 자동 재연결/장애격리 | Implemented | 카메라별 Worker와 backoff Integration Test |
| Frame queue/drop metric | Implemented | `FrameBroker`와 overflow test |
| 4채널 안정 Stream | Unknown | 카메라·접속정보·기준 H/W 필요 |
| AI Plug-in/3개 기본 Pipeline | Partial | CPU 계약/버전/호환성/Rollback, 기능별 1:N Binding과 공통 결과 공유 구현. PPE/Fall/Object 통합 및 추가 Object Model Mapping/Fusion 필요 |
| Rule/Event/Recording | Partial | Persistence/re-alarm, 추적 Pair dedup, SQLite 상태 전이, 증거 JPEG, Pre/Post MP4 구현. 보존기간/용량/실패정책 필요 |
| Web/RBAC | Partial | Live/ROI/최근 Event/증거 미디어 UI 구현. Setup/상세설정/RBAC 필요 |
| REST/MQTT/Alarm | Not implemented | Phase 4 |
| 보안/Update/Backup | Not implemented | Phase 4~5 |
| Benchmark/Pilot | Unknown | H/W·현장·정확도 목표 필요 |

## 가장 큰 위험

`onvision-main`의 현장 기능은 GPU 의존성이 있으므로 CPU 제품 Runtime으로 직접 승인할 수 없다. Phase 2 Gate 전에 각 모델의 ONNX Runtime CPU 성능, License, 전처리·Label 호환성과 채널별 CPU 예산을 검증해야 한다.
