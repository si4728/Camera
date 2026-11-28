# camera3 추가·수신 검증 — 2026-10-05

사용자의 명시적 승인에 따라 `config/cameras.json`에 camera3를 enabled 상태로 추가했다. 입력은 `http://hanjin.dvrhost.net:84/live/video3.mjpg`이며 camera1의 기존 인증은 런타임 메모리에서만 참조한다. 참조는 camera1 원본 인증 + 동일 http origin/84포트 + camera3의 정확한 path에 한정한다. 다른 path/query/fragment/host/port 및 다른 source ID의 인증은 전달하지 않는다. HTTP redirect 거부를 유지했다. 새 비밀 저장이나 기존 원본 인증 변경은 없다.

camera1/2 항목 및 기존 detection_storage/default recording 설정 보존을 확인했다. 세 카메라 모두 ai_fps=10/display_fps=15, video_judgment 활성 설정이다. 공통 image/annotated/raw/prediction/Unknown 저장은 ON, 진단 전체 프레임은 OFF이며 cooldown 30초/minimum interval 5초를 유지했다. camera3 녹화 override는 camera1의 유효 옵션을 복제했고 OFF/300초다. 카메라별 ID와 저장 경로 scope는 분리된다. camera3에 다른 카메라의 ROI 좌표를 임의로 복사하지 않았다.

정식 실행 권한으로 승인된 camera3 URL 한 프레임/5초 timeout 수신만 수행했다. 2560×1440 MJPEG, 0.5071초, 성공. `analysis/camera3_mjpeg_probe_20261005/summary.json`과 `first_frame.jpg` 참조. 소스를 닫았고 다른 카메라 탐색이나 운영 Web listener/경보/장치 실행은 하지 않았다. 운영 서버는 자동 재시작하지 않았다.

세 camera 등록/schema load, 정확한 승인 auth 범위, mock camera3 source 실패 중 camera1/2 판단 지속, raw 이미지와 녹화 저장 scope 독립, 모델/소스 cleanup 및 event 미생성을 검증했다. fixture의 녹화 ON은 임시폴더 격리 시험이며 실제 config 녹화 OFF와 구분한다. 전체 안전 회귀 `analysis/camera3_stage_20261005`: 166개 통과, 실패/오류 0, 네트워크 시험 7개 제외.

한 프레임 수신 성공은 세 카메라 동시 AI 처리량이나 Fall/PPE 현장 정확도 검증이 아니다. Fall 제품 정의와 운영 판정 변경은 계속 답변 대기 상태다. 기존 모델과 주요 보안 설정을 변경하지 않았다.
