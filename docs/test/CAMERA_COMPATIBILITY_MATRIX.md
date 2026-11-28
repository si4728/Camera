# Camera Compatibility Matrix

민감한 접속 URL과 자격정보는 이 문서에 기록하지 않는다.

| ID | Host | Input | Codec | Resolution | Auth | 연결 | Frame 수신 | 자동 Worker | 시험일 | 비고 |
|---|---|---|---|---|---|---|---|---|---|---|
| camera1 | hanjin.dvrhost.net:84 | HTTP multipart MJPEG | MJPEG | 2560×1440 | Basic | Pass | Pass | Pass | 2026-09-22 | Dashboard/Health/Snapshot E2E Pass |
| camera2 | 192.168.1.191:554 | RTSP/TCP | 미확인 | 미확인 | URL credential | Blocked | 미실행 | 미실행 | 2026-09-22 | 개발 PC에서 TCP/554 timeout, 동일 LAN/VPN 확인 필요 |
| camera1~3 | hanjin.dvrhost.net:84 | HTTP multipart MJPEG | MJPEG | 2560×1440 | camera1 기준 동일 origin 참조 | Pass | Pass | Pass | 2026-10-19 | 3채널 동시 streaming/reconnect 0; 약 25초 수신 FPS 1.68/2.72/0.80으로 15FPS Gate 미달 |
| camera4 | 미제공 | 미확인 | 미확인 | 미확인 | 미확인 | Pending | 미실행 | 미실행 | 2026-10-19 | 4채널 Gate를 위해 정확한 장비·URL·Profile 필요 |

## Camera 1 관찰 결과

- DNS 및 TCP/84 연결 성공
- HTTP 200, `multipart/x-mixed-replace` 응답 확인
- 직접 3-frame decode 성공
- Stream Supervisor 3초 실행: 14 frames 수신, 재연결 0, 정상 종료
- 소비자를 연결하지 않은 capacity 2 queue에서 12 frames drop은 최신 프레임 우선 정책에 따른 예상 결과
- Local Dashboard HTTP 200, Worker `streaming`, JPEG Snapshot 380,649 bytes 종단 간 확인
- Live 영상과 ROI Canvas 동시 출력, 정규화 Polygon 저장/조회 종단 간 확인

## 미검증

- 장기운전 및 네트워크 단절/복구 p95
- 실제 Display/AI 소비자 연결 시 FPS와 drop
- 카메라 시간, Main/Sub Stream, ONVIF, RTSP 지원 여부
- 동시 4/8채널 CPU/RAM/대역폭

## Camera 2 확인 필요

- 개발 PC가 Camera 2와 동일한 `192.168.1.0/24` LAN 또는 해당 망의 VPN에 연결되어야 한다.
- TCP/554 접근이 확인된 후 Codec/해상도/FPS, 인증, Frame 수신 및 재연결 시험을 수행한다.
- 입력 시 흔한 `rstp\://`, `rstp://`, `rtsp\://` 표기는 `rtsp://`로 자동 정규화한다.
