# camera2 입력 검증 — 2026-10-05

최신 사용자 경로 수정과 기존 인증 참조 승인에 따라 camera2는 `http://hanjin.dvrhost.net:84/live/video2.mjpg`로 설정했다. camera1 `/live/video1.mjpg`와 독립 ID, 설정, 녹화 저장 영역을 유지한다. 두 입력 모두 enabled이며 녹화는 기존 설정대로 OFF / 기본 300초다. 설정에는 인증을 저장하지 않았다.

기존 camera1 인증은 camera2의 위 정확한 경로와 동일 origin에 한해서 메모리 참조한다. 다른 경로, origin, query에는 전달하지 않는다. HTTP MJPEG와 새 MP4 어댑터 모두 redirect를 거부한다.

정식 실행 권한 심사를 거친 한 프레임 검증: 2560×1440 MJPEG, 0.4075초, 성공. `analysis/camera2_mjpeg_probe_20261005_run2/summary.json`과 `first_frame.jpg`를 보존했다. 첫 시도는 보고 스크립트의 잘못된 Frame 필드 접근으로 실패한 기록이며 네트워크 실패가 아니다. 검증 세션은 종료했다. 운영 Web 서버나 장치 제어는 실행하지 않았다.

안전 회귀 142개 통과, 실패/오류 0. 네트워크 테스트 7개 제외. `analysis/camera2_mjpeg_stage_20261005` 참조. 영상 판단 저장, 두 카메라 격리, disabled 입력 대기, auth 제한, 유한 MP4의 PTS·EOF·임시파일 정리를 포함한다.

이전 요청 중 작성한 HTTP MP4 어댑터는 보존했다. 64MiB/30초 제한, MP4 컨테이너 확인, 임시파일 decode, 미디어 PTS와 실시간 pacing, EOF 시 자동 재연결 없음이다. 실제 MP4 URL에는 접속하지 않았고 현재 카메라는 MJPEG 경로를 사용한다. 이 어댑터의 운영 정확도나 장기 안정성을 주장하지 않는다.

드럼 후보와 Fall 원인 분석은 `DRUM_AND_FALL_STAGE_DIAGNOSIS.md` 참조. 현 Fall 평가는 0/6 그대로다. 드럼 5개 후보는 사람 전체 GT 검토 전 학습에 투입하지 않았다.
