# AI Edge Vision Server 개발 진행 현황

- 작성일: 2026-12-03 (Asia/Seoul)
- 대상: `C:\access\Camera\ai-edge-server`
- 확인 범위: 현재 소스 코드, 로컬 설정, 개발 문서, 저장된 시험 결과
- 확인 방식: 파일 기반 검토. 이번 정리에서는 서버 재시작, 실제 카메라 접속, 시험 재실행, 모델 교체 및 외부 경보 출력을 수행하지 않았다.

## 1. 현재 개발 상태

> 같은 날 추가 반영: ONVIF·연결 후보·자동 전환·진단 기능을 단계별 구현하고 직접 시험했다. 아래 최초 현황 이후의 변경과 최신 검증은 [카메라 연결 단계 기록](docs/CAMERA_CONNECTION_STAGES.md) 및 본 문서 15절을 따른다.

영상 수신 → AI 분석 → 화면 표시 → 이벤트·증거 저장 → 라벨 검수 → 추가 학습까지 주요 흐름이 구현돼 있다. 다만 실제 다채널 처리 성능, PPE·낙상 정확도, 외부 장치 연동, 장기 운영과 출시 검증은 추가 작업이 필요하다.

기능 코드의 존재, 실행 경로 연결, 실제 장비 검증, 제품 수용 기준 통과는 구분한다. 본 문서의 구현 표시는 해당 범위에 대한 것이며 제품 전체 완료를 뜻하지 않는다.

기존 제품 계획은 최대 4채널 기준이지만 최신 코드의 활성 입력 상한은 6개다. 6개 입력을 설정할 수 있다는 사실은 실제 6채널 동시 AI 성능 검증을 뜻하지 않는다.

## 2. 현재 저장된 주요 설정

아래는 파일에 저장된 설정이며 실행 중인 서버에 이미 적용됐음을 확인한 결과는 아니다.

| 항목 | 확인 내용 |
|---|---|
| 활성 입력 상한 | 6개 (`MAX_ACTIVE_CAMERAS = 6`) |
| 카메라 설정 | camera1~camera6 모두 활성 |
| 카메라별 AI 목표 | 5FPS, 최대 1280×720 처리 설정 |
| 영상 판정 | `video_judgment.enabled = true` |
| 일반 차량 검출 | 활성, CPU YOLOX Tiny 추가 모델 사용 |
| 박스 표시 기준 | 현재 전 카메라 0.55, 카메라별 변경 지원 |
| 로컬 이벤트 기준 | 0.70, 로컬 이벤트 저장 활성 |
| 이벤트 중복 제어 | cooldown 30초, 최소 간격 5초, persistence 0초 설정 |
| YouTube 입력 | camera5·camera6, 재생속도 0.25배 설정 |
| 녹화 | camera5만 ON, camera1~4·camera6은 OFF |
| 녹화 출력 FPS | camera1~4: 30FPS, camera5·camera6: 0.1FPS |
| 기본 녹화 형식·분할 | MP4, 300초 단위 |

0.1FPS는 10초당 1프레임이다. AI 목표 FPS, 입력 FPS, 미리보기 갱신 주기와 녹화 출력 FPS는 서로 다른 설정이다.

## 3. 카메라·영상 수신

| 기능 | 구현 내용 | 범위 및 제한 |
|---|---|---|
| 카메라 관리 | 등록·수정·삭제·활성화 관리 모듈, 중복 ID 및 최대 활성 수 검증 | 전체 카메라 설정 Web UI가 완성된 것은 아님 |
| 설정 저장 | 버전이 있는 JSON, 검증 및 원자적 파일 교체 | 설정별 적용 시점 구분 필요 |
| HTTP/HTTPS MJPEG | multipart MJPEG 수신, Basic 인증 지원 | 실제 카메라별 인증·호환성 확인 필요 |
| RTSP | FFmpeg/FFprobe 기반 디코딩, H.264 입력 어댑터 | 실제 제조사·TCP/UDP·Main/Sub 조합 검증 필요 |
| HTTP MP4 | 제한된 크기의 유한 MP4 다운로드·디코딩, 영상 시각에 맞춘 처리 | 일반 HLS/RTMP/WebRTC 입력 지원을 뜻하지 않음 |
| YouTube | yt-dlp로 미디어 주소 해석, FFmpeg 디코딩, 연결 시 주소 갱신, 일반 영상·Shorts 지원 | 선택 의존성과 FFmpeg/FFprobe 필요 |
| 재생속도 | YouTube 입력 0.25~2.0배속, 프레임을 건너뛰지 않는 속도 제어 | 느린 라이브 재생은 지연 누적 가능 |
| 개별 수신·복구 | 독립 Worker/Supervisor, 지수형 backoff, 자동 재연결, 장애 격리 | 실제 다채널 장기 복구 성능은 별도 검증 |
| 프레임 관리 | bounded queue, 최신 프레임 우선, drop 집계, RGB/JPEG 변환 | 실제 AI 처리율 보장과 구분 |
| AI 입력 정규화 | 비율을 유지한 축소, 원본·처리 해상도 구분 | 전처리 전에 발생하는 네트워크·디코딩 부하는 별도 |

## 4. 객체 분석·Tracking·ROI

| 기능 | 구현 내용 |
|---|---|
| 기본 객체 검출 | CPU ONNX 기반 사람·지게차 검출 |
| 일반 차량 검출 | 추가 YOLOX Tiny 모델로 승용차·트럭·버스·오토바이·자전거 검출 |
| 검출 결합 | 기존 기본 모델 클래스 우선 유지, 차량 중복 박스 억제, 추가 차량 모델 세션 공유 |
| 타일 추론 | 선택형 2×2 중첩 타일 분석, 원본 좌표 복원 및 결과 통합 |
| Tracking | 클래스별 IoU 추적, Track ID 부여·유지 |
| ROI 편집 | Live 화면에서 다각형 작성·편집·삭제, 포함·제외 영역 지정 |
| ROI 저장·적용 | 정규화 좌표 영속화, 객체 필터링 및 ROI별 결과 연결 |
| 표시 기준 | 모델 내부 후보 기준과 화면 표시 기준 분리, 카메라별 표시 신뢰도 지원 |

기본 검출 대상에 대한 현장 정확도 승인은 미완료다. 라벨링에서 클래스명을 추가할 수 있다는 사실만으로 해당 클래스 검출 모델이 준비되는 것은 아니다. 예를 들어 `drum` 라벨 작성과 기본 모델의 드럼 검출 지원은 구분한다.

## 5. Web Dashboard·API

- 다중 카메라 카드, 영상 미리보기, Snapshot, MJPEG Live 및 전체화면 보기.
- 클래스별 박스·신뢰도·객체 수 표시.
- 분석한 프레임과 검출 박스를 함께 전달하는 동기화 미리보기.
- 오래된 결과, 입력 종료 및 재연결 이전 세션 결과에 대한 박스 표시 제한.
- 6개 이상 카드에서는 유한 요청 방식으로 미리보기를 갱신해 제어 요청 연결을 확보.
- 카메라 연결 상태, 마지막 프레임, 오류, 재연결 횟수, frame drop 및 추론 시간 조회.
- 카메라별 녹화 ON/OFF, 녹화 FPS, 저장·종료 상태 및 오류 표시.
- ROI 편집·저장, 최근 이벤트·증거 조회, 라벨링 및 추가 학습 화면.
- `/api/v1` 기반 Health·카메라·미리보기·Snapshot·ROI·녹화·이벤트·라벨링·학습·영상 서비스 탐색 API.

전체 설치 Setup, Camera/AI/Rule/Storage 운영 설정, 이벤트 메모·처리이력·내보내기 등 제품 관리 흐름은 추가 구현이 필요하다.

## 6. 위험 Rule·이벤트·증거

| 기능 | 구현 내용 | 현재 제한 |
|---|---|---|
| 사람–지게차 근접위험 | 박스 간 정규화 간격으로 Warning/Critical 판단, 객체 쌍별 중복 억제 | 실제 미터 거리·충돌 확률 계산이 아님. 단일 카메라 경로에 연결 |
| 지속·재알림 Rule | persistence, re-alarm, cooldown, 회복 후 재발 처리 | 실행 경로별 연결 수준이 다름 |
| 로컬 검출 이벤트 | 사람·지게차 존재 및 조건을 충족한 PPE 미착용·낙상 결과를 SQLite에 기록 | 실제 외부 장치 경보는 연결하지 않음 |
| 이벤트 저장 | SQLite 저장·검색, New/Acknowledged/Resolved/False Positive 상태 전이 모듈 | 전체 처리 업무 UI 완성을 뜻하지 않음 |
| 증거 이미지 | 박스·Track ID를 포함한 JPEG와 이벤트 연결·조회 | 저장 옵션 및 실패 상태 확인 필요 |
| 전후 클립 | EventClipRecorder, MP4 생성·조회 API, 기본 Pre 5초/Post 10초 | 다채널 전체 이벤트 연결 및 실제 시간 정합·성공률 검증 필요 |
| 원본·결과·예측 쌍 | 원본 PNG, annotated JPEG, prediction JSON을 동일 frame ID로 연결 | 선택된 저장 프레임 대상이며 모든 입력 프레임 저장은 아님 |
| 재현 정보 | camera/frame/time/track/ROI/model 연결, 전처리·필터링 정보, 파일·픽셀 해시 | 기록량 제한이 있어 모든 raw tensor를 보존하지 않음 |
| 저장 실패 격리 | raw/annotated/prediction 실패를 구분하고 가능한 결과 보존 | 모든 디스크·전원 장애에 대한 내구성 보장은 미완료 |

표시 기준 55%와 이벤트 기준 70%는 분리돼 있다. PPE·낙상 이벤트는 점수뿐 아니라 해당 분석의 귀속·상태·시간 조건을 충족해야 한다. Unknown은 높은 점수만으로 확정 안전 이벤트로 승격하지 않는다.

단일 카메라 서버 경로와 설정 기반 다채널 Runtime은 위험 Rule·Event·Clip 연결이 동일하지 않다. 모듈을 합산해 모든 카메라의 Event→Snapshot→Clip 연결이 완성됐다고 판단하지 않는다.

## 7. 실제 영상 녹화

- 크기가 제한된 비동기 입력 큐를 이용한 MP4 분할 저장.
- 기본 300초 단위 분할, 원본 JPEG·journal·timestamp index 보존.
- 정지 장면의 경과시간 유지와 점진적 움직임 저장.
- 입력 공백 또는 해상도 변경 시 구간 분리 및 불연속 기록.
- 카메라별 녹화 ON/OFF와 설정 영속화.
- 녹화 OFF 상태에서 출력 FPS 0.1~60 설정.
- OFF 요청 이후 수락된 프레임을 처리하고 MP4를 마무리하는 finalizing 상태.
- 큐 적체·drop, 저장·인코딩 프레임 수, 파일 경로 및 저장 오류 상태 제공.

현재 구현은 MP4 컨테이너의 MPEG-4 Part 2 고정 FPS 녹화다. 오디오는 포함하지 않으며 인코더 지원은 설치된 OpenCV backend에 의존한다. 저장기간·용량에 따른 자동 삭제와 장기 NVR 운영 정책은 미완료다.

## 8. 라벨링·검수·추가 학습

### 8.1 Dashboard 추가 학습 경로

- 현재 프레임 고정 캡처, Bounding Box 작성, 클래스 목록 편집.
- JSON 및 YOLO TXT 주석 저장.
- 기존 `best.pt` 기반 추가 학습, GPU/CPU 자동 선택 또는 지정.
- 학습 조건 설정, 작업 상태·로그 조회, 후보 ONNX 저장.
- 결과는 후보 디렉터리에 격리하며 운영 모델을 자동 교체하지 않음.

### 8.2 localhost 증거 수신·검수 경로

- 별도 수신 프로세스와 Web 검수 화면.
- 분석 프로세스에서 localhost로 증거 전송.
- SQLite 내구성 큐, ACK 검증, 중복 방지, 재시도, 건수·payload 용량 제한.
- 원본·예측·PPE·낙상 metadata와 파일 해시 보존.
- 검수자·그룹 지정, 박스 수정, 승인·반려 및 revision 보존.
- 승인된 완전 라벨만 포함하는 immutable 데이터셋 snapshot 생성.
- 그룹 단위 train/val/test 분리, 기존 split 유지, 중복 이미지·해시 검증.
- 별도 CPU 후보 학습, validation/test 평가, 가중치·로그·환경·데이터 해시 기록.

검수 데이터 학습은 객체 검출용이다. PPE 상태 분류나 Pose/Temporal 낙상 모델을 자동 재학습하지 않는다. 이 수신기 학습 경로에는 ONNX export·Registry 등록·자동 배포가 없으며, Dashboard 추가 학습 경로와 지원 범위를 구분한다.

## 9. 실험 구현·부분 연결 기능

| 기능 | 현재 개발 수준 | 남은 부분 |
|---|---|---|
| PPE | 안전모·안전화·벨트·후크 관련 모델 어댑터, 사람 귀속, 착용·미착용·Unknown, 가림·작은 대상·귀속 불명확 처리 | Incorrect 등 전체 상태, 품목별 독립 현장 정확도 검증 |
| Pose/Fall | Pose 실행, 후보 선정, Falling→연속 Lying 확인, 누락·공백·회복 시 취소 | 검증된 전체 8자세 분류, 독립 연속 영상 평가, 오경보 기준 승인 |
| Fall 개선 실험 | 자세 기하·배경 안정성·시간 변화·연속성 및 복구 관련 진단 모듈 | 일부는 운영 Runtime 미연결. 실험 성과와 운영 정확도를 구분 |
| 거리 정책 | 카메라별 거리 기준·범위·설치 높이·층 metadata, 기능별 최소 픽셀 크기 관찰, Unknown 근거 기록 | 실제 미터 거리 추정·보정·층 판별·3차원 거리 계산 미구현 |
| 모델 관리 | 모델 등록·버전 활성화·호환성·rollback, 기능별 1:N 연결, 프레임별 중복 모델 호출 공유 모듈 | 전체 카메라 CPU 예산과 공유 실행 최적화·성능 검증 |
| 저장 내구성 | SQLite 저널·outbox, lease/ACK, 재시작 복구·재시도·중복 방지 | 전체 실행 경로 연결, 운영 보존 정책·실제 전원 장애 검증 |
| MQTT | MQTT 3.1.1 발행, QoS 0/1/2 응답 처리, 내구성 큐·재전송 모듈 | 운영 transport·broker 연결, 상호운용·장기 시험 |
| Relay/USB | channel·polarity·pulse/hold·fail-safe 명령 계약 | 실제 장치 드라이버·출력·E2E 검증 |

영상 판정은 `experimental-unvalidated`, `alarm_eligible=false`로 관리한다. 로컬 이벤트 기록은 검증된 안전 경보 성능이나 실제 장치 경보 승인 상태를 뜻하지 않는다.

거리 정책은 disabled/observe 범위다. 현재 실제 미터 추정기가 없어 설정된 최대거리 7m를 실제 검출 한계로 사용하거나 범위 밖 이벤트를 억제하지 않는다.

## 10. 탐색·오프라인 분석·개발 도구

- 제한된 사설 IPv4 범위와 설정 호스트의 HTTP/HTTPS/RTSP 서비스 탐색.
- 비동기 탐색 상태·응답·인증 필요 여부 조회 및 URL 인증정보 마스킹.
- HTTP 영상 형식 확인과 RTSP 프로토콜 응답 확인. 실제 디코딩·코덱 호환성 검증과 구분.
- 로컬 영상 재생 기반 Object/PPE/Pose 분석 및 판정·증거 출력.
- 현장 프레임 수집, 데이터셋 변환·통합, 실패 샘플 추출·분류.
- 320 기본·2×2 타일·640 export 모델의 오프라인 정확도·CPU 지연 비교.
- PyTorch/ONNX 출력 parity 확인, 데이터 split 중복·해시 감사.
- Pose/Fall 단계별 진단, 모의 다채널 수신·장애 복구·종료 시험.
- 안전한 오프라인 회귀 실행 스크립트와 Windows 설치·실행 가이드.

영상 서비스 탐색은 ONVIF Discovery/Profile 구현이 아니다. 오프라인 비교와 모의 다채널 시험은 실제 다채널 장비 성능 시험을 대체하지 않는다.

## 11. 별도 기존 프로젝트: onvision-main

`onvision-main`에는 다음 기능의 별도 구현 코드가 포함돼 있다.

| 영역 | 코드상 기능 |
|---|---|
| 서비스 구성 | FastAPI Backend, Streamlit Frontend, PostgreSQL, Docker Compose |
| NVR·카메라 | 등록·수정·삭제, NVR 입력 연동, 영상 미리보기 |
| 구역 설정 | Polygon ROI, 구역별 감지 기능 연결, margin·임계값 관리 |
| 일반 영상 분석 | 가상펜스 침입, 낙상, PPE, 사람–지게차 충돌위험 |
| 문 개폐 | ArUco 마커 검출, 닫힘 기준 보정, 개폐 상태 안정화 |
| 열화상 | 색상·컬러바·OCR 기반 온도 추정, 구역별 온도·임계값 이벤트 |
| 이벤트 | 시작·진행·종료 lifecycle, 이력 조회, 시험용 임의 이벤트 |
| 마크로버 연동 | 표준 포맷 변환, 이벤트 전송, 진행 알림 간격 제한, 전송 이력 |

이 프로젝트는 현재 `edge_vision` 서버와 별도 서비스다. 일부 모델을 참조하는 것과 별도 서비스 전체의 통합 완료는 다르다. 이번 정리에서는 독립 설치·실행·전체 시험이나 마크로버 실제 전송을 수행하지 않았다.

## 12. 검증 현황과 한계

저장된 `artifacts/distance_policy_safe_regression.json`의 결과:

- 발견: 238개.
- 실행·통과: 229개.
- 네트워크 관련 제외: 9개.
- 실패·오류: 0개.

이는 기존 저장 결과다. 이번 문서 작성에서 시험을 재실행한 결과가 아니며, 이후 추가된 6채널·YouTube·차량·미리보기 기능 전체를 이 수치가 검증했다고 해석하지 않는다. 해당 기능의 개별 테스트 코드는 존재한다.

기존 문서에는 Camera 1~3 HTTP MJPEG 수신, 일부 모델 추론 및 YouTube 첫 프레임 수신 기록이 있다. 과거 단기 연결 기록은 현재 시점의 지속 운영·정확도 검증과 구분한다.

실제 다채널 AI 처리율·CPU·RAM·지연, PPE/Fall 독립 정확도, 운영 MQTT·Alarm, 장기 저장 및 장기 운영 Gate는 미완료다.

## 13. 제품 완성까지 남은 핵심 작업

1. 기준 하드웨어·OS·카메라 Profile과 제품 수용 기준 확정.
2. 실제 4채널 제품 Gate 및 확장 6채널 지속 처리 성능 측정·최적화.
3. PPE·낙상의 독립 GT, 정확도·오경보·연속성 평가.
4. 다채널 Rule→Event→Snapshot/Clip 연결과 실제 전후 시간 검증.
5. 저장기간·용량 제한, 저용량·disk-full·삭제 실패 정책.
6. 구현된 ONVIF Discovery/Profile의 실장비 검증과 제조사·RTSP 호환성 확대.
7. 설치 Setup 및 Camera/AI/Rule/Storage 운영 UI 완성.
8. 운영 MQTT 브로커·Relay/USB 경보 장치 실제 연동.
9. Windows Service, watchdog, backup/restore, diagnostics, 오프라인 업데이트·rollback.
10. HTTPS·RBAC·Secret·Audit·SBOM 등 보안, 장기시험·현장 Pilot·출시 승인.

## 14. 주요 근거

- [서버 진입점 및 실행 경로](src/edge_vision/server.py)
- [다채널 Runtime](src/edge_vision/application_runtime.py)
- [카메라 설정·활성 상한](src/edge_vision/config.py)
- [Web Dashboard 및 API](src/edge_vision/web.py)
- [영상 판정·미검증 상태](src/edge_vision/video_judgment.py)
- [초기 목표 대비 개발 현황: 2026-11-29](docs/DEVELOPMENT_COMPARISON_20261129.md)
- [YouTube 입력](docs/YOUTUBE_CAMERA.md)
- [일반 차량 검출](docs/VEHICLE_DETECTION.md)
- [카메라별 표시 신뢰도](docs/CAMERA_CONFIDENCE.md)
- [표시·로컬 이벤트 정책](docs/CONFIDENCE_DISPLAY_LOCAL_EVENTS.md)
- [원본·결과·예측 쌍 저장](docs/RAW_PREDICTION_PAIR_STORAGE.md)
- [녹화·증거 수신·검수·학습](docs/LOCAL_RECORDING_RETRAINING.md)
- [카메라별 녹화 제어](docs/RECORDING_CONTROLS.md)
- [거리 정책](docs/DISTANCE_POLICY.md)
- [영상 서비스 탐색](docs/VIDEO_DISCOVERY.md)
- [저장 내구성·MQTT·Pose](docs/DURABLE_MQTT_POSE_STATUS.md)
- [별도 OnVision 프로젝트](onvision-main/README.md)
- [기존 오프라인 회귀 결과](artifacts/distance_policy_safe_regression.json)

## 15. 금일 추가 반영: 카메라 능동 연결

- ONVIF WS-Discovery, Media/Media2 프로파일·영상 URI 조회, 구형 GetCapabilities fallback.
- 장치별 연결 후보, 실제 프레임 검증, 정상 연결 기억, 전송·스트림 전환, 프레임 정지 watchdog.
- HTTP 응답 기반 JPEG/MJPEG/MP4/HLS 판별, HTTP Digest, RTSPS 및 FFmpeg 확장 입력 경로.
- 인증 실패 대기, NVR source token 분리, 종료 실패 어댑터 격리, URL 인증정보·query 마스킹.
- Dashboard 연결 진단·ONVIF 탐색과 CLI inspect/probe/register/capabilities.
- camera1~6에 새 연결 정책을 설정하고, camera1~4는 기존 실행 환경의 인증 URL 참조를 사용하도록 반영. 다른 입력·AI·녹화 설정은 보존.
- 실제 카메라 1~4에서 각각 2560×1440 MJPEG 3프레임 수신·디코딩 성공. 별도 운영 서버 재시작·AI·녹화·경보 출력 없음.
- 실제 localhost RTSP TCP/UDP, HLS·H.264·H.265, JPEG/MJPEG/MP4, Digest·SOAP 인증 및 장애 복구 시험 수행.
- 최종 전체 테스트 **309/309 통과**, 오프라인 회귀 **291/291 통과**(localhost 관련 18개는 전체 시험에서 별도 실행), 실패·오류·skip 0개. Dashboard JavaScript 문법 검사 통과.
- 실제 로컬 WS-Discovery는 실행했으나 응답 장치는 0개였다. 제조사별 ONVIF·RTSPS·SDK·장기 다채널 시험은 후속 검증 대상이다.

단계별 실패·수정·재시험과 실행 명령은 [상세 기록](docs/CAMERA_CONNECTION_STAGES.md)에 정리했다. 최초 기록의 229개 통과는 이전 시험이며 이번 최종 결과는 `artifacts/camera_connection_full_tests_261203.log`와 `artifacts/camera_connection_safe_regression_261203.json`을 따른다.

## 16. 메인 콘솔 카메라 사용 설정

GitHub 공개 검증 요약: [verification_261203.json](docs/verification_261203.json).

- 최하단에 등록된 모든 카메라의 TRUE/FALSE 버튼 제공.
- FALSE 카메라는 영상 카드와 미리보기 URL을 생성하지 않으며 하단 관리 목록에서 재활성화 가능.
- 버튼은 카메라 enabled만 저장하고 대상 수신·AI·녹화를 실행 중 변경. 다른 카메라는 계속 동작.
- 저장·모델 준비·Runtime 적용 실패 복구, 반복 ON/OFF 및 전체 OFF 시작 상태 검증.
- 현재 camera1·2·3=false와 camera4·5·6=true 설정은 유지.
- 신규 테스트 12개 통과. 브라우저 도구 오류로 실제 화면 클릭 검증은 미완료이며 HTTP·HTML·JavaScript 검사 결과와 구분.
- 기존 시간 의존 통합 시험의 프레임 주입·완료 대기를 동기화한 뒤 최종 전체 회귀 **321/321 통과**, 실패·오류·skip 0개. 결과: `artifacts/camera_enabled_verification_261203.json`.
- 오프라인 회귀 **302/302 통과**. localhost 관련 19개는 전체 시험에서 실행했으며 결과는 `artifacts/camera_enabled_safe_regression_261203.json`에 기록.

동작과 제한은 [카메라 사용 설정 안내](docs/CAMERA_ENABLED_CONTROLS.md)를 따른다. 이 코드 적용을 위한 최초 서버 재시작 후에는 버튼마다 서버를 재시작할 필요가 없다.
