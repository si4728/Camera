# 로컬 개발 완료 기준과 승인 경계

> 2026-10-19 이후 제품 Gate는 `..\..\AI_Edge_Vision_Server_4CH_Development_Plan_v3.md`의 4채널 기준을 따른다. 아래 4/8채널 및 8채널 표현은 과거 시험 범위 기록이며 출시 기준이 아니다.

기준일: 2026-10-05. 정본은 `requirements/PRODUCT_REQUIREMENTS.md`,
`requirements/GAP_ANALYSIS.md`, `test/TEST_PLAN.md`와 상위 개발 범위·제품화 계획서.
문서의 완료 표시보다 실제 코드·자동시험·실장비 증거를 우선한다.

사용자 지시: 개발·테스트·오류 수정·재검증·문서화를 단계별 재확인 없이
자동화한다. 단, 개발 완료 전 보안 코드·설정은 현 상태로 유지한다.
이 지시는 운영 장치 작동·외부 공유·설치·배포 승인이 아니다.

|범위|현재 증거/남은 작업|시험 가능한 완료 기준|경계/필요 입력|
|---|---|---|---|
|사람/지게차 비교|320 RGB, 선택형 2×2 타일, 기존 320 학습 가중치의 640 export 비교 자동화|72개 현재 회귀시험, 667장 전체 평가, 모델·데이터 해시, parity·과거 결과 재현, 크기별 GT/FP 집계, 반복 지연 원자료|정확도·오경보 목표는 미승인; 같은 시험 세트의 threshold 선택을 출시 승인으로 쓰지 않음|
|CAM-01/STR-01/02|설정 저장·Stream Worker·재연결·bounded broker·HTTP/RTSP adapter 구현; adapter 생성 예외 복구 수정|가짜 소스/loopback 및 4/8채널 장애격리·제거·종료 회귀시험; 장비별 RTSP TCP/UDP·codec·재연결 p95≤30초 검증은 별도|운영 카메라 접근 승인, 장치/firmware·네트워크 정보 필요|
|CAM-02 ONVIF|미구현|모의 Discovery/Profile 응답 계약·오류 시험 후 장비 호환성 검증|선정 SDK/adapter·프로파일 요구 결정 및 장비 승인 필요|
|AI-PLAT/AI-01/02/03|CPU 모델 계약·버전/rollback·공유 추론/ROI 구현; PPE/Fall와 복수 모델 fusion 미통합|CPU 모델 전처리·class mapping·호환성, 공통 결과 1회 추론, 각 pipeline 양/음성 fixture 회귀시험|PPE 항목·Fall 확정 시간·class/fusion 정책·승인 모델/라이선스 필요|
|EVT-01/02 MED-01|추적·근접 Rule·SQLite·JPEG·MP4 구현; 보존/용량 정책 미완료|dedup/persistence/re-alarm·상태·미디어 회귀시험; 향후 보존기간/용량/삭제실패/disk-full 모의시험|보존기간/용량/삭제 우선순위 필요. 구현 기본 clip 3초/3초와 제품안 5초/10초 차이는 정책 결정 항목|
|WEB-01|Live/ROI/최근 Event UI 구현; Setup/상세 설정 미완료|모의 저장소·입력 검증·상태와 API/UI 통합시험|최종 설정 항목·워크플로 결정 필요; 보안/RBAC 변경은 현재 보류|
|EXT-01|일부 versioned local 조회 API; MQTT/Alarm 미완료|허용된 명세 확정 후 mock broker/relay로 schema·재시도·dedup 시험|전송 schema·QoS·alarm fail-safe 결정 필요. 실제 relay/경보 실행 별도 승인|
|REL-01/OPS-01|health/backoff 구현; watchdog/backup/diagnostics/update 미완료|모의 장애·복구, 임시 경로 backup/restore 무결성, rollback 시험|service/container·OS·업데이트 정책 입력. Signed update는 보안 보류와 연결|
|SEC-01|현 상태 유지|이번 작업에서 보안 코드/설정 수정 없음|HTTPS/RBAC/Secret/Audit 등은 사용자 보류 해제 전 진행 금지|
|M2/M6/M7/M8|다채널 benchmark·72시간/7일 endurance·30일 pilot·출시 승인 미완료|기준 장비에서 동시채널 CPU/RAM/p95/drop·장기 안정성·현장 AI 수용 기준 기록|기준 H/W, 4/8채널 구성, 운영 승인·현장·수용 목표 필요|

## 자동 실행 경로

`training/cpu/validate_offline_comparison.py`가 안전한 기존/신규 unit test,
오프라인 export·parity·전체 평가·일관성 gate를 한 명령으로 순차 실행한다.
오류는 비정상 종료 코드와 로그로 남기며 원본/기존 출력은 보존한다.
신규 비교마다 새 출력 경로를 사용한다. 자세한 명령·측정 범위는
`training/cpu/COMPARISON.md`를 참조한다.

모의 다채널 범위·실제 발견한 factory 생성 실패 복구 수정은
`test/MOCK_MULTICHANNEL.md`에 기록한다. 실제 장비/AI 다채널 성능의 대체 증거가 아니다.

## 수치 해석

초기 분석의 strict FN 36은 매칭 person IoU<0.10이고 low-IoU 8은
0.10≤IoU<0.50이다. TP 기준 IoU≥0.50의 성능 표에서 FN은 두 집합을 합친
44개(36+8)다. 각 GT는 하나의 상태만 가지므로 중복 집계하지 않는다.
낮은 IoU 예측은 TP가 아니므로 FN GT와 별도로 FP 예측으로도 집계된다.
GT와 prediction은 같은 클래스에서 IoU 내림차순 greedy 1:1 매칭한다.

baseline 지연은 667장 각각의 JPEG decode→RGB letterbox→ONNX→NMS를
confidence 0.25/0.40별로 2회 측정한 값이다. 후보·threshold별 표의 p95는
1,334개 표본의 95 percentile이다. 후보별 threshold 0.001/0.25/0.40마다
첫 이미지 10회 warmup을 제외한다. 파일 읽기·카메라 수신·tracking/event/Web는
포함하지 않으며 tile은 재인코딩·4회 추론·global NMS까지 포함한다.
CPU tuning은 다른 validation 64장 조건이며 4 threads 최저 p95 결론은
검증한 1/2/4 threads와 그 표본 조건에만 해당한다.

640은 external_test 비교 수치에서 고른 후보이므로 독립 검증을 통과하기 전
운영 기본값으로 적용하지 않는다. 같은 데이터의 threshold sweep도 운영
threshold 선택 승인으로 사용하지 않는다. split 파일 hash·알려진 sequence
검사는 re-encode/변형/near-duplicate와 전체 누출 부재를 증명하지 못한다.

## 완료로 간주하지 않는 항목

로컬 자동시험 및 단일 batch 순차 img/s는 4/8채널 운영 성능, 일반 CCTV
정확도, 기능 전체 완료 또는 출시 승인이 아니다. 외부 test의 사람 GT가
단일 시퀀스에 편중돼 있어 별도 시퀀스 검증이 필요하다. CPU 모델/코어는
권한 제한으로 확인하지 못했으며 재조회하지 않는다.

현재 폴더에는 Git 메타데이터가 없어 변경 이력을 자동 검증할 수 없다.
변경 범위는 새 오프라인 비교/검증 코드·시험·문서와 새 분석 산출물이며,
운영 카메라/릴레이/경보, 보안 변경, 외부 업로드, 배포/push는 포함하지 않는다.

새 정본 계획서의 운영 기준은 4채널 1080p H.264·채널당 AI 5FPS,
CPU 1시간 평균≤75%/p95≤85%, 수신→Alarm p95≤2초, AI 대상 frame drop≤1%,
7일 Severity 1/수동재시작/DB 손상 0건이다. M1 최종 승인은 별도로 필요하며,
이번 오프라인 비교로 이 운영 gate를 통과했다고 기록하지 않는다.

## 필요 기반 공개 자산 조사

사용자가 공개 데이터·새 모델 도입은 실측 부족에 따라 능동적으로 선택하라고
명확히 했으므로 이번 비교를 위한 필수 다운로드/설치를 추가하지 않았다.
아래는 조건부 후보이며 도입·재학습·상용 승인으로 간주하지 않는다.

- [YOLOX 공식 저장소](https://github.com/Megvii-BaseDetection/YOLOX): 코드 Apache-2.0,
  Nano 0.91M parameters/416 입력, Tiny 5.06M/416 입력. Person 범용 후보이며
  COCO 가중치 자체가 forklift 2-class 대체품은 아니다. 추가 가중치 사용권한과
  현장 정확도 확인 후 선택한다. 공식 표의 GPU 속도를 CPU 속도로 사용하지 않는다.
- [LOCO 공식 저장소](https://github.com/tum-fml/loco): 주석 5,593장·152,421개,
  CC0. Forklift 등 물류 class가 있고 person class는 없다. 이를 그대로 person/forklift
  학습에 혼합하면 누락된 사람을 background로 취급할 수 있으므로 person 검수/재라벨
  또는 누락 라벨 처리 정책 없이 도입하지 않는다.
- [Penn-Fudan 공식 페이지](https://www.cis.upenn.edu/~jshi/ped_html/): 170장·345명,
  약 51MB. 사람 높이 180–390px이며 명확한 상용 허용 라이선스가 해당 페이지에
  없어 작은 사람 보강/상용 학습 후보로 이번에 선정하지 않았다.
- [Ultralytics 공식 라이선스](https://www.ultralytics.com/license): 현재 YOLO11
  기반 모델의 AGPL/Enterprise 조건을 확인해야 한다. 공식 설명은 비공개 상용·R&D
  사용에 Enterprise 조건을 제시한다. 현재 비교는 기술적 수치이며 상용 사용권을
  새로 획득하거나 승인했다는 의미가 아니다. 추가 동의·계정·결제는 수행하지 않았다.
