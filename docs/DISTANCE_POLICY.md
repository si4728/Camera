# 카메라별 거리 정책 (관찰 전용)

`config/distance_policies.json`은 입력 URL/auth와 분리된 정책 파일이다. camera1/2/3 기본값은 mode=disabled, min_distance_m=null, max_distance_m=7.0, distance_basis=horizontal_ground, calibration_status=incomplete, calibration_method=null, event_action=preserve이다. person/forklift/ppe/pose/fall의 minimum_width_pixels/minimum_height_pixels는 모두 null이다. cameras.json의 입력/auth는 수정하지 않는다. 정책 파일 참조만 명시한다. 미등록 카메라도 disabled 정책을 적용한다.

cameras.json의 distance_policy_file="distance_policies.json"이 별도 파일을 명시적으로 참조한다. 다른 --config 파일에서는 그 파일 디렉터리를 기준으로 상대경로를 해석한다. 참조가 없거나 null이면 disabled이며 주변 파일을 암묵적으로 찾지 않는다. 명시 파일 누락/잘못된 참조는 오류다. JsonConfigStore.load_distance_policy(camera_id)가 참조한 별도 파일 전체를 검증한다. VideoJudgmentProcessor에 config_store가 주입된 경로에서는 prediction_trace.distance_policy에 정책과 관찰 결과를 기록한다. 관찰을 원하면 해당 카메라의 mode를 observe로 명시한다. 새 실행에서 적용되며 이번 작업은 서버를 재시작하거나 운영 모델을 바꾸지 않는다. config_store가 없는 직접 생성 경로는 정책 관찰을 수행하지 않는다.

## 미터 거리와 보정

현재 미터 추정기/보정 기능은 없다. 거리 숫자를 설정해도 실제 범위 판정은 수행할 수 없으며 observe 결과는 distance_unknown, distance_m=null, calibration_incomplete/invalidated 및 metric_estimator_unavailable 이유를 기록한다. 범위는 경계 포함으로 정의하되 실제 out_of_range 상태는 향후 검증된 미터 추정기가 연결되어야 생산할 수 있다. 현재 out_of_range나 in_range를 추정해서 표시하지 않는다.

거리 기준은 horizontal_ground(카메라 수직투영점과 대상 바닥 접점 간 수평거리), optical_axis(카메라 광학축 방향 깊이), slant_range(카메라와 대상 기준점 사이 직선거리)로 구분한다. 미터 한계를 정의하려면 기준을 명시해야 한다. min > max, 음수/NaN/무한대/bool, 잘못된 필드/기능/좌표계는 오류다. calibration_status=valid는 지원하지 않아 오류다. calibration_method는 예정/실시 방법의 설명이며 보정 성공을 뜻하지 않는다.

보정 후 장착 위치, 방향, 렌즈, 줌, 해상도, crop, preprocessing이 바뀌면 재보정과 무효화가 필요하다. invalidate_on_changes에 이 조건을 모두 명시하며 삭제할 수 없다. 현재 자동 변경감지/보정 유효성 증명은 구현되지 않았다. 향후 추정기는 보정 참조, 기준점, 카메라/변환 지문과 유효영역을 검증해야 한다.

## 픽셀 충분성

픽셀 크기는 거리 대체값이 아니다. 실환경 검증 자료가 있어야 기능별 최소값을 수동 설정한다. 지원 좌표계 source_frame은 판정에 입력된 원본 추론 프레임의 크기이며 저장용 source_frame과 해상도가 다를 수 있다. 검출 box는 이 프레임에 대한 normalized_source_xyxy이고 픽셀 폭/높이는 정규화 box 차이에 프레임 폭/높이를 곱한다. person box는 PPE/pose/fall의 관찰 지표일 뿐 개별 장비/관절 가시성이나 정확도를 보장하지 않는다.

YOLO object 경로는 비율 유지 resize와 중앙 letterbox padding을 사용하고 역변환한 source box를 반환한다. YOLOX person 경로는 비율 유지 resize와 좌상단 배치 padding을 사용한다. model_input 기준은 서로 변환이 다르므로 현재 검증 오류로 거부한다. 프레임 크기 미확인은 resolution_unknown, 설정된 최소값 미달은 too_small, 통과는 sufficient_pixels, null 기준은 not_configured로 기록한다.

## 판정과 Unknown 증거

disabled/observe 모두 검출 객체, PPE/posture, ROI 인원과 위험 판정을 변경하지 않는다. 55% 박스 및 70% 로컬 이벤트 정책도 유지한다. event_action은 별도 옵션이며 현재 preserve만 지원한다. 억제/enforce는 오류로 거부한다.

거리미확인과 픽셀불충분은 독립 상태/이유다. observe 결과는 unknown_evidence_candidate=true이다. 기존 DetectionImageRecorder가 저장하는 레코드에 distance_policy_observations를 연결하고 save_unknown=true인 경우 distance_unknown_evidence_candidate 및 pending_human_review/training_candidate를 표시한다. 전체 prediction_trace에도 저장되므로 프레임/원본 이미지 연결을 유지한다. 기존 Unknown 이유와 원래 PPE/fall 판정을 덮어쓰지 않는다. 자동 ground truth는 만들지 않는다.

저장은 기존 save_images/record_links/save_predictions, types, ROI 대상, cooldown/최소간격에 따른다. 거리 관찰 자체가 저장을 켜거나 새 이벤트/새 레코드 유형을 만들지는 않는다. ROI 밖 사람 등 기존 저장 대상이 아닌 관찰도 판정 trace에는 남지만 영속 증거는 보장되지 않는다. 향후 거리 전용 Unknown 증거를 별도로 추가하려면 보존량/간격/대상과 명시 옵션을 정해야 한다. 범위밖을 기록할 때도 사람을 제거하거나 위험없음으로 바꾸면 안 된다.

## 실환경 확정에 필요한 정보

카메라별 거리 기준, 설치 높이/위치/각도/렌즈/줌과 고정 여부, 원본 해상도/crop/모델 변환, 바닥 기준점과 실측 거리(여러 위치), 기능별 실제 영상/라벨과 요구 검출 성능, 대상/PPE/자세의 크기·가림·조명 조건이 필요하다. 이 자료로 보정 추정기와 기능별 성능을 검증하기 전에는 확정된 검출 가능 거리를 제시할 수 없다. 정책 스키마 완성은 실환경 정확도 보장이 아니다.

## 최종 오프라인 회귀 검증 (2026-10-06)

실행: `C:\access\Camera\Scripts\python.exe scripts/run_safe_regression.py`.
전체 tests 발견 188개, 안전 실행 182개 통과, 실패/오류/skip 0개. 실제 loopback socket을 여는 HTTP/MJPEG/REST 6개는 네트워크 실행 금지에 따라 제외했다. 제외 ID와 미실행 범위는 artifacts/distance_policy_safe_regression.json에 기록한다. runner는 socket 연결/listen/DNS를 차단하고 VideoCapture를 기존 로컬 파일로 제한한다. MQTT는 가짜 wire, 카메라 runtime은 합성 소스/가짜 모델로 검증한다. 실제 카메라, 외부장치, 네트워크 통합, 운영 모델 추론, 실거리 보정/현장 정확도는 실행하지 않았다.

추가 비교 시험은 명시 참조 및 대체 config 상대경로, 무참조 주변 파일 무시, 명시 파일 누락 오류를 검증한다. disabled/observe에서 .5499/.55/.6999/.70 경계의 표시/로컬이벤트, ROI 연결, save_unknown 양쪽 설정의 저장 타입/상태/이유를 비교한다. disabled는 기존 검토/학습후보 상태도 동일하다. observe는 objects/PPE/posture를 그대로 보존하고 거리미확인 메타데이터만 추가한다. calibration_status=valid, event_action=suppress, mode=enforce는 schema 검증 오류이며 문서의 미지원 설명과 일치한다.

## 사용자 승인 거리 목표 (2026-10-06)

camera1/2/3 모두 최대 7.0m를 사용자 설정 목표로 저장했다. 기준은 카메라 바로 아래 바닥 지점(수직투영점)부터 대상 바닥 접점까지의 수평거리(horizontal_ground)이다. 최소거리는 null, mode=disabled, calibration_status=incomplete, event_action=preserve이며 모든 기능의 최소 픽셀 기준은 null을 유지한다. enabled boolean은 이 스키마에 없고 mode=disabled가 비활성 상태를 나타낸다. 7m는 실측 검증된 검출 한계나 정확도 보장이 아니며 보정 완료를 뜻하지 않는다. 보정 추정기가 없는 현재에는 거리 계산이나 7m 밖 이벤트 억제를 수행하지 않는다.

## 카메라별 설치 높이 metadata (2026-10-06)

schema_version=1의 선택 필드 installation을 추가했다. 기존 파일에서 생략/null이면 설치정보 미확인이며 자동 높이/XY/보정을 생성하지 않는다. camera1/2/3 각각 별도 installation 객체에 다음을 저장했다.

- camera_id: 해당 camera1/camera2/camera3 (정책 키와 일치 필수)
- height_reference_floor_id: floor1; mounting_floor_id: floor2
- floors: floor1 elevation_m=0.0, floor2 elevation_m=2.4
- mounting_height_m=2.0 (2층 바닥 위), camera_z_m=4.4 (1층 바닥 기준)
- camera_xy_m=null, direction_degrees=null, calibration_ref=null
- 각 floor의 image_roi=null, calibration_ref=null

높이는 사용자가 제공한 설치정보이며 측량된 광학 중심 보정값을 뜻하지 않는다. 높이 기준층 z=0, 참조층 존재, 층 ID 중복 금지, 유한 높이, camera_z_m=mounting_floor elevation_m+mounting_height_m 일관성을 검증한다. camera_xy_m을 향후 실측 입력할 때는 두 유한 좌표만 허용하며 기본 0으로 채우지 않는다. 카메라별 객체는 독립 로드하고 보정 참조는 공유하지 않는다. 현재 방향·층 ROI·보정 ref는 null만 지원한다. 비null 참조는 해석/보정 기능이 없으므로 조용히 무시하지 않고 검증 오류로 거부한다.

이 단계는 설치정보 저장이다. 층별 homography, 영상의 층 판별, 바닥 접점/몸 중심 3차원 추정, 직선거리 계산, 계단 처리는 구현하지 않았다. 서로 다른 층에 공통 homography를 적용해서는 안 된다. 높이가 알려졌어도 XY와 대상 평면/접점이 미확인이므로 실제 거리 계산은 불가능하다. 현장 자료와 검증된 보정기가 있어야 한다. 현재 max_distance_m=7.0/horizontal_ground/mode=disabled/calibration_status=incomplete/event_action=preserve와 모든 null 픽셀 기준을 유지한다. 실제 영상 판정/위험/55·70/ROI/Unknown 저장 행동을 변경하지 않는다.

설치 metadata 반영 후 최종 safe 회귀: 발견 190개, 안전 실행 184개 모두 통과, 네트워크 시험 6개 제외, 실패/오류/skip 0개. 카메라별 독립 로드·설정 재읽기·높이 관계·잘못된 층/카메라/미지원 보정 참조 검증을 포함한다. artifacts/distance_policy_safe_regression.json에 결과를 갱신했다. 실제 장치/네트워크/운영 모델/실거리 검증은 실행하지 않았다.
