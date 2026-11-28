# Product Requirements

정본 기준: `AI_Edge_Vision_Server_4CH_Development_Plan_v3.md` Draft v3.0. 기존 v2.3은 이력 보존용이다.

## 1차 제품 — 최대 4채널

최대 4개 CCTV의 RTSP 또는 HTTP/HTTPS MJPEG 영상을 Edge CPU로 분석하여 Detection을 Rule 기반 Event로 변환하고 Snapshot/Clip, Web UI, REST, MQTT 및 Alarm으로 제공한다. 기준 부하는 4×1080p H.264 입력과 채널당 AI 5FPS다. GPU/NPU와 8/16채널은 후속 SKU 승인 전 필수 Runtime·범위로 사용하지 않는다.

## 기능 요구사항 추적

| ID | 요구사항 | 우선도 | 단계 |
|---|---|---:|---|
| CAM-01 | Camera CRUD/비활성, Generic RTSP | P0 | 1 |
| CAM-01A | RTSP와 HTTP/HTTPS MJPEG URL Scheme 자동 수용 | P0 | 1 |
| CAM-02 | ONVIF Discovery/Profile | P0 | 1 |
| STR-01 | 독립 Stream Worker, Timeout, 재연결 | P0 | 1 |
| STR-02 | bounded queue, drop policy, FPS metric | P0 | 1 |
| AI-PLAT-01 | Versioned model plug-in/package/rollback | P0 | 2 |
| AI-PLAT-02 | 기능별 역할 기반 1:N Model Binding과 동일 Model 추론결과 공유 | P0 | 2 |
| AI-PLAT-03 | 추가 Object Model의 CPU 호환성·Label/Class Mapping·출력 Schema 검증 | P0 | 2 |
| AI-01 | ROI-PERSON-PPE pipeline | P0 | 2 |
| AI-02 | 작업자 쓰러짐 pipeline | P0 | 2 |
| AI-03 | 복수 객체탐지 Model 연결이 가능한 ROI-OBJECT pipeline | P0 | 2 |
| EVT-01 | Rule, persistence, deduplication, re-alarm | P0 | 2~3 |
| EVT-02 | Event DB, 상태/검색/이력 | P0 | 3 |
| MED-01 | Snapshot 및 Pre/Post Clip | P0 | 3 |
| WEB-01 | Setup, Dashboard, Live/Event/설정/상태 | P0 | 3 |
| SEC-01 | 최초 관리자 설정, HTTPS, RBAC, Secret, Audit | P0 | 3~4 |
| EXT-01 | Versioned REST, MQTT, Alarm | P0 | 4 |
| REL-01 | Health, watchdog, auto recovery, degraded mode | P0 | 1~5 |
| OPS-01 | Backup/Restore, diagnostics, signed update/rollback | P0 | 5 |

## 비기능 기준

상세 NFR과 수용 수치는 4채널 v3 계획서를 정본으로 하며 M1에서 최종 승인한다. 코드의 자동시험은 가능한 항목을 Gate ID와 연결한다.
