# 표시 55% / 로컬 이벤트 70% — 2026-10-05

사용자 지시로 config/cameras.json의 confidence_policy를 추가했다. camera1/2/3가 동일 설정을 읽는다. box_min_confidence=0.55, event_min_confidence=0.70, local_events_enabled=True. 이벤트 DB는 config 기준 ../data/events.db이며 외부 전달/장치 경보는 연결하지 않는다. 모델 내부 confidence 0.25와 가중치는 변경하지 않았다.

| 실제 confidence | UI/annotated box | 유효 검출 로컬 이벤트 |
|---|---|---|
| 0.5499 | 없음 | 없음 |
| 0.55 | 표시 | 없음 |
| 0.6999 | 표시 | 없음 |
| 0.70 | 표시 | 해당 타입 조건 충족 시 생성 |

판정은 반올림 전 실제 score를 사용한다. UI는 별도 display_detections를 받아 overlay/counter를 표시하며 원래 detections/판단/원시 진단은 유지한다. 이미지 recorder와 기존 event evidence 렌더링도 같은 표시 정책을 사용한다. live MJPEG 원본 자체는 변조하지 않고 UI canvas overlay에만 표시 gate를 적용한다. raw PNG/JSON의 낮은 confidence/Unknown 보존, 모델 내부 confidence/NMS 및 모든 기존 옵션은 유지한다.

person/forklift는 기존 tracker ID와 적용된 ROI 안의 존재 검출이다. ROI 미설정은 camera 전체 영역이다. PPE는 해당 item의 실제 NotWorn 상태와 확실한 소유자가 있어야 하며 score는 min(person confidence, 해당 item 실제 confidence)다. Worn/Unknown/score 없는 PPE는 PPE 사건이 아니다. Fall은 기존 classifier의 Falling→연속 Lying 2초 등 확정 조건이 있어야 하며 score는 기존 계약대로 실제 person confidence이다. 이 수치를 Fall 확률로 표현하지 않는다. Unknown은 score가 높아도 확정 Fall로 승격되지 않는다. Fall 실험 옵션/제품 정의를 운영에 승인한 것으로 해석하지 않는다.

scope는 camera/ROI/track/event type이다. 기존 image cooldown에 맞춰 event_cooldown_seconds=30, event_minimum_interval_seconds=5를 저장했다. event_persistence_seconds=0은 유효 존재 검출 즉시 로컬 기록이며 설정 가능한 persistence gate다. PPE의 실제 Worn 회복 뒤 NotWorn 재발은 최소 간격 5초, 일반 재발/score flicker는 30초 cooldown으로 제한한다. first-seen/last-alarm을 SQLite에 보존해 재시작도 중복을 만들지 않는다. track 없는 검출은 이벤트로 생성하지 않는다.

새 유효 이벤트가 발생한 프레임은 이전 이미지 cooldown 때문에 다른 시점 이미지에 연결하지 않고 그 프레임의 기록을 저장한다. 여러 검출이 raw/annotated/prediction 쌍을 공유하며 detection record의 event_id와 다중 PPE의 event_ids/junction table을 연결한다. 이벤트가 이미 DB에 존재한 뒤 연결하고 이벤트 ID를 임의로 만들지 않는다. local event frame-id와 storage frame-id는 원본 입력 payload hash/시각/sequence/camera에서 동일하게 계산된다. 이벤트 metadata에는 shared frame assets가 연결되어 기존 Web event image 경로로 조회 가능하다. 과거 event_evidence 자료는 별도 legacy root에서 읽고 재작성하지 않는다. 저장 오류가 유효 판단/이미 생성된 local event를 파괴하지 않으며 오류는 상태에 남는다.

모든 새 이벤트는 alarm_eligible=False, delivery=local_sqlite_only다. MQTT/relay/outbox/외부 전송 객체를 만들지 않는다. 실제 장치 알람은 OFF다. 개발 config만 반영했고 운영 서버를 시작하거나 재시작하지 않았다.

검증: 네 경계값, 반올림 전 표시 gate, 낮은 점수 raw/JSON 보존, Unknown 안전 사건 금지, confidence 출처, durable cooldown/회복/persistence, 같은 시점 event↔record/assets, 저장 실패 격리, 세 camera mock 실제 runtime→local DB 이벤트 및 외부 outbox 없음. 전체 안전 회귀 결과는 analysis/confidence_gates_stage_20261005_final에 보존한다. 운영 네트워크 시험 7개는 제외하며 실제 카메라/경보는 실행하지 않았다.

적용 시점: 현재 Python 서버는 config/코드를 시작 시 읽으므로 기존 실행 중 서버에는 자동 hot reload되지 않는다. 정상 서버를 수동 재시작하고 브라우저를 새로고침해야 UI와 로컬 이벤트 정책이 적용된다. 자동 재시작은 수행하지 않았다. 현재 적용 범위는 코드·config 및 mock 검증이며 실제 운영 UI 화면이 이미 갱신됐다고 주장하지 않는다.
