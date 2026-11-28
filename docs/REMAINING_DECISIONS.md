# 남은 요구사항과 검증 범위 (2026-10-05)

> 2026-10-19 이후 1차 출시 기준은 `..\..\AI_Edge_Vision_Server_4CH_Development_Plan_v3.md`의 최대 4채널이다. 본 문서의 8채널 수치는 이전 의사결정 기록이다.

기준 문서: 상위 경로의 `AI_Edge_Vision_Server_Development_Scope_and_Plan_v2.md`
(2.2, 3, 7.1, M1), `PRODUCT_SPECIFICATION.md`,
`requirements/PRODUCT_REQUIREMENTS.md`, `OFFLINE_COMPLETION_GATES.md`.
기존 산출물과 운영 설정은 보존한다. 보안 코드·설정은 개발 완료 전 변경하지 않는다.

## 문서에 이미 있는 결정

- PPE와 Fall은 첫 제품의 P0 기능이다. PPE 기본 항목은 안전모·안전화·벨트/하네스이며
  Worn/NotWorn/Incorrect/Unknown을 구분한다. 가림·화면 밖·작은 대상은 Unknown이다.
  하네스 착용이 기본이고 고리 체결은 현장 검증에 따른 조건부 범위다.
- Fall은 Standing/Walking/Bending/Crouching/Sitting/Falling/Lying/Unknown 상태와
  Falling→Lying→지속시간 확인을 요구한다. 후보에만 경량 pose를 적용하는 방향이다.
  기존 legacy fall 코드의 3초 window는 승인된 쓰러짐 확정시간이라는 근거가 없다.
- 이벤트 클립 문서 초안은 전 5초/후 10초다. 현재 구현 기본값 3초/3초는 이 초안과
  다르다. 기본 요구값을 다시 질문할 필요는 없으며, 운영 설정 변경은 별도 검증한다.
- 보존은 기간/용량 중 먼저 도달하는 제한을 적용하고, 저용량에서 삭제→클립 중단→
  경보 유지 방향이다. 실제 기간과 용량 수치는 없다. 삭제·감사 정책은 보안/개인정보
  범위이므로 현재 동결 조건 아래 자동 삭제를 도입하지 않는다.
- versioned REST, MQTT 이벤트/상태, Relay/USB가 기본 인터페이스다. Webhook은 선택
  범위이므로 반드시 구현해야 할 기본 기능으로 확대하지 않는다.
- 승인 대기 운영 목표는 4채널 1080p H.264, 채널당 AI 5FPS, CPU 평균≤75%/p95≤85%,
  이벤트→Alarm p95≤2초, AI frame drop≤1%, 7일 중대 장애/데이터 손실/DB 손상 0건이다.
  M1에서 기준 장비와 수용 기준 확정이 필요하다.

## 실제로 필요한 결정 또는 외부 입력

|항목|입력|입력 없이 가능한 안전한 작업|
|---|---|---|
|PPE|ROI별 추가 필수 항목, 최소 크기/신뢰도/지속 조건, 목표 정확도와 오경보, 모델 사용권 및 검증 GT|기존 모델의 CPU 입출력·라벨 계약 확인, Unknown/가림 fixture, mock pipeline|
|Fall|Lying 확정시간, 복귀/취소/긴급 조건, 시간 샘플링과 수용 기준, 사용 가능한 pose 모델·GT|상태 전이와 시간 fixture, legacy 후보 로직 비교|
|보존|보존일수, 최대 GB/점유율/여유공간, 이미지·클립·DB 우선순위, 확인 이벤트 보존 정책|임시 저장소로 용량 부족·클립 실패 회귀; 삭제 정책 변경은 동결 해제 후|
|MQTT/Alarm|broker/topic/소비자 schema, QoS/retained/retry/spool TTL·용량, 장치 모델/극성/pulse/hold/fail-safe|mock broker/relay 계약과 장애 시험; 실제 연결·장치 동작 제외|
|모델 융합|Person/Forklift/Car 라벨 매핑, legacy truck 취급, 충돌 위험의 pilot 범위|명시적 클래스 계약 검사; 미승인 매핑을 추정하지 않음|
|운영 검증|기준 H/W·OS/SKU, 장치 호환 fixture, 독립 데이터/권리, 현장 접근 승인|mock 4/8채널 격리·복구, 로컬 장애 및 backup fixture|

필요한 자격 증명은 승인된 secret 전달 방식으로만 취급한다. 기존 보안 설정 동결을
우회하지 않는다. 이 입력을 모두 지금 질문할 필요는 없고 해당 구현 단계에서 요청한다.

## 최신 수정과 검증 시점

StreamWorker의 source factory 예외 복구 수정은 06:16:55 UTC 파일 시점이며,
전체 wrapper의 72개 테스트 로그는 06:17:08, 비교 summary는 06:29:09,
validation은 06:31:35이다. 따라서 도구 실행 기록과 시점상 수정 후 전체 실행이다.
당시 wrapper가 stream/test 파일 해시를 저장하지 않았으므로 과거 실행 시점의
암호학적 snapshot까지 증명한 것으로 표현하지 않는다. 현재 stream SHA256은
`FD91F242D0EB139E3F8F92FC2ED55D89FC3952944966252523A47EA7B8EAD2D6`이다.

그 뒤 RTSP adapter의 rgb24 프레임이 JPEG 전용 추론·증거·클립 및 웹 snapshot/live에
연결되지 않는 문제를 수정했다. AI worker에서 JPEG로 한 번 정규화하고 웹 표시에서
같은 기존 변환 helper를 사용한다. 원본 broker 프레임과 sequence는 보존한다.
보안 분기/설정은 변경하지 않았다. 실제 장치 없이 RGB fixture로 두 회귀를 추가했고,
최종 `..\Scripts\python.exe -B -m unittest discover -s tests -v`는 **74개/5.109초, OK**다.
이 추가 수정은 과거 72개 전체 wrapper 실행의 검증 대상이라고 주장하지 않는다.
직접 JPEG 모델 비교 결과는 유효하지만 RTSP decode/재인코딩/웹까지의 지연은 포함하지 않는다.

현재 SHA256:

- person_detection.py: `BADACFC6B92EEA96DDE5129D3E1E1FA2F988C5744F9A415FFB14AE124424E8A5`
- web.py: `DDF076895990E90A718B0B6D5F6A96F410169153DAA1D557D82725590B56ED6E`
- test_person_detection.py: `FB06A24DB6744692897BC084F8C56994A4408CE093CBC0C02B748C7425DDA108`
- test_web.py: `34C3586DA4965E86DEA0C686BADB2AB19A19C54B26AEE9BFBB41C2B9D0634633`

## 지연 차이의 해석

동일 데이터/모델·명시적 ORT 4 threads/inter-op 1·OpenCV 1 thread·warmup 10·반복 2의
두 완료 실험에서 정확도는 동일하지만 .25 p95는 320/타일/640 각각
27.3/101.7/61.3ms에서 39.9/151.5/90.5ms로 변했다.
각 실행 내부 두 반복의 평균은 320 19.83/19.65→28.80/27.91ms,
타일 75.58/76.10→112.58/111.83ms, 640 44.38/44.78→66.83/64.87ms이다.
실행 내부 반복 차이보다 실행 간 공통 변화가 크다. 배경 부하·열·전력 상태는
측정하지 않아 원인을 확정할 수 없다. CPU 모델/코어 조회는 승인 거부 후 재시도하지 않았다.
동일 full benchmark 재실행만으로 원인을 입증할 수 없어 불필요한 반복은 하지 않았다.
최종 수용 시험에서는 동일 장비의 고정 부하 조건과 실행 시점 상태 기록이 필요하다.

다음 개발은 기존 PPE/pose 모델의 CPU 계약·라벨·사용권을 확인하고, mock fixture를
이용한 PPE/Fall pipeline과 상태 전이를 연결하는 것이 적절하다. 현장 수치가 필요한
확정 경보 조건은 설정 계약으로 분리하며 임의 운영 기본값을 승인값으로 취급하지 않는다.
