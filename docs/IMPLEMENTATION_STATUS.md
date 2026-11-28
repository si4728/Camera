# Implementation Status

> 2026-10-19 제품 기준 변경: 1차 출시 상한은 최대 4채널이며 정본은 `..\..\AI_Edge_Vision_Server_4CH_Development_Plan_v3.md`다. 기존 8채널 관련 시험·표현은 이력 또는 후속 SKU 자료로만 사용한다.

기준일: 2026-10-05. 실카메라 항목은 기존 기록이며 이번 검증은 오프라인/모의 장치 범위다.

## 완료

- Phase 0 요구사항 추적표, 현재/목표 구조, Gap 및 M1 결정표
- Phase 1 핵심 Domain/Adapter 경계
- Camera 설정 저장 및 독립 Stream Worker/Supervisor
- FFmpeg RTSP decode Adapter, backoff, health, bounded frame queue
- Camera 1 HTTP MJPEG 2560×1440 실시간 수신 및 Supervisor 경로 검증
- Camera 1 기준 Local Web Dashboard, Health/Camera API, Snapshot 및 MJPEG Live View
- Camera 1 → Worker → Broker → Web Dashboard/Health/Snapshot 실제 종단 간 시험 통과
- Live 영상 Canvas에서 Polygon 포함/제외 ROI 생성·저장·삭제 및 정규화 좌표 영속화
- CPU ONNX Object Detection(`forklift`, `person`, `truck`), ROI 적용 및 Class별 Live Bounding Box Overlay
- 기존 현장 Object Model의 `ai-edge-server` 독립 Package 복사와 CPU Adapter 적용
- Camera 1 실영상 Person 추론/Web 전달 E2E 통과(단일 표본 46.7ms)
- Hugging Face `forklift-object-detection` 421장 다운로드 및 전체 이미지/COCO 주석 검증
- `forklift`, `person` 2-class YOLOX 학습용 COCO 디렉터리와 YOLOX-Tiny Exp 준비
- Roboflow v2 6,375장 검증, 영상 7개 단위 재분할 및 기존 데이터와 총 6,796장 통합
- 통합 데이터 train 4,730 / val 1,357 / locked test 42 / external test 667 구성
- 기존 YOLO11n 2-class CPU 30 epoch 학습·시험·320 ONNX export 및 기본 모델 연결 확인
- BGR→RGB 전처리 수정과 회귀시험, person FN/low-IoU 자동 추출·분류 도구 확인
- 320 기본·320 2×2 타일·동일 320 학습 가중치의 640 export 오프라인 비교 자동화
- 모의 4/8채널 수신·재연결·격리·제거·종료 시험 및 source factory 생성 예외 자동복구 수정
- 전체 자동시험 72개 통과 및 전체 비교 wrapper 실제 end-to-end 실행 성공(exit 0). `analysis/comparison_20261005_e2e_run2`의 validation.json과 sibling 시험 로그 참조
- Phase 2 Model Plug-in 계약, 버전 활성화/호환성/Rollback
- CPU 전용 Model Descriptor, 기능별 1:N Model Binding 및 Frame 단위 동일 Model 결과 공유
- Polygon ROI와 공유 Detector fan-out
- Detection persistence/re-alarm Rule
- IoU 기반 Class별 Object Tracking과 안정적인 Track ID
- Person/Forklift 정규화 간격 기반 Warning/Critical 근접위험 Rule
- Phase 3 SQLite Event 저장/검색/상태 전이 및 런타임 자동 Event 생성
- Event별 Bounding Box/Track ID가 표시된 증거 JPEG 저장 및 조회 API
- Event 전 3초/후 3초 AI Frame 기반 MP4 Clip 저장 및 조회 API
- 최근 근접위험 Event와 증거 미디어를 표시하는 Web Dashboard
- 4채널 기준 Camera별 AI 5FPS·1280×720 16:9 설정, crop 없는 AI Frame 축소와 source/processing 해상도 상태 표시

## 미완료 또는 외부 입력 필요

- M1 사업·제품 사양 승인
- Camera 1 장기시험, RTSP/ONVIF 및 4채널 M2 시험
- 실제 3채널 Object/PPE/Pose 동시 시험에서 2.1~3.0초 지연이 확인되어 공유 모델·CPU scheduler 최적화 필요
- PPE/Fall Pipeline 통합 및 추가 Object Model Class Mapping/Fusion
- 640 후보의 독립 데이터 검증 및 제품 모델 승인. 이번 640은 재학습 모델이 아니며 external_test에서 선택한 실험 후보다
- Event 미디어 보존기간·용량·삭제 실패를 포함한 저장공간 정책
- Setup/상세 설정 UI, 인증/RBAC, REST 확장/MQTT/Alarm
- Secret 암호화, HTTPS, Audit, SBOM/취약점 점검
- Watchdog, Backup/Restore, Signed Update/Rollback
- Benchmark, Endurance, Pilot 및 출시 문서

현재 코드는 제품 전체 완료본이 아니라, 장비·모델이 도착해도 Core를 다시 작성하지 않고 Adapter/Pipeline을 추가할 수 있는 검증된 기반입니다.

남은 항목의 로컬 완료 기준·필수 입력·보안 보류 및 운영 승인 경계는
[OFFLINE_COMPLETION_GATES.md](OFFLINE_COMPLETION_GATES.md)에 정리돼 있다.
