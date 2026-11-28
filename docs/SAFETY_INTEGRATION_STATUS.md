# 로컬 PPE/Fall 작업자·이벤트 및 외부 계약 연결

후속 단계에서 별도 durable retry journal, MQTT wire adapter, Pose 상대 상·하체 및
시간 판정 실험을 구현했다. 최신 범위/제약은 `DURABLE_MQTT_POSE_STATUS.md`를 따른다.
아래 메모리 큐/어댑터 미완료 표는 91개 검증 시점의 기록이며 최종 전체 suite는 110개다.

2026-10-05. 범위는 opt-in 로컬 구현과 모의 검증이다. 기존 서버 시작 경로/운영 설정은
켜지 않았으며 실제 카메라·MQTT broker·Relay/USB·Alarm은 호출하지 않았다.
보안 코드·설정, 보존 삭제 정책, 기존 모델·데이터·실험 결과는 보존했다.

## 완료표

|항목|구현|시험|사용자 결정/외부 입력|현장 검증|
|---|---|---|---|---|
|PPE/Fall worker 연결|PersonDetectionWorker 선택적 safety_processor 주입, 실패 격리·상태 기록 완료|실제 thread→처리→DB→loopback REST 및 오류 후 복구 완료|PPE 항목·신뢰도·크기·지속/재알림, Fall 확정시간/공백 설정|모델 정확도/다중 채널 부하 필요|
|이벤트·증거|NotWorn/confirmed Fall만 local event, Unknown은 취소; 증거 실패 metadata 기록|합성 시퀀스·연속성·중복·카메라별 취소 완료|수용 기준과 오경보/일·지연 목표|실제 GT 필요|
|저장 실패|명시적 용량의 메모리 pending queue, 동일 event ID 재시도, commit 후 오류 중복 회피, 포화 backpressure|DB/미디어 실패·복구·큐 포화 완료|durable spool 위치/예산/TTL와 운영 장애 정책|disk-full/restart/endurance 필요; 메모리 pending은 재시작 내구성 미지원|
|REST|기존 /api/v1/events가 저장된 safety event/metadata 조회|loopback 실제 HTTP 검증 완료|외부 소비자 schema 승인 필요|운영 외부 연결 미시험|
|MQTT event/status|v1 event/status envelope, topic/QoS/retained 필수 계약; bounded retry/TTL/dedup 논리 구현|publisher stub로 실패→ACK·재시도·용량·만료·attempt limit 검증; status 필드 검증|broker/port/event·status topic/QoS/retained/timeout/retry/TTL/예산|실제 client·broker 어댑터 미구현·미시험|
|Relay/USB|명시적 channel/polarity/fail-safe/pulse·hold 기간의 command 계획 계약|unvalidated 거부와 가상 validated fixture 명령 검증|장치 모델/프로토콜/극성/시간/fail-safe|driver 미구현, 실제 장치 미시험|
|PPE Incorrect|현재 모델 근거가 없으므로 unsupported 상태 명시|미지원 목록과 Unknown 처리 검증|라벨·모델·GT 필요|미검증|
|Fall 후보/자세 분류|외부 selector/classifier 주입 계약, legacy 특징 추출만 실험용 재사용|픽셀 비율 보정 각도·키포인트 부족·Unknown 유지 검증|적합한 판정 모델/GT 및 정책값 필요|미완료·미검증|
|보존/보안|동결 유지|기존 회귀 포함|동결 해제 및 기존 남은 정책 결정|현재 범위 제외|

완료는 위 로컬 범위에 한한다. mock 통과를 실제 safety accuracy, 실제 경보 작동,
제품 전체 완료로 표시하지 않는다. 미검증 safety event는 metadata에
`validation_status=unvalidated`, `alarm_eligible=false`,
`confidence_basis=person_detection`을 기록한다. confidence는 Fall/PPE 판정 확률이 아니다.
자동 경보 연결은 없다. RelayContract는 validated/eligible 아닌 이벤트를 거부하며,
실제 드라이버를 생성하거나 호출하지 않는다.

## 구현 사용 계약

`SafetyProcessor`에 PPE 모델/파이프라인, Fall runner, candidate selector, 명시적
RuleDefinition 목록, event store, pending_capacity를 주입하고
`PersonDetectionWorker(..., safety_processor=processor)`로 연결한다.
운영 bootstrap은 변경하지 않았다. 한 작업자에 한 processor를 권장한다.
모델/시간 판정 오류 및 큐 포화는 해당 카메라의 Rule/Fall 연속 증거를 취소한다.
다른 카메라 상태와 기존 pending event는 보존한다. 저장 실패는
`last_error`와 pending으로 관찰하며 다음 frame 또는 `flush_pending()`에서 재시도한다.
프레임이 없을 때 자동 재시도 thread나 durable outbox는 아직 없다.

MQTT `RetryDispatcher`에는 publish(topic,payload,qos,retained) callback을 주입한다.
현재 테스트 callback만 사용했다. 안정된 message_id로 수신자가 dedup해야 하며,
ACK 모호성에서 중복 전송 가능하다. exactly-once 또는 durable spool이라고 주장하지 않는다.
RelayContract.command는 JSON 호환 명령 계획만 반환한다. 같은 ID 명령의 실제
장치 dedup/응답/timeout/fail-safe 실행은 장치 어댑터 단계의 미완료 항목이다.

## 재사용 근거와 모델·데이터 조사

기존 `onvision-main/backend/app/vision_ai/pipelines/general_camera/fall.py`는
COCO17 shoulder/hip/ankle(부족 시 knee) 각도를 화면 픽셀 비율로 보정하고,
수직 다리로 굽힘 오경보를 줄이는 heuristic, box 비율, 시간 buffer를 사용한다.
이 특징 계산만 `fall_features.py`로 분리했다. 출력 posture는 항상 Unknown이며,
legacy 55°/45°/1.3/3초를 제품의 승인 threshold로 이식하지 않았다.
기존 logic 자체에 독립 GT 정확도 증거가 없어 실제 자세 분류/후보 선정으로 활성화하지 않았다.

[MMAction2 ST-GCN 공식 문서](https://github.com/open-mmlab/mmaction2/blob/main/configs/skeleton/stgcn/README.md)는
NTU/Kinetics의 skeleton action recognition 및 NTU60/120 모델을 제공한다.
[코드 라이선스](https://github.com/open-mmlab/mmaction2/blob/main/LICENSE)는 Apache-2.0이다.
제품의 8자세 상태/현장 Fall GT, COCO17 입력 topology 및 CPU 지연 호환성을
바로 만족한다는 근거는 없으므로 pretrained weight를 설치하지 않았다.
코드 라이선스를 모든 weight/학습 데이터 권리 승인으로 확대하지 않는다.

추가 원문 확인: [NTU ROSE 공식 데이터 안내](https://rose1.ntu.edu.sg/dataset/actionRecognition/)에는
A43 falling down이 있지만, 데이터는 비상업 학술 연구용이며 상업 사용에는 ROSE의
명시적 허가가 필요하다. 다운로드도 계정/request/Release Agreement 동의를 요구한다.
이 단계는 진행하지 않았다. 따라서 NTU 학습 weight의 도입도 사용권 확인 없이 추진하지 않는다.
25관절 Kinect skeleton과 현재 COCO17 모델의 차이는 공식 데이터 계약으로 확인된다.
2D model별 입력 topology와 training 권리는 별도 확인 대상이다.
[UP-Fall 연구팀 사이트](https://sites.google.com/up.edu.mx/har-up/) 자체는 접근 가능했지만,
논문 mirror 오류와 별개로 데이터/weight 사용권과 제품 상태 GT 적합성을 확인해야 한다.
연구팀 페이지에서 17명/11활동/각 3회 및 CameraX 이미지 ZIP 안내를 확인했다.
따라서 temporal Fall 후보 평가를 위한 데이터 후보로는 관련성이 있지만, 페이지에
명확한 상업 재사용 라이선스와 제품 8상태의 시점별 GT 계약은 확인되지 않았다.
사용권과 라벨 계약 확인 후 제한된 subset의 CPU 후보 평가를 진행하는 다음 단계로 기록한다.

UR Fall 원본 URL `https://fenix.univ.rzeszow.pl/~mkepski/ds/uf.html`는 502,
UP-Fall 논문 원문 `https://www.mdpi.com/1424-8220/19/9/1988`는 429,
PMC mirror는 CAPTCHA여서 사용 조건·데이터 라벨을 원문 검증하지 못했다.
약관에 동의하거나 데이터/모델을 다운로드하지 않았다. 접근 제한은 조사 제약이며
로컬 구현 승인 거부는 아니다. 사용자에게 기존 데이터 사본/사용권을 받을 수도 있지만,
이번에는 요청하지 않고 가능한 계약·worker 연결 검증을 완료했다.

## 입력 범위

판정 모델 단계에 필요한 최소 입력은 모델/데이터 사용권, 독립 연속 시퀀스의 상태·
track·Falling/Lying/회복 시간 GT, PPE 항목별 GT 및 수용 정확도/오경보/지연 목표다.
정책 확정시간·보존 수치·목적지·장치 계약은 `REMAINING_DECISIONS.md`를 따른다.
공개 연구 자료가 있어도 공장 CCTV의 가림/굽힘/바닥 작업/작은 사람/중첩 환경을
대표하는 독립 검증을 대신하지 못한다.

검증 기록은 `analysis/safety_integration_20261005`의 targeted/full/repeat 로그와
source_before/source_after SHA256 manifest를 참고한다. fixture의 origin은
합성 오프라인 trace이며 실제 카메라 기록 또는 정확도 GT가 아니다.
