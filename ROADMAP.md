# 단계별 개발 실행계획

> 2026-10-19부터 1차 출시 기준은 최대 4채널이다. 상세 일정과 Gate는 `..\AI_Edge_Vision_Server_4CH_Development_Plan_v3.md`를 정본으로 사용하며 기존 8채널 목표는 후속 제품으로 이동한다.

## 진행 현황

| 단계 | 상태 | 이번 구현 산출물 | Gate |
|---|---|---|---|
| Phase 0 현행 분석·요구 확정 | 조건부 완료 | Current Architecture, Gap, 요구사항, 사양 결정표 | M1 외부 결정 대기 |
| Phase 1 Platform Foundation | 진행 중 | Camera Registry, Stream Worker, Frame Broker, Health, 자동시험 | M2 실제 4채널 H.264 24시간 시험 대기 |
| Phase 2 AI·ROI·Rule | 진행 중 | CPU Model Registry, 기능별 1:N Model Binding, Forklift/Person Object 추론, Polygon ROI, IoU Tracking, 근접위험 Rule, Class별 Web Overlay | M3 PPE/Fall 통합과 Object 현장 정확도 시험 대기 |
| Phase 3 Event·Storage·Web | 진행 중 | SQLite Event DB, Live/Event Dashboard, 증거 Snapshot, Pre/Post MP4 Clip, Polygon ROI 설정·영속화 구현 | M4 저장공간 정책/RBAC/기타 설정 UI 대기 |
| Phase 4 Interface·Security | 대기 | REST/MQTT/Alarm, HTTPS, Audit, SBOM | M5 |
| Phase 5 Reliability·Update | 대기 | Watchdog, Backup, Update/Rollback, Diagnostics | M6 |
| Phase 6 System Verification | 대기 | 4채널/72시간/7일/AI 검증 | M7 |
| Phase 7 Field Pilot·Release | 대기 | 30일 Pilot, RC2, 매뉴얼, 출시심사 | M8 |

## Phase 1 남은 작업

1. 기준 카메라와 자격정보를 확보하여 FFmpeg RTSP Adapter를 실증한다.
2. ONVIF 장치 탐색/Profile 조회 Adapter를 선정한다.
3. TCP/UDP, Main/Sub Stream 호환성 매트릭스를 작성한다.
4. 4채널 장기 스트림 및 네트워크 장애 복구시험으로 M2를 판정한다.

2026-10-19 실행 현황은 `docs/FOUR_CHANNEL_STAGE_STATUS.md`를 따른다. 4채널 Runtime
모의시험은 통과했고 실제 Camera 1~3 동시 연결도 성공했으나, Camera 4 부재와 실제
수신 FPS 미달로 M2는 아직 통과하지 않았다.

각 Phase는 자동시험, 로그, 보안 기본값 및 문서 갱신을 완료 조건으로 한다.
