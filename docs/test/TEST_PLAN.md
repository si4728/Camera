# Test Plan

## 자동시험 현황

| 대상 | 검증 내용 | 연계 기준 |
|---|---|---|
| Camera config | CRUD 영속화, 입력검증, URL 비밀정보 마스킹 | CAM-01 |
| Frame Broker | bounded queue, oldest-frame drop | STR-02 |
| Backoff | 지수 증가와 최대값 | STR-01, NFR-R01 |
| Stream Worker | 장애 후 재연결, 비활성 카메라, 종료 | STR-01 |
| HTTP MJPEG | Basic 인증, multipart JPEG 추출, 크기 판독 | CAM-01/STR-01 |
| Local Web | Health/Camera API, 자격정보 마스킹, Snapshot, Dashboard | WEB-01 |
| ROI Web | Canvas Polygon 편집, 포함/제외, API 검증, 원자적 JSON 영속화 | W09/WEB-01 |
| Object Detection | Forklift/Person/Truck ONNX CPU load/infer, ROI 필터, Class별 Web Overlay | W07/W09-3 |
| Supervisor | 카메라별 격리와 동적 제거 | W03 |
| Model Registry | Version 활성화, 호환성 차단, Rollback | W07/W08 |
| ROI | 포함/제외 Polygon | W09 |
| Multi-model binding | 기능별 복수 Model 역할 연결과 Task/Label 호환성 거부 | W09-4 |
| Shared inference | AI-01/02/03에서 동일 Frame·Model ID 공통 검출 1회 실행 | W09-5 |
| Rule Engine | confidence, persistence, re-alarm, 상태 reset | W10 |
| Event DB | 저장/검색/상태 전이/Schema | W11 |
| Risk Event E2E | Person/Forklift Tracking, 근접 Rule, persistence/re-alarm, SQLite 저장 | EVT-01/EVT-02 |
| Event Media | Bounding Box 증거 JPEG, Pre/Post MP4, Event API 조회 | MED-01 |

## 실행

```powershell
python -m unittest discover -s tests -v
python -m compileall -q src tests
python -m edge_vision --demo --seconds 1
```

## 장비 필요 시험

아래 항목은 자동시험 통과와 별개이며 실제 장비 없이 Pass 처리하지 않는다.

- 제조사/모델/Firmware별 ONVIF 및 RTSP TCP/UDP
- H.264 Profile, 해상도, FPS, Main/Sub Stream
- 네트워크 단절 후 p95 30초 내 재개
- 기준 H/W 4/8채널 CPU/RAM/지연/Drop
- 72시간/7일 연속 운전, Disk Full, 전원복구
- 실제 AI 모델별 정확도/오탐/Hard Negative

실카메라 결과는 [CAMERA_COMPATIBILITY_MATRIX.md](CAMERA_COMPATIBILITY_MATRIX.md)에 기록한다.
