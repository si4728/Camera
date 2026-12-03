# AI Edge Vision Server 초기 목표 대비 개발 현황

- 작성일: 2026-11-29
- 대상: `C:\access\Camera\ai-edge-server`
- 기준 계획: [4채널 제품 개발 범위 및 실행 계획서 v3](plans/AI_Edge_Vision_Server_4CH_Development_Plan_v3.md)
- 확인 범위: 현재 소스 코드, 개발 현황 문서, 기존 시험 기록, 이번 오프라인 회귀시험
- 문서 목적: 초기 목표, 현재 개발된 내용, 미완료 부분, 초기 목표 외 신규 개발 내용을 구분하여 후속 개발 기준으로 사용한다.

## 종합 판단

현재는 4채널 제품의 핵심 기능을 구현한 개발 단계다. 영상 수신, 객체 검출, ROI, Tracking, 이벤트 저장, 증거 미디어 및 Web 기반을 갖췄으나 실제 4채널 성능, PPE/Fall 정확도, 외부 장치 연동, 운영 안정성 및 출시 검증은 미완료다.

기능 코드가 존재하는 것, 기본 실행 경로에 연결된 것, 실제 장비에서 검증된 것, 제품 수용 기준을 통과한 것은 서로 구분한다. 본 문서의 구현 완료 표현은 해당 기능 범위에 한하며 제품 출시 완료를 뜻하지 않는다.

## 1. 초기 목표

초기 목표는 현재 유효한 v3의 1차 출시 기준으로 정리한다. 기존 v2의 4/8채널 혼합 범위와 24주 일정은 이전 이력이며, v3는 최대 4채널과 18주 기준 일정을 정의한다. 계획 일정은 실제 달성 실적으로 해석하지 않는다.

| 구분 | 초기 목표 및 완료 기준 |
|---|---|
| 제품 형태 | 기존 CCTV/NVR를 유지하면서 영상 분석과 이벤트 처리를 제공하는 현장 설치형 Edge Appliance |
| 입력 | 최대 4개 활성 카메라, 4×1920×1080 H.264 각 15FPS 이상 수신, HTTP/HTTPS multipart MJPEG 추가 지원 |
| 카메라 연결 | ONVIF Discovery/Profile, 수동 URL fallback, RTSP TCP/UDP, Main/Sub Stream, 개별 재연결 및 장애 격리 |
| AI 실행 | x86-64 CPU와 ONNX Runtime CPU EP, 채널당 유효 AI 5FPS 및 전체 20 frame/s |
| 공통 AI 플랫폼 | 동일 Camera·Frame·Model 결과 공유, 채널별 CPU 예산 및 scheduler, 모델 package·버전·rollback |
| 객체 분석 | Person/Forklift 검출·Tracking, ROI 진입·이탈·체류·Count·근접위험 |
| PPE | 안전모·안전화·벨트/하네스의 Worn/NotWorn/Incorrect/Unknown 판정 및 지속 Rule |
| Fall | Standing/Walking/Bending/Crouching/Sitting/Falling/Lying/Unknown, Pose/Temporal 확인 및 지속 Rule |
| 이벤트·미디어 | SQLite Event, 검색·처리이력, 주석 Snapshot, Pre 5초/Post 10초 Clip, 기간·용량 이중 보존 제한 |
| Web | 4분할 Dashboard, Live, 설치 Setup, Camera/AI/ROI/Rule/Storage 설정 및 Event 업무 |
| 외부 연동 | Versioned REST/OpenAPI, MQTT Event/Status, 승인 Alarm 출력 1종, retry·dedup·장애 격리 |
| 운영 | Windows Native Service, watchdog, backup/restore, diagnostics, 폐쇄망 설치 및 update/rollback |
| 보안 | 기능·운영 경로 완성 후 HTTPS/RBAC/Secret/Audit/SBOM 및 취약점 조치 |
| 종합 검증 | 실제 4채널 성능·복구·미디어 시험, 72시간 예비시험, 7일 최종시험, 30일 현장 Pilot |

### 주요 수용 목표

- AI 처리율: 채널당 평균 5FPS, 1분 구간 최저 4.5FPS.
- CPU: 기준 장비에서 1시간 평균 75% 이하, p95 85% 이하.
- 물리 RAM: p95 80% 이하, 72시간 단조 증가 누수 없음.
- AI 대상 frame drop: 1% 이하. 표시용 latest-frame drop과 구분한다.
- 정상 입력 수신→Event DB p95 1초 이하, 수신→Alarm 요청 p95 2초 이하.
- 네트워크 복구 후 Streaming 재개 p95 30초 이하.
- Snapshot 및 Pre/Post Clip 생성 성공률 99% 이상.
- Person Precision/Recall 각 0.90 이상, Forklift 각 0.95 이상.
- PPE 품목별 Precision/Recall 각 0.90 이상.
- Fall 시나리오 Recall 0.90 이상, 일상행동 False Alarm 0.1건/channel-hour 이하.

AI 수용값은 계획서의 잠정 기준이며 M1 승인과 독립 데이터 평가가 필요하다. Car·추가 객체, 하네스 후크 체결, 화재/연기, 장기 NVR, 8/16채널은 1차 필수 범위에서 제외한다.

## 2. 현재 개발된 내용

| 영역 | 현재 구현 | 검증 수준 및 제한 |
|---|---|---|
| 4채널 설정 | 활성 카메라 최대 4대 제한, 비활성 예비 설정 허용, 기본 AI 목표 5FPS, 1280×720 처리 설정 | 설정·모의 Runtime 시험 존재. 목표 FPS 설정은 실제 처리율 보장이 아님 |
| Camera/Stream | Camera Registry·JSON 저장, HTTP MJPEG·FFmpeg RTSP 어댑터, 독립 Worker/Supervisor, backoff·재연결 | 실제 Camera 1~3 HTTP MJPEG 연결 기록 존재. 실제 4채널 H.264 장기 Gate 미통과 |
| 프레임·상태 | bounded Frame Broker, latest-frame 정책, 상태·오류·재연결·drop 지표, RGB/JPEG 정규화 | 모의 다채널 격리·복구·종료 회귀시험 존재 |
| 객체 분석 | CPU ONNX Person/Forklift, RGB 전처리, 선택형 2×2 tiled 추론, Polygon 포함/제외 ROI, IoU Tracking | 실제 영상 및 오프라인 모델 비교 기록 존재. 독립 현장 정확도 승인 미완료 |
| 공통 모델 계약 | Model Registry, 버전 활성화·호환성·rollback, 기능별 1:N Binding, 프레임별 중복 모델 결과 공유 Scheduler | 모듈·자동시험 존재. 실제 다채널 Runtime의 모델 공유·CPU 실행 최적화와는 구분 |
| 위험 Rule | Person/Forklift 근접위험, persistence·re-alarm·pair dedup | 로컬 이벤트 경로 존재. 제품 전체 ROI Rule 완성은 아님 |
| PPE | CPU 어댑터, 품목별 Worn/NotWorn/Unknown, 가림·작은 대상·귀속 불명확 처리, 영상 판정 및 로컬 이벤트 연결 | 실험·회귀 수준. Incorrect 검출과 현장 품목별 정확도 미검증 |
| Fall/Pose | 후보 Pose 실행, 시간 상태 전이, Falling→연속 Lying 확인, 공백·가림·회복 시 취소, 자세·배경·연속성 개선 실험 | 검증된 8상태 분류기 미완성. 일부 개선 모듈은 운영 Runtime 미연결 |
| Event | SQLite 저장·검색·상태 전이, 증거 연결, 일부 실패 재시도·내구성 저널 | 실행 경로별 연결 수준이 다름. 모든 이벤트의 종단 간 내구성 완료로 볼 수 없음 |
| Event media | 주석 JPEG, 전후 MP4 Clip, 기본 Pre 5초/Post 10초 | 단일 카메라 경로 등에 구현. 실제 다채널 전체 이벤트 연결·실시간 길이·성공률 검증 필요 |
| Web/API | 다중 카메라 Live·상태, Snapshot, ROI 편집·영속화, 이벤트·증거 조회, 일부 `/api/v1` API | 운영 전체 Setup·설정 흐름은 미완료 |
| MQTT | MQTT 3.1.1 발행 프로토콜, QoS 응답 처리, 내구성 outbox, 동일 message ID 재전송 | 메모리 transport·로컬 DB 시험 수준. 운영 broker 연동·상호운용 미검증 |
| Alarm | channel·polarity·pulse/hold·fail-safe 명령 계약, 미검증 이벤트 거부 | 실제 장치 드라이버와 출력 없음 |

### 이번 확인에서 실행한 검증

- 실행: `..\Scripts\python.exe -B scripts\run_safe_regression.py`
- 결과: 238개 발견, 네트워크 관련 9개 제외, 229개 실행·통과, 실패 0, 오류 0.
- 결과 파일: [오프라인 회귀시험 결과](../artifacts/distance_policy_safe_regression.json)
- 네트워크 연결 및 로컬 파일 외 VideoCapture를 제한한 시험이다.
- 실제 카메라, 외부 장치, 운영 모델 추론 성능, 현장 정확도, 실제 MQTT/Alarm은 이번에 재시험하지 않았다.
- 별도 기존 프로젝트 `onvision-main`의 독립 서비스 실행·전체 시험은 이번 비교에서 수행하지 않았다. 해당 코드 존재를 현재 제품의 통합 완료로 계산하지 않는다.

## 3. 미완료 부분

### 3.1 제품 완료를 막는 주요 항목

| 우선순위 | 미완료 항목 | 현재 근거 및 필요한 완료 조건 |
|---|---|---|
| 1 | 기준 장비·입력 확정 | Camera 4와 제조사/모델/Firmware/Profile, 판매 H/W·OS, PPE/Fall 수용값, 보존 수치, MQTT/Alarm 장치 확정 |
| 2 | 실제 4채널 수신 성능 | 기존 3채널 HTTP MJPEG 수신은 약 1.68/2.72/0.80FPS. 실제 4×1080p H.264 각 15FPS 수신·1시간 부하·24시간 연결 시험 필요 |
| 3 | 다채널 CPU AI 성능 | 기존 3채널 Object/PPE/Pose 추론은 채널별 약 2.1~3.0초. Runtime에서 카메라마다 모델 3개를 생성하는 구조와 CPU 예산 최적화 후 전체 20 AI FPS 검증 필요 |
| 4 | PPE/Fall 제품 정확도 | Incorrect·완전한 8자세 판정, 독립 GT, 가림·작은 사람·굽힘·앉기·바닥 작업·검출 단절 평가 필요. 현재 판정은 미검증이며 실제 경보 대상이 아님 |
| 5 | Event/Clip·보존 정책 | 다채널 실행 경로의 Rule→Event→Snapshot/Clip 연결, 실제 5/10초 정합, 기간·용량 제한, 삭제 실패·disk-full·저용량 단계별 동작 검증 |
| 6 | 카메라 범용성 | ONVIF Discovery/Profile 구현, 실제 RTSP TCP/UDP·Main/Sub·codec 변경·제조사 호환성 및 복구 p95 검증 |
| 7 | 운영 Web·Rule | 설치 Setup, Camera/AI/Rule/Storage 전체 설정, 진입·이탈·체류·Count, 이벤트 처리이력·메모·내보내기 범위 완성 및 시험 |
| 8 | 외부 연동 | OpenAPI·버전 호환성, 운영 MQTT 연결·broker 시험, 수신자 dedup, 승인 Alarm 드라이버·timeout/retry/fail-safe 및 실제 E2E |
| 9 | 운영·배포 | Windows Service, watchdog, backup/restore, diagnostics, 오프라인 설치·업데이트·실패 rollback |
| 10 | 보안·출시 승인 | 후반 보안 단계, 72시간·7일 실제 4채널 시험, 30일 Pilot, 사용권·매뉴얼·출시 차단 결함 해소 |

위 성능 수치는 기존 보고서의 과거 실측이며 2026-11-29 신규 측정값이 아니다. 이후 해당 Gate를 통과한 근거는 이번 확인 범위에서 찾지 못했다.

### 3.2 특히 주의할 구현 차이

1. **공유 Scheduler 모듈과 실제 다채널 실행 구조**: `MultiModelInferenceScheduler`는 한 프레임에서 기능 간 동일 모델 호출을 공유한다. 반면 `VideoApplicationRuntime`은 카메라마다 Object/PPE/Pose 모델을 생성하므로 채널 전체 CPU 자원 배분까지 완료된 것은 아니다.
2. **단일 카메라·설정 기반 Runtime의 차이**: `server.py`의 단일 카메라 경로와 `--config` 다채널 경로는 위험 Rule·Event·Clip 연결이 동일하지 않다. 모듈별 기능을 합산해 다채널 제품 E2E 완료로 판단하지 않는다.
3. **Clip 기본값과 실제 시간 보장**: 기본값 5/10초는 반영됐지만 `EventClipRecorder`는 설정 FPS에 따른 프레임 수로 버퍼와 종료를 계산한다. AI 실효 FPS가 부족하면 실제 사건 전후 시간과 재생 시간이 요구와 일치하는지 별도 검증해야 한다.
4. **Fall 실험과 운영 기능의 차이**: 유한 Pose 보조 실험은 운영 경로에 연결되지 않았으며, 해당 조건의 기존 6개 낙상 진단 결과는 확정 0개다. 일부 다른 실험 조건의 개선을 운영 정확도로 합산하지 않는다.
5. **안전 판정 상태**: 현재 영상 판정은 `experimental-unvalidated`, `alarm_eligible=false`를 사용한다. 코드의 Fall/PPE 상태 표시는 검증된 안전 경보 성능을 뜻하지 않는다.

### 3.3 현황 문서 갱신 필요

- 일부 README·현황 문서의 Clip 3초/3초 설명은 현재 코드의 5초/10초와 다르다.
- PPE/Fall·MQTT를 단순 미구현으로 표시한 문서는 현재의 실험 구현·부분 연결 수준을 반영해야 한다.
- 2026-11-28 체크포인트의 215개 오프라인 통과 기록과 이번 229개 통과 기록은 서로 다른 시점의 결과다.
- 제품화 계획서의 v2·24주 실행 기준 참조는 v3·4채널·18주 기준과 정합화가 필요하다.
- 이 문서는 비교 결과를 기록하며 기존 계획·현황 문서를 일괄 수정하지 않는다.

## 4. 신규 개발 내용

여기서 신규 개발은 앞으로 할 작업이 아니라, 초기 1차 필수 목표보다 구체적으로 확장되거나 추가된 현재 구현을 뜻한다. 향후 필요한 개발은 3절에서 관리한다.

| 신규·확장 기능 | 개발된 내용 | 초기 목표와의 관계 및 제한 |
|---|---|---|
| 진단·재학습용 실제 녹화 | 비동기 bounded queue, MP4 분할 저장, 원본 JPEG·journal·timestamp index, gap·해상도 변경 처리, 상태·오류 표시 | v3의 선택 녹화를 구체화. 장기 NVR 제품 완성이나 저장공간 자동 관리 완료는 아님 |
| 원본·예측 쌍 저장 | raw/annotated 이미지, prediction metadata, camera/frame/track/ROI/model 연결 및 hash 보존 | 오탐·미탐 분석과 추적 근거 강화 |
| 실시간 라벨링 | 현재 Frame 고정 저장, Bounding Box 작성, Class 편집, JSON/YOLO 주석 저장 | 현장 데이터 수집·검수 흐름을 Web으로 확장 |
| 추가 학습 작업 UI | 기존 학습 가중치 기반 GPU/CPU 선택 학습, 작업 상태·로그, 후보 결과 격리 | 운영 모델 자동 교체와 구분. 경로별 export 지원 범위가 다름 |
| localhost 증거 전송 | 별도 수신 프로세스, SQLite 내구성 전송 큐, ACK·재시도·용량 제한, 원본·hash 보존 | 원격 중앙관리/MQTT 대체 기능이 아닌 동일 PC 로컬 검수 흐름 |
| 사람 검수·수정 이력 | 수신 원본 검토, box 수정, 승인·반려, reviewer·revision 보존 | 자동 예측을 검증 없이 정답 라벨로 사용하는 것을 방지 |
| 검수 데이터셋 생성 | 독립 group 기반 train/val/test 분리, split 유지, 중복·hash 검증, immutable snapshot | 데이터 누출 방지 기반. 실제 데이터 독립성과 GT 품질은 추가 확인 필요 |
| 검수 데이터 CPU 학습 | 검수 box로 객체 검출 후보 학습, validation/test 평가·로그·환경·hash 기록 | PPE 상태·Pose/Temporal Fall 모델 재학습은 별도. 해당 수신기 학습 흐름에는 운영 모델 자동 배포 없음 |
| 네트워크 영상 서비스 탐색 | Web에서 제한된 IPv4·설정 호스트의 HTTP/HTTPS/RTSP 응답 확인, 비동기 결과 조회 | ONVIF/WS-Discovery와 별개. 프로토콜 응답은 실제 decode·codec 호환성 보장이 아님 |
| 오프라인 비교·진단 자동화 | 320·tiled·640 export 비교, parity·split 감사, Pose/Fall 단계별 진단 및 회귀시험 | 개발 생산성과 원인 분석 강화. 실제 4채널 성능·독립 정확도 Gate 대체 불가 |

### 권장 후속 진행 순서

1. Camera 4와 기준 H/W·OS·입력 Profile을 확정한다.
2. 실제 4채널 수신만 1시간 측정해 카메라 제공 FPS·네트워크 병목을 분리한다.
3. CPU 추론 실행 구조를 최적화하고 Object AI 포함 4채널 처리율·CPU·RAM·지연을 측정한다.
4. PPE/Fall 독립 GT를 확보하고 정확도·오경보·시간 연속성 및 추가 CPU 비용을 평가한다.
5. 다채널 Event/Media·저장공간 정책과 운영 UI를 완성한다.
6. 실제 MQTT/Alarm, 운영·복구·업데이트, 후반 보안 순으로 검증한다.
7. 실제 4채널 장기시험과 30일 현장 Pilot으로 출시 여부를 판정한다.

## 근거 자료

- [2026-11-28 개발 체크포인트](DEVELOPMENT_CHECKPOINT_20261128.md)
- [4채널 단계 실행 현황 및 과거 실측](FOUR_CHANNEL_STAGE_STATUS.md)
- [기존 구현 현황](IMPLEMENTATION_STATUS.md)
- [저장 내구성·MQTT·Pose 구현 범위](DURABLE_MQTT_POSE_STATUS.md)
- [PPE/Fall 연결 범위](SAFETY_INTEGRATION_STATUS.md)
- [유한 Pose 보조 실험](POSE_CONTINUITY_EXPERIMENT.md)
- [녹화·증거 전송·검수·재학습](LOCAL_RECORDING_RETRAINING.md)
- [네트워크 영상 서비스 탐색](VIDEO_DISCOVERY.md)
- [설정 기반 다채널 Runtime](../src/edge_vision/application_runtime.py)
- [서버 시작 및 단일 카메라 경로](../src/edge_vision/server.py)
- [공통 추론 계약 및 Scheduler](../src/edge_vision/inference.py)
- [영상 판정 및 미검증 상태](../src/edge_vision/video_judgment.py)
- [Event Clip 구현](../src/edge_vision/clips.py)
