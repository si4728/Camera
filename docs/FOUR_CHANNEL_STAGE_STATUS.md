# 4채널 개발 단계 실행 현황

기준일: 2026-10-19  
정본: `..\..\AI_Edge_Vision_Server_4CH_Development_Plan_v3.md`

## P0 — 4채널 코드 기준선

상태: **로컬 구현 완료 / M1 외부 결정 일부 대기**

- 활성 Camera 상한을 4대로 고정했다.
- 다섯 번째 활성 Camera 저장은 기존 설정을 변경하지 않고 거부한다.
- 비활성 예비 Camera 설정은 허용한다.
- 기본 및 Camera 1~3의 AI FPS를 5로 정렬했다.
- Event Clip 기본값을 Pre 5초/Post 10초로 정렬했다.
- 대상 회귀 22개가 통과했다. 이후 1280×720 처리까지 반영한 전체 기준은
  P2-A의 216개 회귀시험 결과로 갱신했다.

M1에 남은 입력은 Camera 4, 기준 판매 H/W·OS, PPE/Fall 수용값, 보존 용량,
MQTT/Alarm 장치다. 보안 구현은 계획대로 P7까지 보류한다.

## P1-A — 4채널 Runtime 모의시험

상태: **통과**

- 4개 Camera 각각 Source/Broker/Worker/Recorder/Judgment를 생성했다.
- 각 채널은 Object/PPE/Pose 가짜 Model 3개씩 총 12개를 독립 소유했다.
- 모든 채널이 5 AI FPS 주기(`period=0.2`)로 판단 결과를 생성했다.
- 종료 시 Source 4개와 Model 12개가 모두 닫혔다.
- 기존 4/8채널 Stream 장애격리 시험과 함께 3개 시험이 통과했다.

이 시험은 실제 Codec·네트워크·ONNX CPU 부하를 대표하지 않는다.

## P1-B — 실제 Camera 1~3 동시 수신

상태: **연결 통과 / 성능 Gate 미달 / 4번째 입력 대기**

시험 조건:

- 구성: 등록된 Camera 1~3 동시 HTTP multipart MJPEG
- AI Worker: OFF — 순수 수신 기준
- 측정: 5초 간격 6회, 약 25초 증가량
- Snapshot: 각 채널 JPEG 저장 및 OpenCV 재디코딩
- 운영 Listener와 모든 Source는 시험 후 종료

| Camera | 상태 | 해상도 | 증가 Frame | 추정 수신 FPS | 재연결 | 오류 |
|---|---|---:|---:|---:|---:|---|
| camera1 | streaming | 2560×1440 | 42 | 1.68 | 0 | 없음 |
| camera2 | streaming | 2560×1440 | 68 | 2.72 | 0 | 없음 |
| camera3 | streaming | 2560×1440 | 20 | 0.80 | 0 | 없음 |

- Working Set: 212.2MB
- Private Memory: 729.8MB
- Snapshot 크기: camera1 365,844 / camera2 444,349 / camera3 439,353 bytes
- 산출물: `artifacts/four_channel_stage_20261019/*_snapshot.jpg`

AI 소비자가 없는 bounded broker의 Drop 누적은 latest-frame queue 동작에 따른 것으로,
AI 대상 frame drop Gate와 동일하게 해석하지 않는다. 반면 수신 FPS는 4채널 계획의
입력 15FPS 기준보다 낮아 성능 통과로 표시하지 않는다. 장치가 실제로 제공하는 FPS,
동일 원격 DVR의 동시 전송 한계, 네트워크 상태를 추가 확인해야 한다.

## 다음 순서

1. Camera 4의 정확한 URL·제조사·모델·Firmware·Stream Profile 확보.
2. Camera 1~4의 설정 FPS와 실제 제공 FPS 확인.
3. 실제 4채널 수신 전용 1시간 Benchmark.
4. 통과 후 Object AI 5FPS를 켠 4채널 1시간 Benchmark.
5. ONVIF Discovery/Profile 구현과 RTSP H.264 실제 장비 시험.

## P2-A — 1280×720 AI 처리 기준 적용

상태: **해상도 정규화 통과 / 3채널 AI 성능 Gate 미달**

- Camera별 AI 목표를 1280×720, 16:9로 설정했다.
- 1024×768 등 16:9가 아닌 AI 목표는 설정 검증에서 거부한다.
- 원본보다 작은 Frame은 확대하지 않는다.
- 2560×1440 입력은 crop·왜곡 없이 1280×720 JPEG로 축소한 뒤
  Object/PPE/Pose 및 Event 증거 경로로 전달한다.
- Web status에 source 해상도, AI 목표 및 실제 처리 해상도를 분리 표시한다.
- 정상 RGB/JPEG 입력을 사용하는 전체 216개 회귀시험이 통과했다.

실제 Camera 1~3에서 모두 source 2560×1440 → processing 1280×720을 확인했다.
그러나 현재 채널별 Object/PPE/Pose 모델 중복 로드·동시 실행 구조에서는 추론 시간이
camera1 2,569ms, camera2 2,137ms, camera3 2,955ms였고 Working Set은 약 1,610MB였다.
따라서 채널당 5FPS Gate를 통과하지 못했다. 다음 구현 우선순위는 4채널 공유 모델
인스턴스와 CPU inference scheduler이며, 단순 해상도 축소만으로 성능 통과를 주장하지 않는다.

원격 DVR는 여전히 2560×1440을 전송하므로 네트워크와 최초 JPEG decode 비용은 줄지 않는다.
장비가 제공하는 1280×720 Sub Stream URL로 전환해야 전체 입력 부하가 감소한다.

