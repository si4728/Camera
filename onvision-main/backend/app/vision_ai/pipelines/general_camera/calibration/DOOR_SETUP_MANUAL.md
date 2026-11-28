# 문 개폐 감지 — 현장 세팅 매뉴얼

`general_camera/door_state.py`(ArUco 마커 기반 문 개폐 판정)를 실제 카메라에 적용하기 위한 도구와 절차. 양쪽 다 카메라 쪽으로 열리는 안전바형 문을 전제로 하며, 문짝마다 마커를 하나씩 붙여 각 마커가 캘리브레이션된 "닫힘" 기준에서 얼마나 벗어났는지를 독립적으로 판정한다.

## 폴더 구조

```
app/vision_ai/pipelines/general_camera/
├── door_state.py              # 판정 로직 본체
└── calibration/                # ← 이 폴더(현장 세팅 도구 + 매뉴얼)
    ├── DOOR_SETUP_MANUAL.md    # 이 문서
    ├── generate_door_marker.py
    ├── calibrate_door.py
    └── data/                   # 카메라별 캘리브레이션 결과 (git에는 안 올라감)
        ├── door_ch5.json
        └── door_ch5.preview.jpg

local_scripts/                  # 로컬 전용 도구 (git에는 안 올라감)
├── watch_door_state.py         # 라이브 미리보기 + CSV 로깅
└── logs/
    └── door_ch5.csv
```

`calibration/` 안의 도구(마커 생성, 캘리브레이션)는 `app/` 패키지의 일부라 커밋 대상이고, `local_scripts/`의 `watch_door_state.py`(라이브 미리보기, 로그)는 개발/디버깅용이라 git에 올리지 않는다.

## 도구 목록

| 스크립트 | 위치 | 용도 |
|---|---|---|
| `generate_door_marker.py` | `calibration/` | 인쇄용 ArUco 마커 이미지 생성 |
| `calibrate_door.py` | `calibration/` | 카메라별 "닫힘" 기준 캘리브레이션 (1회성) |
| `watch_door_state.py` | `local_scripts/` | 라이브 미리보기 + 판정 결과 CSV 로깅 |

모두 `backend/` 디렉토리에서 `python <경로> ...` 형태로 실행한다(내부에서 `sys.path`를 자동으로 잡아주므로 `PYTHONPATH` 지정 불필요).

## 초기 세팅 순서

### 1. 마커 생성
```bash
python app/vision_ai/pipelines/general_camera/calibration/generate_door_marker.py \
  --id 1 2 --size 1000 --output-dir markers/
```
- 문짝 개수만큼 서로 다른 ID 필요 (양쪽 여닫이면 2개)
- 인쇄 크기는 카메라와의 거리를 감안해 충분히 크게 — 화면상 마커가 최소 80~100px 이상 나오도록. 너무 작으면 검출 자체가 불안정해진다(실기로 확인됨).

### 2. 마커 부착 (물리 작업)
문짝마다 서로 다른 ID를 하나씩, 문이 닫혔을 때 카메라에 잘 보이는 위치에 부착.

### 3. NVR 채널 확인
해당 카메라가 몇 번 채널인지 확인해 둔다.

### 4. 검출 안정성 사전 점검 (★ 꼭 하고 넘어가기)
캘리브레이션 전에 라이브 스트림에서 여러 프레임(10~15장 이상)을 연속으로 받아 각 마커 ID가 몇 번이나 검출되는지 확인한다. 검출률이 낮으면(예: 15번 중 1번만 검출) 캘리브레이션을 해도 소용없다 — 이 단계에서 걸러야 한다.

검출이 불안정하면:
- 마커 크기/거리/각도/조명을 먼저 재조정
- 그래도 안 되면 `generate_door_marker.py`로 다른 ID를 몇 개 더 뽑아 해당 위치에 교체 테스트 (같은 dict_4x4_50 안에서도 ID마다 비트 패턴의 노이즈 내성이 달라, 특정 각도/압축 조건에서 유독 잘 안 잡히는 ID가 있을 수 있음 — 다만 실측 결과 마커1/마커2의 최소 해밍거리는 동일했음, 즉 패턴 자체보다 그 위치의 물리적 조건일 가능성이 더 높음. 마커 위치를 서로 바꿔 붙여보는 것도 원인 구분에 유용)

### 5. 캘리브레이션 (문이 닫힌 상태에서 실행)
```bash
python app/vision_ai/pipelines/general_camera/calibration/calibrate_door.py \
  --ip <NVR IP> --port <포트> \
  --account-id <계정> --account-password '<비밀번호>' \
  --channel <채널번호> --marker-ids 1 2 \
  --output app/vision_ai/pipelines/general_camera/calibration/data/door_ch<채널번호>.json \
  --preview
```
- `calibration/data/`는 `.gitignore`에 등록되어 있어 git에 올라가지 않는다(카메라별 현장 설치 데이터라 `.env`와 같은 성격).
- `--preview` 이미지를 열어서 `DOOR: CLOSED`(초록)로 나오는지, 마커별 `shift`/`area_diff`가 0에 가까운지 확인.

### 6. 임계값(threshold) 튜닝
캘리브레이션 직후에도 완전히 0이 아니라 약간의 노이즈(JPEG 압축, 센서 노이즈, 조명 깜빡임 등으로 인한 정상적인 흔들림 — 보통 shift 1~2px, area_diff 0.03~0.1 수준)가 있을 수 있다. `--max-position-shift-px`(기본 30px)/`--max-area-ratio-diff`(기본 0.5)가 이 노이즈보다는 넉넉하되, 실제 "열림"보다는 확실히 작게 잡혀 있는지 확인. 필요하면 값 조정 후 재캘리브레이션.

### 7. 실제 개방 테스트
문을 실제로 열어보고, 같은 채널로 다시 스냅샷/오버레이를 찍어 `DOOR: OPEN`(빨강)으로 정상 전환되는지 확인.

### 8. 라이브 확인 + 로그 수집
```bash
python local_scripts/watch_door_state.py \
  --ip <NVR IP> --port <포트> \
  --account-id <계정> --account-password '<비밀번호>' \
  --channel <채널번호> \
  --calibration app/vision_ai/pipelines/general_camera/calibration/data/door_ch<채널번호>.json \
  --log local_scripts/logs/door_ch<채널번호>.csv
```
- 문을 닫아둔 채로 몇 분간 띄워놓고, 콘솔에 `DOOR: OPEN`이 찍히지 않는지(오탐 없는지) 확인
- 버벅이면 `--frame-skip 2`(또는 3)로 처리 주기를 낮춘다 — 문 상태는 초 단위로 천천히 바뀌므로 매 프레임 판정할 필요 없음
- CSV 로그(`--log`)를 엑셀로 열어 `id{N}_state` 컬럼을 필터링하면 마커별 검출 안정성을 데이터로 확인 가능

### 9. 다음 카메라로 반복
카메라마다 1~8번을 반복. `calibration/data/door_ch{N}.json` 하나씩 쌓인다.

## 알려진 이슈 / 설계 메모

- **마커 검출 불안정성(플리커링)**: 실기 검증 결과 같은 장면인데도 프레임마다 마커 검출 성공/실패가 오가는 현상이 확인됨(원인: 압축/각도/조명 등 복합적, 마커 비트 패턴 자체의 노이즈 내성 차이는 실측으로 배제됨). `DoorStabilizer`가 "미검출로 인한 OPEN"만 디바운스(`hold_missing_seconds`, 기본 5초)로 완화하지만, 이는 근본 해결이 아니라 임시 봉합이다 — 값을 늘릴수록 실제 개방 감지도 그만큼 늦어지는 트레이드오프가 있다. 근본 해결은 마커 재배치/재선정(4번 단계) 또는 카메라 각도·조명 개선.
  - **중요**: 이 디바운스는 "프레임 횟수"가 아니라 "초 단위 시간"으로 관리한다. 위 기본값(5초)은 연속 라이브 스트림(초당 10~15프레임) 기준으로 실측한 값이며, 운영 시 폴링 주기를 다르게 가져가면(예: 0.5초에 1프레임씩) 그 주기에서 마커가 실제로 얼마나 오래 연속 미검출되는지 다시 실측해서 `hold_missing_seconds`를 조정해야 한다.
  - `render_debug_overlay`에 `stabilized_leaf_states`(`DoorStabilizer.stabilized_leaf_states()`)를 넘기면 개별 마커 라벨도 안정화된 값으로 표시되어 화면이 덜 어지럽다(`watch_door_state.py`에 이미 적용됨). `NOT DETECTED` 텍스트 자체는 raw 사실이라 계속 표시된다.
- **성능**: 검출 신뢰성 확보를 위해 완화한 ArUco 파라미터(`_get_detector_params`)가 기본값보다 약 4.4배 느림(80ms vs 18ms/프레임, 1920x1080 기준). ROI 크롭 등 추가 최적화는 문이 크게 열려 마커가 ROI 밖으로 나가면 오히려 놓칠 위험이 있어 적용하지 않았다 — 필요시 `--frame-skip`으로 체감 속도만 조절.
- **판정 방식**: 문짝 간 상대 비교(간격)가 아니라, 각 마커를 자기 자신의 캘리브레이션 기준하고만 비교한다(문짝별 완전 독립). 한쪽 문짝만 열려도 즉시 감지되도록 하기 위함 — 자세한 설계 배경은 `door_state.py` 모듈 docstring 참고.
