> 2026-10-05 update: explicit user-authorized optional image/link storage (including Unknown review candidates), per-camera indexed video recording, and the config-loading local-file CLI are now implemented. See DETECTION_STORAGE_STATUS.md and VIDEO_RECORDING_STATUS.md. Earlier no-storage descriptions below describe the initial stage. Operational cameras/services remain stopped.

# 영상 처리·판단 단계 현황 — 2026-10-05

최신 사용자 우선순위는 영상 수신/전처리→사람·지게차 검출→추적→PPE/자세/Fall
판단의 완결이다. 외부 기기·MQTT/relay 인터페이스와 이벤트 확장·감사는 잠정 중단한다.
기존 코드는 보존하며 운영 기본값·보안/인증·실제 장치/경보를 변경하거나 실행하지 않는다.

## 현재 코드

`video_judgment.py`의 VideoJudgmentProcessor는 추적된 객체를 재사용해 PPE와 후보 Pose를
실행하고 camera/sequence/objects/PPE/postures/unsupported 범위를 반환한다. DB/이벤트/
MQTT/Relay를 생성하지 않는다. PersonDetectionWorker의 judgment_processor에 선택적으로
주입한다. 기존 safety_processor와 동시 주입은 거부해 중복 추론을 막는다.
이 처리 경로는 새 운영 기본값으로 활성화하지 않았다.

시간·sequence 역전/중복 track·검출 실패·긴 공백에서 판단 이력을 초기화하고 stale
결과를 지운다. 가림/화면 밖 metadata는 추적된 person에서 pose 귀속 결과까지 유지한다.
누락 관절(None 포함)은 예외 대신 Unknown으로 처리한다. 초기 upright reference 샘플은
leg 방향뿐 아니라 길이/발목 anchor 안정성도 확인한다.

자세 실험 분류기는 Standing/Walking/Bending/Crouching/Sitting/Falling/Lying/Unknown을
지원한다. Walking은 지지 유지와 골반/발목의 결합 이동, Sitting은 상대 thigh/shin 패턴,
Crouching은 굽힌 양 leg segment 패턴을 사용한다. 모호하면 Unknown이다. fast squat에서
골반 하강과 knee flexion만으로 Falling을 내지 않도록, hip→ankle support axis 변화도
필수로 요구한다. 상체만 숙이고 하체 지지가 유지된 사례는 Bending이며 머리 한 점의
변화만으로 Fall을 판단하지 않는다.

골반 높이/속도는 초기 leg 길이 및 상대 support axis로 정규화한다. 영상 수직이나
고정 90도, 고정 픽셀, box 가로세로비만으로 실제 낙상을 확정하지 않는다. camera motion
관찰/발목 drift·관절 confidence·body 크기·track·시간 공백을 보수적으로 처리한다.
최종 Fall은 Falling→연속 Lying과 주입된 시간 조건이 있어야 한다. 현재 임계치는 전부
실험용 필수 설정이며 독립 정확도 검증을 통과한 운영값이 아니다.

PPE 검출·귀속·상태는 기존 CPU 모델과 파이프라인을 사용한다. 검출 부재를 NotWorn으로
단정하지 않는다. 현재 모델은 Incorrect를 출력하지 않아 unsupported 목록에 명시한다.
Object model이 지원하지 않는 truck/car 등을 임의로 forklift/person/다른 차량으로
매핑하지 않고 unsupported_object_classes로 구분한다. 추가 class/fusion은 승인된 모델
라벨 계약이 있어야 한다.

## 기존 요구사항별 완료 범위

|ID|구현+시험 완료(명시된 로컬 범위)|명확한 남은 개발|입력/현장 검증 대기|
|---|---|---|---|
|CAM-01/01A|Config CRUD/URL routing, HTTP MJPEG/RTSP adapter 및 RGB→JPEG 경로|Setup UI/장치별 codec 선택의 전체 제품 경로|RTSP 실제 장치·firmware·TCP/UDP·codec 호환성|
|CAM-02|없음|ONVIF Discovery/Profile adapter|장치·SDK·호환성 fixture; 현재 영상 입력 구현에 포함되지 않음|
|STR-01/02|worker/backoff/factory 예외 복구, bounded queue/drop, 4/8채널 모의 격리|완전한 운영 FPS/drop/지연 관찰 및 부하 gate|기준 H/W/4·8채널 실제 stream·endurance|
|AI-PLAT-01/02|CPU plug-in/version/rollback, 역할 binding/공유 추론 계약|배포용 model package 운영 workflow|사용권·호환성·현장 CPU 부하|
|AI-PLAT-03/AI-03|기존 person/forklift CPU 검출·추적·ROI, 미지원 class 명시|추가 Object model/class mapping/fusion의 제품 확정 범위|Car 등 지원 model/GT와 class 정책|
|AI-01|PPE CPU adapter·추적 person 귀속·상태/Unknown, 별도 영상 worker 연결|Incorrect 검출 모델/판정 근거, 제품급 gear 귀속 개선|항목별 GT/사용권·독립 정확도; hook 조건부 범위|
|AI-02|8상태의 초기 실험 패턴과 후보 probe·시간 Fall·보수적 reset·별도 worker 연결|제품급 calibrated reference/scene-motion 제공, 독립 평가에 따른 판정 개선|실제 연속 영상/GT, PPE·Fall 수용 기준과 설정값|
|EVT-01/02/MED-01|이전 단계 rule/SQLite/JPEG/MP4 및 durable staging의 로컬 시험 기록 보존|기간/용량/삭제·운영 클립 5/10초 정합성 등|현재 단계 확장/감사 중단; 보존 삭제 동결|
|WEB-01|이전 Live/ROI/Event local UI와 API 회귀 기록 보존|Setup/전체 설정 workflow|현재 인터페이스 확장 중단; 보안 변경 금지|
|EXT-01|이전 MQTT wire/메모리 fixture·relay 계획 계약 보존|실제 운영 transport/driver/호환성|잠정 중단—broker/relay 값은 현재 blocker 아님|
|REL-01|stream health/backoff, 영상 오류 이력 취소|watchdog/degraded/service lifecycle 제품 경로|운영 H/W·OS·현장 장애 시험|
|OPS-01|완료로 표시할 근거 없음|backup/restore/diagnostics/update/rollback 제품 경로|현 단계 범위 밖; signed update 등 보안 동결|
|SEC-01|기존 경계/마스킹 회귀 기록, 이번 코드 변경 없음|HTTPS/RBAC/Secret/Audit 전체 제품 요구|명시적 동결|
|NFR-P/R/S 및 M2/M6/M7/M8|기존 667장 object 비교/CPU parity와 로컬 fixture 기록 보존|제품 수용 benchmark·72h/7일·pilot/시험성적서|기준 H/W·독립 영상·수용 기준·현장 접근|

남은 로컬 코드 작업이 전혀 없다는 결론은 아니다. ONVIF, 제품급 calibration/scene
motion, 추가 모델 융합, 운영 관찰 및 위 범위 밖 기능은 미완료다. 이번에는 사용자가
우선한 영상 판단의 명확한 코드 연결·상태 패턴을 구현했으며, 추가 mock을 늘려 제품
완료로 표시하지 않는다. 모델 미지원(Incorrect/추가 class)은 코드 추정으로 해결하지 않는다.

## 영상 판단 완료 기준과 최소 입력

로컬 구현 기준: 수신/전처리 및 CPU 모델 입력 계약, 객체·track·ROI·camera/time의 일관성,
PPE Unknown/unsupported, 8자세 패턴/후보/시간 Fall, 오류/가림/누락 초기화, 이벤트 없는
worker 연결이 검증되어야 한다. 현재 합성/모의 범위에서는 충족했다.

제품 영상 판단 기준은 별도다. 독립 실제 연속 영상에서 track/항목별 PPE/상태구간과
Falling/Lying/회복 시각 GT로 recall/precision/오경보/지연 및 장면별 실패를 평가해야 한다.
실제 카메라 원근/기울기/가림·보행·앉기·쪼그림·굽힘·바닥 작업·의도적 눕기와 낙상을
포함해야 한다. 단안 2D만으로 camera/body motion과 의도적 빠른 눕기를 항상 구별할 수 없다.
사용권이 확인된 영상 폴더와 알려진 upright 기준 구간/GT, 수용 기준이 최소 다음 입력이다.
이미 영상 경로 답변을 기다리고 있으며 broker/relay 질문은 이 단계에서 반복하지 않는다.

## 검증 기록과 명령

기존 전체 110개/7.954초 결과는 이전 단계 기록이다. 최신 코드에서 영상 관련 55개
회귀가 3.253초에 통과했다. src/tests Python 파일 51개 AST parse와 관련 source 전후
SHA256 일치를 확인했다. 외부 인터페이스 시험을 추가하지 않았고 667장 평가도 반복하지 않았다.

```powershell
..\Scripts\python.exe -B -m unittest tests.test_video_judgment tests.test_experimental_pose tests.test_safety_pipelines tests.test_person_detection tests.test_object_detection tests.test_tracking tests.test_tiled_detection tests.test_stream tests.test_multichannel_stream tests.test_field_capture tests.test_inference -v
```

영상 전용 반복 검증은 신규 영상 경로/자세 모듈에서 기존 local_event 테스트를 제외해
실행했고 13개가 통과했다. `analysis/video_judgment_20261005`의 video_tests.log/repeat_tests.log,
source_before.json/source_after.json/verification.json을 보존한다. 첫 영상 회귀의
기존 worker 테스트에는 임시 로컬 event/media 회귀가 포함되지만, MQTT/relay/protocol
감사는 실행하지 않았다. 실제 operating network/device/alarm은 실행하지 않았다.

이번 변경 파일: src/edge_vision/video_judgment.py, experimental_pose.py,
person_detection.py, safety_pipelines.py; tests/test_video_judgment.py,
test_experimental_pose.py. 우선순위 전환 직전에 durable_outbox.py의 초기화
transaction/connection cleanup만 수정됐으며, 이후 관련 감사·시험은 중단했다.
따라서 그 변경은 최종 재검증 전의 보존된 코드로 분리하며 완료로 확대 표시하지 않는다.
