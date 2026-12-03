# 카메라 능동 연결: 단계별 구현·시험 기록

- 작성일: 2026-12-03 (Asia/Seoul)
- 목적: 서로 다른 카메라의 연결 정보를 확보하고, 실제 영상을 검증한 뒤 정상 경로를 선택·복구한다.
- 작업 방식: 단계별 구현 → 직접 시험 → 실패 원인 점검·수정 → 재시험 → 다음 단계 진행.
- 적용 범위: `edge_vision`. 별도 `onvision-main` 서비스는 변경하지 않았다.

## 1. 반영한 단계

| 단계 | 구현 | 직접 시험 및 개선 |
|---|---|---|
| 1. ONVIF·후보 설정 | WS-Discovery, 직접 서비스 주소, Media/Media2 프로파일·URI 조회, 기존 GetCapabilities fallback, 환경변수 인증 참조, 후보 스키마 | Media/Media2·WS-Security digest·부분 프로파일 실패·인증 실패·실제 localhost HTTP Digest 왕복 시험. 인증 실패 응답 정리 경고 수정 후 재시험 |
| 2. 연결 선택·복구 | 실제 프레임 검증, TCP/UDP 후보 전환, 정상 경로 기억, 프레임 정지 watchdog, bounded pump, 종료 실패 격리, 상태·오류 코드 | 잘못된 영상·정지·순서 오류·후보 전환·재연결·종료·스레드 누적 방지 시험. 인증 오류는 무한 재시도하지 않고 auth_required 상태로 대기 |
| 3. 입력 확장 | HTTP 응답 기반 JPEG/MJPEG/MP4/HLS 선택, HTTP Digest, RTSPS·RTMP/RTMPS·SRT·UDP/RTP FFmpeg 경로, TLS 검증 옵션, 코덱·해상도 확인 | 실제 localhost RTSP TCP/UDP H.264, HTTP HLS H.264, H.265 디코딩, 확장자 없는 MP4, JPEG polling, MJPEG, Digest 및 정지 복구 시험 |
| 4. 사용·점검 흐름 | Dashboard 연결 진단, ONVIF 탐색, 비동기 API, FFmpeg 기능 조회, 검증 성공 후 등록하는 CLI | 실제 localhost API 202 응답·결과 조회, 중복 진단 제한, 입력·출처 검증, 실패 시 설정 불변, 기존 설정 보존, NVR 채널 분리 시험 |

1단계 초기 관련 시험은 25개, 실제 인증 왕복을 포함한 재시험은 26개를 통과했다. 응답 정리 보완 후 핵심 12개를 다시 통과했다. 2단계 종료·격리 보완 후 관련 29개, 3단계 입력 회귀 21개 및 실제 프로토콜 5개, 4단계 관련 41개 시험을 통과한 뒤 후속 점검으로 진행했다. 이후 추가 시험을 포함한 최종 전체 결과는 아래 기록을 따른다. 각 회귀 묶음은 중복되므로 합산하지 않는다.

## 2. 점검 중 발견해 수정한 주요 문제

1. **RTSP FFmpeg 옵션 오류**: 실제 RTSP fixture에서 기존 `rw_timeout`이 거부되는 것을 재현했다. RTSP/RTSPS에는 `timeout`, 다른 입력에는 `rw_timeout`을 사용하도록 분리한 뒤 실제 TCP·UDP 디코딩을 통과했다.
2. **Windows HTTP 블로킹 읽기 종료**: 정지한 영상에서 응답 close만으로 읽기 스레드가 즉시 끝나지 않는 것을 재현했다. 실제 소켓 읽기 timeout을 watchdog과 맞추고 종료 시 shutdown을 시도하도록 수정해 재시험했다.
3. **인증 오류 반복**: 같은 계정을 모든 전송 방식으로 반복하지 않으며 Worker는 `auth_required`에서 대기한다. 계정 수정 후 서버 재시작 또는 카메라 재적용이 필요하다.
4. **NVR 채널 혼합**: ONVIF 응답에 서로 다른 영상 source token이 있으면 임의로 전환하지 않고 명시적인 채널 선택을 요구한다.
5. **응답 형식 판별**: 관리 HTML을 영상으로 취급하지 않는다. 관리형 입력은 `.mp4` 확장자에만 의존하지 않고 응답을 확인한다. MP4 응답을 재사용해 형식 확인 때문에 같은 파일을 두 번 요청하지 않는다.
6. **조회 시간·크기 제한**: ONVIF 요청과 응답 읽기에 총 시간 예산과 XML 크기 제한을 적용한다. MP4도 chunk 단위로 전체 다운로드 시간을 확인한다.
7. **오프라인 시험 분류**: 기존 localhost 미리보기 시험이 오프라인 제외 목록에 빠져 있던 것을 확인해 분류를 수정했다. 해당 시험은 네트워크를 허용한 전체 시험에서 실제 실행한다.

## 3. 현재 로컬 설정 적용

기존 `config/cameras.json`의 camera1~camera6에 `connection.enabled=true`를 반영했다. 카메라 URL, 활성 상태, AI 설정, 녹화 ON/OFF·FPS 및 다른 정책은 보존했다.

camera1~camera4는 기존 실행 파일이 주입하는 `EDGE_LOCAL_CAMERA_URL`을 `credential_url_env`로 참조한다. 비밀번호를 새 코드나 설정에 복사하지 않는다. 이 URL의 인증정보는 scheme·host·port가 같은 출처에만 적용한다. camera5·camera6에는 이 인증 참조를 넣지 않았다.

실행 중인 운영 서버는 재시작하지 않았다. 새 Runtime과 Dashboard는 다음 정상 재시작 때 적용된다. 코드와 설정을 시작 시 읽는 구조이며 이번 작업에서 hot reload 기능을 추가한 것은 아니다.

## 4. 설정 예시

### ONVIF 장치

```json
{
  "id": "gate-camera",
  "name": "출입구",
  "stream_url": "",
  "enabled": true,
  "connection": {
    "enabled": true,
    "onvif_url": "http://192.168.0.20/onvif/device_service",
    "username_env": "GATE_CAMERA_USER",
    "password_env": "GATE_CAMERA_PASSWORD",
    "validation_frames": 2,
    "read_timeout_seconds": 15,
    "attempt_timeout_seconds": 30,
    "refresh_seconds": 300
  }
}
```

계정 변수는 실행 환경에서 주입한다. NVR에 영상 source가 여러 개면 `inspect`로 확인한 `onvif_source_token`을 추가한다. 직접 서비스 주소 등록은 자동 탐색이 닿지 않는 VLAN·VPN 장치에도 사용할 수 있다.

### 수동 후보가 있는 장치

```json
{
  "id": "yard-camera",
  "name": "작업장",
  "stream_url": "rtsp://192.168.0.30/main",
  "connection": {
    "enabled": true,
    "username_env": "YARD_CAMERA_USER",
    "password_env": "YARD_CAMERA_PASSWORD",
    "transport_fallback": true,
    "candidates": [
      {"url": "rtsp://192.168.0.30/sub", "transport": "tcp", "media": "auto", "label": "Sub Stream"},
      {"url": "http://192.168.0.30/video.mjpg", "media": "mjpeg", "label": "MJPEG"}
    ]
  }
}
```

후보는 동일한 카메라·시야여야 한다. 현재 정책은 카메라의 코덱·해상도 설정을 변경하지 않고, 장치가 이미 제공하는 후보를 선택한다. 보안 입력에서 평문 입력으로의 전환은 기본 거부하며 `allow_insecure_fallback`을 명시한 경우에만 허용한다.

`media`는 `auto`, `mjpeg`, `mp4`, `ffmpeg`를 지원한다. HLS는 HTTP/HTTPS 주소로 사용한다. 제조사별 URL을 아는 장치는 수동 후보로 등록할 수 있다. 임의 계정 대입이나 제조사 경로 무차별 추측은 하지 않는다.

## 5. CLI

프로젝트 루트에서 실행한다.

```powershell
# 설치된 FFmpeg의 실제 기능 확인
..\Scripts\python.exe -B -m edge_vision.camera_connect capabilities

# ONVIF 장치 탐색. 다중 NIC 환경에서는 해당 인터페이스 IPv4를 지정한다.
..\Scripts\python.exe -B -m edge_vision.camera_connect discover --interface 192.168.0.10 --timeout 2

# 서비스 주소로 프로파일·영상 source 확인
..\Scripts\python.exe -B -m edge_vision.camera_connect inspect --device-url http://192.168.0.20/onvif/device_service --username-env GATE_CAMERA_USER --password-env GATE_CAMERA_PASSWORD

# 검증 성공 후 설정 저장. 신규 장치는 기본 비활성 등록이다.
..\Scripts\python.exe -B -m edge_vision.camera_connect register --camera-id gate-camera --name 출입구 --onvif-url http://192.168.0.20/onvif/device_service --username-env GATE_CAMERA_USER --password-env GATE_CAMERA_PASSWORD

# 기존 카메라의 단기 연결 확인
..\Scripts\python.exe -B -m edge_vision.camera_connect probe --camera-id gate-camera
```

`register --activate`는 성공 후 활성 설정을 저장하며 활성 카메라 상한을 먼저 검사한다. 실행 중 서버에 카메라를 hot add하지 않는다. 기존 카메라 ID로 등록하면 연결 정책을 교체하므로 필요한 후보·인증·source token을 함께 지정한다. `--credential-url-env`로 기존 인증 URL 환경변수 참조를 사용할 수도 있다.

정상 경로 기억은 현재 Worker가 유지되는 동안 적용한다. 서버 재시작 후 성공 경로를 디스크에서 복구하는 기능은 이번 범위에 포함하지 않았다. ONVIF 프로파일은 기본 300초 동안 재사용하며 전체 후보 실패 시 다음 시도에서 재조회한다.

## 6. Dashboard와 API

- 카메라 카드의 **연결 진단**: 실제 프레임 수신을 별도로 짧게 시험한다.
- **연결 경로**: 현재 관리형 Worker가 선택한 출처와 전송 방식을 표시한다.
- **ONVIF 카메라 탐색**: 클릭한 경우에만 WS-Discovery를 실행한다.
- `GET/POST /api/v1/cameras/{id}/connection`: 진단 시작 및 결과 조회.
- `GET/POST /api/v1/onvif/discovery`: ONVIF 탐색 시작 및 결과 조회.

진단은 한 번에 한 작업만 실행한다. 카메라 스트림을 추가로 짧게 열기 때문에 동시 연결 수 제한이 있는 장치는 운영 중 진단이 거부될 수 있다. 진단 결과는 메모리에 보존하며 서버 재시작 시 초기화된다. 계정·토큰·URL query는 공개 결과에서 제거한다.

## 7. 직접 검증 결과

### 실제 카메라 1~4

- 저장된 URL만 사용한 최초 접속: 네 대 모두 인증 필요로 분류.
- 기존 `start_run.cmd`의 인증 URL 참조를 메모리에서만 사용한 재접속: **네 대 모두 성공**.
- 정책 적용 후 재검증: 각 카메라에서 **2560×1440 MJPEG 3프레임** 수신·디코딩 성공.
- AI, 녹화, 이벤트·경보 출력을 실행하지 않았으며 운영 서버를 재시작하지 않았다.
- 이 결과는 순차 단기 연결 시험이다. 동시 다채널 수신·지속 FPS·AI 처리 성능을 의미하지 않는다.

인증 참조 시험은 실행 파일을 실행하지 않고 지정된 URL 대입문만 읽는다. 명령문 평가·계정 출력·비밀번호 저장은 하지 않는다.

### 로컬 실제 프로토콜 시험

- 자체 RTSP/RTP fixture → 실제 FFprobe/FFmpeg → RGB24: TCP·UDP 모두 성공.
- 실제 HTTP 서버 → HLS H.264, MP4 H.265 → FFmpeg 디코딩 성공.
- JPEG polling, multipart MJPEG, 확장자 없는 MP4 성공.
- SOAP WS-Security 및 HTTP Digest, HTTP 영상 Digest 인증 성공·실패 처리 확인.
- HTTP 정지·잘못된 프레임·관리 HTML·스레드 종료·후보 전환 및 NVR 채널 선택 검증.
- 실제 로컬 인터페이스 WS-Discovery 실행: 응답 장치 0개. 실장비 ONVIF 호환성을 입증하는 결과는 아니다.

### 회귀시험

최종 전체 시험은 **309개 실행·309개 통과, 57.917초**, 오프라인 회귀는 **309개 발견 중 291개 실행·291개 통과, localhost 관련 18개 제외**다. 전체 시험은 제외된 localhost 시험도 실행했으며 실패·오류·skip은 0개다. JavaScript 문법 검사와 `git diff --check`도 통과했다.

실행 결과는 다음 파일에 기록한다.

- `artifacts/camera_connection_full_tests_261203.log`
- `artifacts/camera_connection_safe_regression_261203.json`
- `artifacts/camera_connection_live_authenticated_261203.json`
- `artifacts/camera_connection_verification_261203.json`

오프라인 결과의 `not_run_live`는 해당 오프라인 실행만 설명한다. 별도 실제 카메라 단기 시험과 혼동하지 않는다.

```powershell
..\Scripts\python.exe -B -m unittest discover -s tests -t . -v
..\Scripts\python.exe -B scripts\run_safe_regression.py --output artifacts\camera_connection_safe_regression_261203.json
..\Scripts\python.exe -B -m unittest tests.test_camera_connection_loopback tests.test_protocol_loopback -v
```

## 8. 다음 실장비 검증 단계

이번에 완료한 것은 연결 계층 구현과 위 범위의 시험이다. 다음 항목은 실장비·프로토콜 자료가 필요하며 완료로 표시하지 않는다.

1. 제조사·모델·Firmware별 ONVIF Media/Media2, 실제 RTSPS·인증서, RTSP HTTP/HTTPS 터널링 시험.
2. 실제 RTMP/RTMPS·SRT·UDP/RTP 장비 호환성. 현재는 FFmpeg 라우팅과 설치본 기능 조회를 제공하며 모든 입력을 실장비로 검증한 것은 아니다.
3. 네트워크 단절·카메라 재부팅·주소 변경·NVR 연결 제한의 복구 시간과 장시간 다채널 시험.
4. WebRTC의 장치별 signaling, 제조사 SDK·P2P 전용 카메라 어댑터. 범용 URL만으로 연결할 수 있다고 가정하지 않는다.
5. 다른 호스트·외부 프록시 주소를 반환하는 ONVIF 장비의 명시적 연결 정책. 현재 응답 endpoint와 stream URI는 기본적으로 동일 장치 host만 허용한다.

## 9. 공식 명세 참고

- [ONVIF Profile T](https://www.onvif.org/profiles/profile-t/)
- [ONVIF Media2 WSDL](https://github.com/onvif/specs/blob/development/wsdl/ver20/media/wsdl/media.wsdl)
- [ONVIF Media WSDL](https://github.com/onvif/specs/blob/development/wsdl/ver10/media/wsdl/media.wsdl)
- [FFmpeg Protocols](https://ffmpeg.org/ffmpeg-protocols.html)
