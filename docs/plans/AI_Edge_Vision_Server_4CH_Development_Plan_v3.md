# AI Edge Vision Server 4채널 제품 개발 범위 및 실행 계획서

## 문서 정보

| 항목 | 내용 |
|---|---|
| 문서 목적 | 현재 검증 코드를 최대 4채널 상용 Edge Appliance 소프트웨어로 완성하기 위한 단일 실행 기준 정의 |
| 기준일 | 2026-10-19 |
| 버전 | Draft v3.0 — 4CH Baseline |
| 기준 저장소 | `C:\access\Camera\ai-edge-server` |
| 대체 범위 | 기존 v2.3의 4/8채널 혼합 계획 중 1차 출시 범위와 Gate를 본 문서의 4채널 기준으로 대체 |
| 보안 순서 | 기능·운영 개발 완료 후 별도 단계에서 HTTPS/RBAC/Secret/Audit/SBOM 적용 |

## 1. 제품 기준선

### 1.1 1차 출시 정의

기존 CCTV/NVR 환경을 유지하면서 최대 4개 카메라의 영상을 동시에 수신하고, CPU에서 사람·지게차·PPE·자세/쓰러짐을 분석하여 Rule 기반 Event, Snapshot, Pre/Post Clip, Web UI, REST, MQTT 및 Alarm 출력으로 제공하는 현장 설치형 소프트웨어 Appliance를 개발한다.

### 1.2 고정 제품 프로파일

| 구분 | 4채널 출시 기준 |
|---|---|
| 동시 채널 | 최대 4개 enabled camera. 8/16채널은 1차 범위 제외 |
| 기준 입력 | 4 × 1920×1080 H.264, 각 15FPS 이상 수신 |
| 추가 입력 | HTTP/HTTPS multipart MJPEG |
| AI 처리율 | 채널당 유효 5FPS, 전체 20 AI frame/s |
| AI Runtime | x86-64 CPU, ONNX Runtime CPU EP |
| 기본 객체 모델 | Person + Forklift, 320 full-frame |
| 선택 추론 | 2×2 tiled는 채널별 선택 기능이며 4채널 동시 기본값으로 사용하지 않음 |
| 관리 | Local Web UI; 기능 개발 완료 후 HTTPS/RBAC 적용 |
| 이벤트 미디어 | 주석 Snapshot, Pre 5초/Post 10초 Clip |
| 외부 연동 | Versioned REST, MQTT, 1종 승인 Alarm 출력 |
| 저장 | SQLite + 로컬 Event media; 기간/용량 이중 제한 |
| 연속 녹화 | 1차 제품 필수 범위 제외; 진단/재학습용 선택 녹화만 제공 |
| 배포 | Windows 기준 Native Service 우선, 폐쇄망 오프라인 설치/업데이트 |

개발 기준 장비는 현재 검증 PC의 Intel Core Ultra 7 255H급 CPU, RAM 16GB 이상, NVMe 256GB 이상으로 시작한다. 최종 판매 부품 번호와 OS Edition은 M1에서 고정한다.

### 1.3 1차 필수 AI 기능

1. ROI-PERSON-PPE: Person → Tracking → 신체부위/PPE → Worn/NotWorn/Incorrect/Unknown → 지속 Rule.
2. 작업자 쓰러짐: Person/Tracking → 후보 선별 → Pose/Temporal → Standing/Walking/Bending/Crouching/Sitting/Falling/Lying/Unknown → 지속 Rule.
3. ROI-OBJECT: Person/Forklift → Tracking → 진입/이탈/체류/Count/근접위험 Rule.
4. 동일 카메라·Frame·Model 결과는 세 기능이 공유하며 중복 추론하지 않는다.

Car 및 추가 객체 Class, 하네스 후크 체결, 화재/연기, 장기 NVR, 8/16채널은 1차 출시에서 제외한다.

## 2. 현재 기준과 Gap

| 영역 | 현재 재사용 가능 | 4채널 출시까지 필요한 작업 |
|---|---|---|
| Stream | HTTP MJPEG 실카메라, FFmpeg RTSP adapter, Worker/Supervisor, backoff, bounded queue | 실제 4대 RTSP H.264, TCP/UDP, Main/Sub, codec 변경, 시간차, 72h 검증 |
| Camera | Registry/JSON 설정, URL routing | ONVIF Discovery/Profile, 4채널 Setup UI, 일괄 상태/검증 |
| Object AI | Person/Forklift ONNX, RGB 전처리, ROI, Tracking, tiled 옵션 | 4채널 scheduler, CPU budget, 현장 오탐 보강, 승인 모델 package |
| PPE | CPU adapter와 실험 pipeline | 3개 PPE 항목의 라벨/상태 계약, 실제 영상 평가, Rule/UI/Event 연결 |
| Fall/Pose | 보수적 8상태 실험, 후보 probe, reset 계약 | 실제 연속 영상 GT, 보정/scene motion, 시간 기준, 현장 수용 평가 |
| Rule/Event | persistence/re-alarm/dedup, SQLite 상태, 근접위험 | 진입/이탈/체류/Count, PPE/Fall 규칙, 처리이력/검색/내보내기 |
| Media | 증거 JPEG, MP4, raw/annotated/prediction 저장 | Pre 5/Post 10 정합, 용량/기간 정책, disk-full/삭제 실패 |
| Web | Live, ROI, 최근 Event, 상태 | 4분할 Dashboard, Setup, Camera/AI/Rule/Storage/Event 상세 UI |
| Interface | Local REST 일부, MQTT wire/outbox 로컬 시험 | OpenAPI, 실제 broker 상호운용, Alarm driver 1종, 실패 격리 |
| Reliability | health/backoff/worker 격리 | Service, watchdog, backup/restore, diagnostics, update/rollback |
| Security | 현 상태 유지 | 기능 완료 후 HTTPS/RBAC/Secret/Audit/SBOM/취약점 조치 |

## 3. 성능 및 수용 기준

### 3.1 시스템 기준

| ID | 4채널 Gate |
|---|---|
| PERF-01 | 4×1080p H.264 동시 수신, 각 채널 15FPS 이상 유지 |
| PERF-02 | 각 채널 AI 유효 처리율 평균 5FPS, 1분 구간 최저 4.5FPS |
| PERF-03 | 기준 장비 CPU 1시간 평균 ≤75%, p95 ≤85% |
| PERF-04 | 물리 RAM p95 ≤80%, 72시간 동안 단조 증가 누수 없음 |
| PERF-05 | AI 대상 frame drop ≤1%; 표시 frame은 latest-frame 정책 별도 집계 |
| PERF-06 | 정상 입력의 수신→Event DB p95 ≤1초, 수신→Alarm 요청 p95 ≤2초 |
| REL-01 | 네트워크 복구 후 Streaming 재개 p95 ≤30초 |
| REL-02 | 한 채널 장애가 나머지 3채널 수신·AI·Web을 중단시키지 않음 |
| REL-03 | 72시간 예비시험과 7일 최종시험에서 중대 장애, 수동 재시작, DB 손상 0건 |
| WEB-01 | 4분할 Live와 상태 API가 2초 이내 최신 상태를 표시 |
| MED-01 | Event Snapshot과 Pre 5/Post 10 Clip 생성 성공률 ≥99%; 실패 시 Event는 보존 |

### 3.2 AI 승인 기준

아래 수치는 M1에서 현장 수용 기준과 함께 최종 승인한다. 평가 단위는 이미지 mAP만이 아니라 카메라·시간·Track·Event 단위로 한다.

| 기능 | 잠정 Gate |
|---|---|
| Person | 현장 독립셋 Recall ≥0.90, Precision ≥0.90; small/occlusion 별도 표기 |
| Forklift | 현장 독립셋 Recall ≥0.95, Precision ≥0.95 |
| 근접위험 | 시나리오 Event Recall ≥0.90, False Alarm ≤1건/channel-hour |
| PPE | 품목별 Precision/Recall ≥0.90, Unknown을 오착용으로 계산하지 않고 별도 보고 |
| Fall | 시나리오 Recall ≥0.90, 일상행동 False Alarm ≤0.1건/channel-hour |

데이터 사용권, 분리된 Test Set, 장면별 표본 수가 확보되지 않으면 AI Gate를 통과 처리하지 않는다.

## 4. 단계별 실행 계획

전체 기준 일정은 18주다. 현재 구현은 산출물로 재사용하되 각 Gate 증거를 다시 충족해야 완료로 인정한다.

| 단계 | 기간 | 착수 기준 일정 | 핵심 작업 | 완료 Gate |
|---|---:|---|---|---|
| P0 4CH 기준 확정 | W1 | 2026-10-19~10-25 | 기준 H/W/OS, 카메라 4대, AI/Alarm/보존 수치, 모델 사용권 확정 | M1: 4CH 사양·시험장비·Acceptance 승인 |
| P1 4CH Stream/ONVIF | W2–W4 | 2026-10-26~11-15 | ONVIF, RTSP TCP/UDP, Main/Sub, H.264, 4 Worker, FPS/drop/시간차 | M2: 실제 4대 24h, 격리·재연결 통과 |
| P2 공통 AI Platform | W5–W7 | 2026-11-16~12-06 | 4채널 scheduler, 결과 공유, 모델 package/rollback, ROI/Tracking, Object 정확도 개선 | M3A: 전체 20 AI FPS와 Object Gate |
| P3 PPE/Fall 완성 | W8–W10 | 2026-12-07~12-27 | PPE 3항목, 8자세/Fall temporal, Unknown/가림, Rule/Event 연결 | M3B: 독립 영상 AI Gate 및 CPU 예산 |
| P4 Event/Media/Web | W11–W12 | 2026-12-28~2027-01-10 | Rule 편집, Event 처리이력, 5/10 Clip, 보존, 4분할 Dashboard, Setup UI | M4: Event E2E·disk-full·운영자 UI 통과 |
| P5 REST/MQTT/Alarm | W13 | 2027-01-11~01-17 | OpenAPI, MQTT broker, outbox, Alarm 1종, retry/dedup/fail-safe | M5: 실제 연동 장치 E2E 및 장애 격리 |
| P6 Reliability/Ops | W14–W15 | 2027-01-18~01-31 | Windows Service, watchdog, backup/restore, diagnostics, offline update/rollback | M6: 장애·복구·업데이트 시험 통과 |
| P7 Security | W16 | 2027-02-01~02-07 | HTTPS, RBAC, Secret, Audit, SBOM, 취약점 점검 | M7: 보안 시험 및 미해결 High/Critical 0 |
| P8 System/Pilot | W17–W18+ | 2027-02-08~02-21 이후 | 72h→7일 4채널 시험, 현장 설치, 이후 30일 Pilot | M8: RC 승인; 30일 Pilot 후 출시 승인 |

## 5. 단계별 상세 산출물

### P0 — 4채널 기준 확정

- 4대 카메라 제조사/모델/Firmware/Input URL/Profile 목록
- 기준 PC CPU/RAM/NVMe/OS/FFmpeg/ORT BOM
- 채널별 기능·ROI·AI FPS·Display FPS Matrix
- PPE 품목, Fall 확정시간, 근접위험 정의 및 Event 우선순위
- 보존일수, 최대 GB, 최소 여유공간, 삭제 우선순위
- MQTT broker/topic/QoS, Alarm 장치/극성/pulse/fail-safe
- AI 데이터 사용권 및 독립 Test Set 봉인

### P1 — Camera/Stream

- ONVIF Discovery/Profile adapter 및 수동 URL fallback
- 4채널 동시 시작/중지/재시작, 개별 backoff와 상태
- RTSP TCP 기본, UDP 선택; HTTP MJPEG 유지
- Main/Sub Stream 선택, source FPS/해상도/codec 진단
- channel별 received/display/AI/drop/reconnect/decode latency metric
- 실제 4대 24시간 호환성 보고서

### P2/P3 — AI

- 4채널 round-robin 또는 deadline scheduler와 채널별 CPU budget
- 기본 320 full-frame; tiled는 CPU 여유와 ROI가 확인된 채널만 허용
- Person/Forklift/PPE/Pose model manifest, hash, license, class mapping
- Tracking 단절·가림·ROI 경계·시간 역행 reset
- 기능별 state와 Unknown 사유를 Web/API/Event에 동일하게 전달
- 현장 실패 자동수집→검수→재학습→locked test 재평가 절차

### P4 — Event/Media/Web

- 4카메라 Dashboard, Live, 상세 상태, ROI/Rule 편집
- Event 검색/필터/상태전이/메모/False Positive 표시
- Snapshot, Pre 5/Post 10 Clip 및 브라우저 재생
- 기간/용량 중 먼저 도달하는 보존 정책
- 저장공간 부족 시 오래된 미디어 삭제→Clip 중단→Event/AI 유지 순으로 degraded mode
- Camera/AI/Storage/Event 설정 Import/Export

### P5/P6 — Interface/운영

- `/api/v1` OpenAPI와 호환성 정책
- MQTT Event/Status at-least-once, 수신자 message ID dedup
- Alarm 명령 timeout/retry/fail-safe와 AI Core 격리
- Windows Service 자동 시작, process/worker watchdog
- DB/설정 backup·restore 무결성, 진단 package
- 오프라인 update 사전검사와 실패 rollback

### P7 — 보안

기능과 운영 경로가 고정된 후 기존 사용자 지시에 따라 마지막에 수행한다.

- HTTPS와 인증서 교체
- Admin/Operator/Viewer RBAC
- Camera/API/MQTT Credential 암호화
- 로그인·설정·영상열람·반출 Audit
- Session/lockout/rate limit
- SBOM, 라이선스, 취약점 점검 및 High/Critical 조치

## 6. 시험 전략

1. Unit: config, adapters, preprocessing, rules, state machines, retention.
2. Contract: model manifest, REST/OpenAPI, MQTT envelope, Alarm driver.
3. Integration: 각 카메라→decode→AI→Rule→DB→JPEG/Clip→Web/API.
4. Fault injection: camera timeout, malformed frame, network loss, DB lock, disk-full, broker down, worker crash.
5. Performance: 1→2→4채널 순으로 같은 1080p fixture와 실제 카메라에서 CPU/RAM/FPS/p95 측정.
6. AI validation: locked dataset + 실제 4개 시야의 시간 기반 시나리오.
7. Endurance: 24h 개발 Gate, 72h RC Gate, 7일 출시 Gate.
8. Pilot: 실제 운영 30일, 이벤트 전수 또는 표본 검수와 False Alarm/channel-hour 산출.

각 Gate는 버전, 설정, 모델/데이터 hash, 원시 metric, 실패 목록, 재시험 결과를 보존한다. 모의시험은 실제 4채널 Gate를 대신하지 않는다.

## 7. 인력 기준

최소 권장 구성은 Backend/Edge 1명, AI 1명, Web 1명, QA/현장 1명이며 DevOps·보안·하드웨어는 단계별 지원한다. 2인 이하에서는 P1~P6 병렬화가 어렵기 때문에 18주 일정에 30~50% 위험 여유를 추가한다.

## 8. 주요 위험과 대응

| 위험 | 영향 | 조기 판정 시점 | 대응 |
|---|---|---|---|
| 4채널 CPU 포화 | AI FPS/지연 Gate 실패 | P1 수신 부하, P2 AI 1시간 시험 | 320 full-frame 고정, 채널별 deadline, AI FPS 조절, tiled 제한, Sub Stream 사용 |
| 작은 사람·가림 오탐/미탐 | 안전 Event 신뢰도 저하 | P2 현장 독립셋 | Camera별 ROI, hard-negative 수집, 재학습, threshold를 Class/Scene별 승인 |
| PPE/Fall 실제 GT 부족 | 기능 출시 승인 불가 | P0 | 사용권 있는 연속 영상과 시나리오 촬영을 먼저 확보; 없으면 기능을 비활성 Preview로 분리 |
| RTSP/ONVIF 제조사 차이 | 설치 실패 | P1 | 4대 호환 Matrix, Generic URL fallback, adapter 오류 격리 |
| Clip/저장공간 폭증 | Disk-full과 Event 손실 | P4 | 기간/용량 이중 제한, 예약 여유공간, media 중단 후 Event 유지 |
| 외부 Broker/Alarm 장애 | AI Core 지연 또는 중복 알람 | P5 | durable outbox, timeout, message ID dedup, circuit breaker/fail-safe |
| Service/전원 장애 | 장기 운전 실패 | P6 | watchdog, WAL/FULL, backup/restore, 자동 시작·복구·rollback |
| 보안을 마지막에 적용하며 생기는 재작업 | 일정 지연 | P4 API/UI 동결 시점 | P0~P6 동안 경계 Interface는 유지하되 실제 인증·암호화 적용은 P7에서 일괄 검증 |

## 9. 출시 완료 정의

다음 조건을 모두 만족해야 4채널 제품 완료로 판정한다.

- 실제 서로 다른 또는 승인된 4대 카메라에서 M2~M8 증거가 존재한다.
- 세 AI Pipeline이 채널별로 설정 가능하고 독립 Test/Pilot Gate를 통과한다.
- 한 채널·모델·저장·외부연동 장애가 다른 채널과 Web을 중단시키지 않는다.
- 운영자가 Web만으로 설치 이후의 Camera/ROI/Rule/Event/상태 업무를 수행한다.
- Snapshot/Clip, REST/MQTT/Alarm, Backup/Restore/Update가 실패 시에도 추적 가능한 상태를 남긴다.
- 4채널 7일 시험에서 성능·복구·데이터 무결성 기준을 충족한다.
- 마지막 보안 Gate와 30일 Pilot을 통과하고 미해결 출시 차단 결함이 없다.

## 10. 즉시 실행 순서

1. 현재 Camera 1과 추가 Camera 2~4의 정확한 장비/Profile을 확보한다.
2. 4채널 설정을 생성하고 HTTP/RTSP 한 프레임 probe를 개별 수행한다.
3. 실제 4채널 수신 전용 1시간 benchmark를 수행한다.
4. Object AI를 켠 4채널 1시간 benchmark로 20 AI FPS 가능 여부를 판정한다.
5. 결과에 따라 full-frame 기본값, 채널별 AI FPS, tiled 허용 범위를 고정한다.
6. 그 다음 ONVIF→PPE/Fall→Event/Web→Interface→Reliability→Security 순으로 진행한다.

