# 저장 내구성·MQTT·Pose 실험 구현 — 2026-10-05

현재 범위는 새 파일의 로컬 구현과 임시 DB/메모리 전송 fixture 검증이다.
운영 bootstrap/기본값/보안/auth/credentials/보존 삭제를 변경하지 않았으며,
실제 broker/카메라/Relay/USB/Alarm에 연결하지 않았다. 새 라이브러리 설치나 모델/데이터
다운로드, NTU 약관 동의/상업 사용 요청은 하지 않았다.

## 구현·시험·미완료 구분

|항목|구현 및 로컬 시험|필수 결정/현장 검증|
|---|---|---|
|저장 재시도|별도 SQLite WAL/FULL 저널, event ID·payload 보존, 재시작/종료 후 복구, lease/token/stale ACK, DB 중복 방지|저널 경로·pending 용량·총 payload 예산·attempt/retry/TTL/lease·drain limit; 실제 디스크·전원 장애·장시간 시험|
|MQTT|실제 MQTT 3.1.1 binary CONNECT/PUBLISH QoS0/1/2/PUBACK/PUBREC/PUBREL/PUBCOMP/PING/DISCONNECT, 분할 수신·deadline·packet 제한; 메모리 fixture 시험|승인된 transport와 broker/client ID/topic/QoS/retained/keepalive/timeout/budget; broker 상호운용성|
|발행 내구성|topic/QoS/retained/payload/message ID를 저널에 보존하고 재시작 재전송; event/status payload 지원|수신자 message ID dedup 계약; 앱 전체 exactly-once는 보장하지 않음|
|Pose 판정|상대 하체 지지/기준 골반 높이/시간 속도/하체 변화/Lying 지속 실험, 후보 selector와 worker/event 연결; 합성 fixture 시험|실제 영상 GT, 초기 upright reference·scene motion 관찰, threshold 검증/수용 기준|
|Relay/USB|기존 명령 계약만 유지; 실제 드라이버 추가하지 않음|정확한 모델/프로토콜/극성/시간/fail-safe 입력|
|독립 영상·사용권|답변 대기, 없어도 실험 구현은 진행|실제 검증 가능한 연속 영상 폴더/권리·GT; 실제 정확도·경보 활성화는 아직 불가|

## 저장 계약

`OutboxPolicy`의 모든 예산/시간은 필수 주입값이다. `DurableOutbox`는 별도 지정 DB에
pending/inflight/sent/failed 상태를 보존한다. queue claim 전에 SQLite transaction으로
attempt/token/lease를 기록한다. abrupt child process exit 이후에도 lease 만료 후
복구하며, 옛 token ACK가 새 owner의 message를 완료하지 못한다. 종료 시 모든 pending을
강제로 sent 처리하지 않는다. TTL/attempt 소진은 failed 기록으로 남기며 삭제하지 않는다.

`DurableEventSink.add()`는 저널에 commit된 staging을 승인한다. 대상 Event DB 실패 시
`flush()`로 복구하며, worker가 다음 frame에서 flush할 수도 있다. 기존 event ID가
이미 저장돼 있으면 불변 내용 일치를 확인하고 ACK/Resolved 같은 기존 상태를 덮어쓰지 않는다.
최초 저널 쓰기 자체가 실패하면 내구성을 보장할 수 없다. 그 이벤트는 기존 메모리
pending/error 경로에 남으며, commit 전 crash 손실을 해결했다고 주장하지 않는다.

sent/failed도 보존되므로 총 payload 예산 도달 시 새 staging을 거부한다. 이 예산은
payload bytes 합계이며 실제 SQLite 파일/인덱스/WAL의 물리적 최대 크기와 동일하지 않다.
저널 compact/삭제/보존 정책은 추가하지 않았다. 기존 프로젝트 데이터 보존은 변경하지 않는다.
실제 전원 차단/파일 시스템 손상/여유 공간 운영 정책은 현장 검증 및 별도 결정 대상이다.

## MQTT 범위

[OASIS MQTT 3.1.1](https://docs.oasis-open.org/mqtt/mqtt/v3.1.1/os/mqtt-v3.1.1-os.html)
CONNECT/발행 흐름을 구현했다. `MqttPublisher`는 caller가 이미 연결한 socket 호환 transport를
주입받고, 스스로 endpoint 연결이나 인증/TLS 정책을 만들지 않는다. 테스트에는 실제 socket을
열지 않고 메모리 Wire를 사용했다. clean session·동시 in-flight 1건 publisher 범위이며
subscription/persistent session/자동 keepalive thread는 구현하지 않았다. owner가 명시적으로
connect/publish/ping/close를 호출한다. 기존 보안/auth/credentials 설정은 변경하지 않았다.

QoS0 성공은 로컬 send 완료로 broker ACK가 아니다. QoS1은 PUBACK, QoS2는 PUBREC→
PUBREL→PUBCOMP를 확인하며 중복 PUBREC에는 PUBREL을 다시 보낸다. wrong ID/CONNACK
거부/잘못된 length/timeout/초과 packet은 transport를 닫고 실패를 노출한다.
각 작업의 총 deadline을 적용해 분할 수신이 무기한 timeout을 연장하지 않도록 한다.
재접속은 새 승인 transport/client를 caller가 제공한다. outbox lease는 MQTT timeout보다
커야 한다. 네트워크 운영 연결/보안 적합성/장기 호환성은 아직 검증하지 않았다.

`DurableMqttDispatcher`의 재전송은 동일 앱 message ID와 payload를 유지한다.
wire ACK 수신 후 journal sent commit 전 crash에서는 중복 발행이 가능하다. clean-session
재시작에서도 전체 앱 exactly-once가 아니라 수신자 dedup이 필요한 at-least-once 재시도다.
Status는 별도 명시적 topic과 고유 message ID로 `enqueue_message()`에 staging한다.

## 사용자 굽힘 기준 반영

상체를 숙여 바닥과 평행해 보여도 하체가 지지하고 있으면 넘어짐으로 단정하지 않는다.
COCO17 shoulder/hip/knee/ankle 양측 midpoint를 사용하고 화면 width/height로 픽셀 비율을
복원한다. 고정 픽셀 threshold나 영상 수직/고정 90도를 세계 수직으로 사용하지 않는다.
골반→무릎 및 무릎→발목의 정렬, 초기 leg support axis 대비 leg 정렬/골반 높이,
몸통·다리 상대 정렬, 골반 하강 속도, 발목 anchor drift를 사용한다.

초기 upright 기준은 caller의 `reference_is_upright` 확인을 요구하고 두 개 이상의 샘플로
안정화한다. 자동으로 첫 사람이 서 있다고 가정하지 않는다. `camera_motion_check`도
caller가 제공한다. 이것들은 운영 기본 승인값이 아니라 실험 calibration 계약이다.

하체 지지와 baseline 높이가 유지되면서 torso-leg 정렬이 굽혀지면 Bending이다.
머리 좌표 하나의 변화는 Fall을 만들지 않는다. 급격한 baseline 대비 골반 하강에
하체 정렬 변화와 torso/leg 지지가 함께 나타날 때 Falling 후보를 내고, 이후 연속 Lying의
필수 주입 지속시간을 만족해야 기존 FallPipeline에서 실험상 confirmed가 된다.
미검증 이벤트의 alarm_eligible=false와 validation_status=unvalidated는 그대로 유지한다.

하체/주요 관절 저신뢰·가림·화면 밖·작은 대상·track 변경·시간 역전/공백·scene motion은
Unknown/초기화한다. 앉기와 쪼그림은 COCO 기하만으로 안정적으로 나누지 못하는 경우
Unknown으로 보류한다. Walking/Sitting/Crouching의 완전한 검증된 8상태 분류기는 아니다.
처음부터 누운 사람 또는 천천히 눕는 시퀀스는 Falling 전이 없이 확정되지 않는다.

후보 selector는 명시적 probe interval로 baseline을 관찰하거나 상대 box 이동률로 pose
후보를 선정한다. box는 후보 gate에만 사용하고 box 비율만으로 낙상을 확정하지 않는다.
probe를 생략한 frame과 person/pose 누락을 구분하여, 전자는 허용 공백 안에서 유지하고
후자는 track/분류 이력을 취소한다. probe interval과 허용 gap은 caller가 일관되게 설정해야 한다.

단안 2D pose만으로 카메라 회전·몸 회전, 빠른 의도적 눕기·낙상, 가림/원근을 항상
구별할 수 없다. scene motion 입력/발목 drift 취소 fixture가 통과해도 모든 camera tilt를
검출했다는 증거가 아니다. 실제 연속 영상으로 굽힘/고개 숙임/앉기/쪼그림/바닥 작업/
눕기/회복/낙상/카메라 움직임을 독립 수용 평가해야 한다. 현재 threshold는 테스트용
가상값이며 실제 안전 성능을 검증하거나 운영값으로 활성화하지 않았다.

## 검증

최신 전체 110개 테스트/7.954초, OK. 관련 29개 반복 검증도 통과했다.
전체 실행 전후 관련 코드와 테스트 SHA256이 동일했다.

재시작(별도 child process의 abrupt exit 포함), commit 후 실패, stale lease ACK,
ID content 충돌, 용량/TTL/attempt, 잘못된 설정, 상태 보존, MQTT fragmentation·QoS·
거부/timeout/중복 PUBREC/종료, 합성 pose의 굽힘/고개 숙임/하체 가림/기울기 변화/
낙상/Lying 지속/회복 및 actual worker→local event를 시험했다.
`analysis/durable_pose_20261005`에 전체/관련 반복 로그와 전후 source SHA256을 보관한다.
이 시험은 실전 정확도, 운영 broker/장치 시험 또는 제품 전체 완료를 의미하지 않는다.
