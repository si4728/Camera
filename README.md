# AI Edge Vision Server

다채널 실행 시 객체·일반 차량·PPE·Pose 모델을 카메라 간에 공유합니다. [CPU 설정, 모니터링 및 6채널 측정 결과](docs/SHARED_INFERENCE.md)를 참고하세요.

Bottom console TRUE/FALSE controls and hidden disabled camera cards: [camera enabled controls](docs/CAMERA_ENABLED_CONTROLS.md).

Camera connection stages, ONVIF discovery, candidate failover and direct verification: [2026-12-03 connection implementation](docs/CAMERA_CONNECTION_STAGES.md).

Current source checkpoint and outstanding work: [2026-11-28 development checkpoint](docs/DEVELOPMENT_CHECKPOINT_20261128.md).

Actual MP4 recording, automatic localhost evidence transfer, human label review and candidate training: [launch and workflow guide](docs/LOCAL_RECORDING_RETRAINING.md).

현장 IP 카메라의 HTTP MJPEG 또는 RTSP 영상을 수신하고 AI 분석, 규칙 판정, 이벤트 증거 저장 및 외부 연동을 수행하는 Edge Appliance 소프트웨어입니다.

현재 Phase 1 기반과 Phase 2~3 핵심 계약을 개발 중입니다. HTTP Camera 1 실시간 수신과 Local Web Live View 경로를 지원합니다.

## 빠른 시작

Python 3.11 이상과 NumPy, ONNX Runtime, OpenCV가 필요합니다. 의존성은 `pyproject.toml`에 정의돼 있습니다.

```powershell
cd ai-edge-server
..\Scripts\python.exe -m unittest discover -s tests -v
..\Scripts\python.exe -m edge_vision --demo --seconds 3
```

실제 HTTP Camera는 URL을 파일에 저장하지 않고 환경변수로 주입합니다.

옵션 없이 실행하면 코드에 정의된 기본값(`camera1`, `현장 카메라 1`, 포트 `8080`, `http://hanjin.dvrhost.net:84/live/video1.mjpg`)을 사용합니다.

객체 검출은 4채널 기준 채널당 5 FPS로 실행하고 Dashboard의 검출 결과는 250ms마다 갱신합니다. 원본 16:9 Frame은 crop 없이 최대 1280×720으로 정규화한 뒤 기본 CPU Model에서 `forklift`, `person`을 검출합니다. 네트워크와 최초 decode 부하까지 줄이려면 Camera/DVR의 1280×720 Sub Stream을 사용해야 합니다.

현재 기본 모델은 고정 320×320 입력입니다. `--object-input-size`는 선택한 ONNX 모델의 입력 크기와 같아야 합니다. 640 실험 후보와 2×2 타일의 오프라인 비교는 아래 자동 검증 경로를 사용하며, 독립 검증 전 운영 기본값에 적용하지 않습니다.

## 오프라인 개발 자동 검증

운영 장치 없이 자동시험 → 640 로컬 export → PyTorch/ONNX parity → 후보 정확도·CPU 지연 비교 → split 중복 감사 → validation CPU thread 비교 → 완료 검사를 실행합니다. 항상 새 출력 경로를 지정합니다.

```powershell
..\Scripts\python.exe -B training\cpu\validate_offline_comparison.py `
  --output analysis\comparison_new_run --threads 4 --warmup 10 --repeats 2
```

[실행·측정 안내](training/cpu/COMPARISON.md), [남은 개발과 완료 기준](docs/OFFLINE_COMPLETION_GATES.md), [모의 다채널 회귀시험](docs/test/MOCK_MULTICHANNEL.md)를 참조합니다. 이 경로는 실카메라·릴레이·경보·배포를 실행하지 않습니다.

최종 코드의 실제 전체 wrapper 실행 결과와 지표 해석은 [OFFLINE_RUN_SUMMARY.md](docs/OFFLINE_RUN_SUMMARY.md)에 기록돼 있습니다.

## 현장 서버 실행

```powershell
..\Scripts\python.exe -m edge_vision.server
```

기본 시험 카메라가 인증을 요구하면 아래 환경변수에 인증정보가 포함된 URL을 지정해야 합니다. 적용 우선순위는 명령행 `--camera-url`, 환경변수 `EDGE_CAMERA1_URL`, 코드 기본 URL 순서입니다.

```powershell
$env:EDGE_CAMERA1_URL = '<camera-url>'
..\Scripts\python.exe -m edge_vision.server --port 8080
```

브라우저에서 `http://127.0.0.1:8080`을 열어 Live View를 확인합니다.

각 Camera 카드의 **라벨링** 버튼을 누르면 현재 Frame이 `data/labeling`에 고정
저장됩니다. 이어서 화면에서 Bounding Box를 그리고 기본 `forklift`, `person`, `drum`
Class를 선택하거나 Class 목록을 직접 변경한 뒤 JSON과 YOLO TXT로 저장할 수
있습니다. 자세한 사용법과 저장 형식은 [실시간 스크린샷 라벨링](docs/LIVE_LABELING.md)을
참조합니다.

대시보드 하단에서는 라벨 저장 완료 이미지 5장 이상을 대상으로 기존
`person_forklift_combined`의 `best.pt`부터 추가 학습할 수 있습니다. GPU가 있으면
GPU, 없으면 CPU를 자동 선택하며 결과는 `training/incremental/jobs`의 후보 모델로
격리 저장됩니다. 현재 운영 ONNX는 자동 교체하지 않습니다.

URL을 명령행에 직접 입력할 수도 있습니다. URL은 Markdown 링크가 아닌 순수 문자열로 작은따옴표 안에 입력합니다.

```powershell
..\Scripts\python.exe -m edge_vision.server --port 8080 --camera-url 'http://user:password@host:port/live/video1.mjpg'
```

Windows cmd 사용 편의를 위해 `--camera_url`도 같은 옵션으로 지원하며, 채팅에서 복사된 `[URL](URL)` 형식도 자동으로 실제 URL만 추출합니다.

명령행 방식은 PowerShell 기록에 비밀번호가 남을 수 있으므로 제품 운영환경에서는 환경변수 또는 향후 Secret Provider를 사용합니다.

## 현재 제공 기능

- 버전이 있는 JSON 설정 저장소와 원자적 파일 교체
- 카메라 등록·수정·삭제·활성/비활성 및 RTSP 비밀정보 마스킹
- 카메라별 독립 Stream Worker
- FFmpeg/FFprobe 기반 실제 RTSP(H.264 포함) decode 어댑터
- Basic 인증을 지원하는 HTTP MJPEG 입력 어댑터
- 복사된 RTSP 주소의 `rstp`/escaped separator 표기 자동 정규화
- 다중 카메라 Stream Supervisor
- 지수 Backoff 및 자동 재연결
- 최신 AI 프레임 우선 bounded Frame Broker와 drop 지표
- Worker 상태, 마지막 프레임, 오류, 재연결 횟수 Health Snapshot
- 버전형 AI Model Registry, 호환성 검사 및 Rollback
- Polygon ROI/제외영역과 PPE·Fall·Object 공통 검출 결과 fan-out
- Detection persistence/re-alarm Rule Engine
- Versioned SQLite Event DB, 검색 및 상태 전이(New/Acknowledged/Resolved/False Positive)
- Forklift/Person Tracking, 근접위험 Rule, Event 증거 JPEG 및 기본 전 3초/후 3초 MP4 Clip
- 최근 근접위험 Event·증거 이미지·Clip을 표시하는 Dashboard와 `/api/v1/events` API
- 반응형 Live Dashboard, 1초 상태 갱신, Health/Camera API, Snapshot 및 전체화면 MJPEG View
- Live 영상 위 Polygon ROI 편집, 포함/제외영역, 저장·삭제 및 좌표 영속화
- Camera별 현재 Frame 고정 저장, Class 편집, Bounding Box 작성 및 JSON/YOLO 라벨 저장
- 기존 `best.pt` 기반 GPU/CPU 자동 추가 학습, 작업 상태·로그 및 후보 ONNX 보존
- CPU ONNX Object Detection(`forklift`, `person`, `truck`), ROI 필터링 및 Class별 Live Bounding Box Overlay
- 결정론적 가상 스트림을 이용한 Unit/Integration Test

실제 RTSP와 HTTP MJPEG 연결은 `FrameSource` 인터페이스 뒤에 배치합니다. RTSP decode 런타임은 현재 FFmpeg이며 기준 런타임은 M1에서 고정합니다.

> 현재 Phase 1 설정 파일은 운영용 Secret 암호화를 아직 제공하지 않습니다. 실제 카메라 자격정보는 설정 파일에 저장하지 말고 Phase 4 Secret Provider 구현 전까지 실행 시에만 주입해야 합니다.

## 문서

- [제품 요구사항](docs/requirements/PRODUCT_REQUIREMENTS.md)
- [현재 구조](docs/architecture/CURRENT_ARCHITECTURE.md)
- [목표 구조](docs/architecture/TARGET_ARCHITECTURE.md)
- [Gap 분석](docs/requirements/GAP_ANALYSIS.md)
- [단계별 실행계획](ROADMAP.md)
- [4채널 제품 개발 정본 계획서](../AI_Edge_Vision_Server_4CH_Development_Plan_v3.md)
- [제품 사양 결정 기록](PRODUCT_SPECIFICATION.md)
- [구현 현황](docs/IMPLEMENTATION_STATUS.md)
- [시험 계획](docs/test/TEST_PLAN.md)
- [카메라 호환성 매트릭스](docs/test/CAMERA_COMPATIBILITY_MATRIX.md)

Network video service discovery: [usage and supported probes](docs/VIDEO_DISCOVERY.md).
