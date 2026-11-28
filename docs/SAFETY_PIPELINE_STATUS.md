# PPE/Fall 오프라인 연결 결과 — 2026-10-05

후속 단계에서 선택적 worker/event/REST 로컬 연결과 모의 MQTT/relay 계약을 추가했다.
최신 범위와 완료표는 `SAFETY_INTEGRATION_STATUS.md`를 따른다. 이 문서의 81개 결과는
이전 단계 기록이며 최종 전체 회귀는 91개다. 실제 자세 분류/후보 선정은 여전히 미완료다.

운영 기본값·보안 설정·기존 모델 파일은 변경하지 않았다. 새 다운로드/설치/약관 동의,
카메라·Relay·Alarm 작동, 외부 업로드, 배포는 없다.

## 구현

- `safety_models.py`: 기존 PPE의 8라벨 detect export와 end-to-end 17-keypoint pose export를
  별도 CPU 어댑터로 처리한다. task/라벨 metadata를 검증하고 RGB letterbox를 사용한다.
  pose `(1,300,57)`의 xyxy/score/class/keypoints를 원본 프레임 좌표로 복원한다.
- `safety_pipelines.py`: PPE를 ModelRegistry/MultiModelInferenceScheduler에 연결한다.
  항목·라벨 상태 매핑·신뢰도·최소 사람 크기는 필수 주입값이다. 미검출, 충돌 증거,
  가림/화면 밖, 작은 사람, 중첩된 사람에 대한 장비 귀속 불명확은 Unknown이다.
  미검출을 NotWorn으로 단정하지 않는다. 현재 모델에는 Incorrect 라벨이 없으므로
  인터페이스의 Incorrect 상태 지원을 실제 잘못 착용 검출 능력으로 주장하지 않는다.
- CandidateFallRunner는 caller가 선정한 tracked person 후보가 있을 때만 pose를 실행한다.
  중첩/다중 귀속은 배제한다. FallPipeline은 카메라·track별 Falling→연속 Lying을
  확인하고 가림/미검출/Unknown/회복/시간 공백에서 취소한다. 확정시간·최대 공백은
  필수 주입값이다. 잘못된 시간·동일 track 중복은 거부한다. 실제 경보 side effect는 없다.

## 검증과 한계

- 신규 7개 회귀: PPE 충돌/가림/중첩/누락, scheduler 연결, Fall 연속성·카메라 격리·
  취소·시간 공백·정책 검증, 후보 실행 gate, pose 좌표/출력 계약.
- 전체 81개 테스트가 5.111초에 통과했다. 로그:
  `analysis/safety_models_20261005/full_tests.log`.
- 기존 두 ONNX 모델 실제 CPU 실행 및 metadata/hash 기록:
  `analysis/safety_models_20261005/audit.json`.
  두 모델 모두 합성 blank JPEG에서 검출 0이었다. 이는 실행 호환성 증거이며 정확도 증거가 아니다.
- 재현 가능한 `scripts/audit_safety_models.py`는 가로/세로/정사각 합성 RGB fixture로
  CPU 어댑터를 확인하고 모델 전후 SHA256 일치를 검사한다. 출력은 새 경로만 허용한다.

PPE 메타데이터: YOLO11m/Ultralytics 8.3.156, dynamic float32 NCHW, 출력 12채널,
8라벨 belt_wear/belt_no_wear/hook_connected/hook_not_connected/shoes_wear/
shoes_no_wear/helmet_wear/helmet_no_wear. Pose는 YOLO26n/8.4.115,
person 1라벨, 17×3 키포인트, end2end=True다. 두 모델 모두 AGPL-3.0 License
메타데이터가 있다. 저장소 내 별도 LICENSE나 Enterprise/상용 사용권 증빙은 찾지 못했다.
이는 권리 부재를 확정한 법률 판단이 아니라 확인되지 않은 배포 입력이다.

Pose 출력 자체는 Standing/Walking/Bending/Crouching/Sitting/Falling/Lying 라벨이 아니다.
이번 구현은 주입된 posture classifier와 외부 후보 선정 결과를 소비하는 상태 전이 연결이다.
실제 자세 분류·후보 선정 알고리즘, 실시간 worker/event rule 연결과 수용 정확도는 미완료다.
PPE 장비 귀속 역시 중심점 기반의 보수적 baseline이며 현장 정확도를 보장하지 않는다.

## 독립 현장 데이터 조건

학습·threshold 선택 데이터와 카메라/시간/현장 시퀀스를 분리하고 인접 프레임이 서로
다른 split으로 흩어지지 않도록 한다. 사용권·수집 동의·보관 조건을 확인한 데이터를
승인된 전달 경로로 제공해야 한다. 본 작업에서는 개인정보/보안 정책을 변경하지 않는다.

PPE는 사람 track/box와 항목별 Worn/NotWorn/Incorrect/Unknown GT, 가림·부분 노출·작은
대상·비작업자·서로 겹친 사람을 포함해야 한다. Hook 체결은 별도 현장 범위 확인이 필요하다.
Fall은 연속 영상의 person track, 상태 구간, Falling 시작/Lying 시작/회복 시각과 경보 GT가
필요하다. 굽힘·쪼그림·앉기·정상 바닥 작업·이미 누운 사람·카메라 흔들림을 hard negative로
포함하고 FPS/타임스탬프·키포인트 가림을 기록한다. 목표 recall/precision, false alarm/day,
경보 지연과 판정 기준을 먼저 확정한 독립 평가가 필요하다.
