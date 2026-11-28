# Product Specification

상태: 4채널 M1 승인 대기  
기준일: 2026-10-19

정본 계획서는 `..\AI_Edge_Vision_Server_4CH_Development_Plan_v3.md`이며, 본 문서의 기존 4/8채널 혼합 표현은 4채널 기준으로 해석한다.

## 확정된 개발 기준선

| 항목 | 기준선 |
|---|---|
| 제품 형태 | x86-64 Edge Appliance 소프트웨어 |
| 입력 | Generic RTSP(RTSP/RTSPS 예정), HTTP/HTTPS MJPEG, ONVIF Discovery/Profile |
| 필수 Codec | H.264 |
| 1차 SKU | 최대 4채널 고정; 8/16채널은 후속 제품 |
| AI 처리율 목표 | 채널당 5 FPS |
| 관리 | HTTPS Web UI |
| 저장 | Event Snapshot, Pre 5초/Post 10초 Clip |
| 외부 연동 | Versioned REST, MQTT, Relay/USB Alarm |
| 배포 | 폐쇄망 오프라인 설치·업데이트 지원 |

## M1 미결정 항목

실측 또는 사업 결정 없이 임의 확정하지 않는다.

- 기준 CPU/RAM/SSD, OS 및 지원 종료일
- Native Service/Container 배포 방식
- 브라우저/네트워크/동작온도/전원복구 사양
- RTSP TCP/UDP 및 H.265 지원 범위
- 기준 카메라/VMS 및 Alarm 장치
- PPE 세부항목, Fall 확정시간, Object 기본 Class·추가 Model 연결정책 및 충돌위험 포함 여부
- AI 정확도/오탐 목표와 Pilot 장소
- 보존기간, 출시일, 인력과 예산

## 현재 개발 환경 관찰

- Windows, Python 3.14.6
- FFmpeg 8.0.1 사용 가능
- Camera 1 HTTP MJPEG 2560×1440 실시간 프레임 수신 확인

## 입력 Protocol 선택

Camera 설정의 단일 `stream_url` Scheme에 따라 Adapter를 자동 선택한다.

| Scheme | Adapter | 현재 상태 |
|---|---|---|
| `rtsp://` | FFmpeg/FFprobe decode | 구현, 실카메라 검증 대기 |
| `http://`, `https://` | Native HTTP multipart MJPEG | 구현, Camera 1 검증 완료 |

두 입력은 동일한 `FrameSource` 계약과 Stream Worker/Supervisor를 사용하므로 이후 AI·Rule·Event 계층은 입력 Protocol을 구분하지 않는다.
- `ai-edge-server`와 `onvision-main` 소스 및 YOLOX/PPE/Object/Pose 모델 존재. CPU 제품 기준 재사용성은 검증 필요
- Camera 1 HTTP MJPEG는 검증했으며 Camera 2 RTSP는 동일 LAN/VPN 접속 후 확인 필요
