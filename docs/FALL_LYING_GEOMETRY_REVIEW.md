# Fall_05 누운 상태 불연속 검토 — 2026-10-05

실제 프레임과 관절 overlay를 확인했다. 3.808–5.824초에서 사람은 계속 누워 있으며 4.224초는 실제 쪼그림이 아니다. 원본 keypoint confidence의 필수 8관절은 모두 유효하며 해당 구간 최저값은 약 0.803이다. 실제 GT의 Walking→Fall 설명 및 프레임을 함께 확인했고 source CSV의 길이 표기보다 decoder PTS를 우선했다.

실제 4.224초 geometry: hip-height 0.2669(lying limit 0.25보다 높음), leg-axis alignment 0.2609(수평 허용 0.35 안), torso-leg alignment 0.9213. torso-axis alignment는 약 -0.2214다. 4.624초 이후도 hip-height 0.257–0.275로 높아져 Unknown이지만 torso와 legs는 계속 수평에 가깝다. 좌표 decoding이나 낮은 confidence 문제가 아니라 height-only 경계와 Crouching의 수평 torso 허용 문제다.

수정: Crouching은 torso가 lying-axis 범위 안의 수평 상태일 때 선택하지 않는다. 기존 정책 임계값을 사용하며 실제 누운 자세를 Crouching으로 잘못 확정하던 우선순위/geometry 충돌을 차단한다. 해당 실제 keypoint fixture를 회귀시험에 보존했다. 기본 Crouching→Unknown 수정은 보수적이며 운영 경보를 생성하지 않는다.

추가 `orientation_lying=True`는 검증된 고정 배경·upright 기준·유효 필수 관절을 요구한다. hip-height만으로 배제된 경우에도 torso/leg 각각의 축 수평성(기존 0.35)과 torso-leg 정렬(기존 0.7)이 함께 성립할 때 Lying으로 판단한다. 임계값을 0.25→0.28로 맞추지 않았다. 이는 방향 기반 '누운 자세' 실험이며 바닥 접촉이나 사고 의도를 증명하지 않는다. 기본 OFF이며 운영 런타임에서 활성화하지 않았다.

S1 개발 원본 동일 프레임 비교:

| 영상 | height gate | orientation 증거 |
|---|---|---|
| ADL_11 | 후보 0 / 확정 0 | 동일 |
| ADL_15 | 후보 0 / 확정 0 / Bending 3 | 동일 |
| Fall_03 | 초기 Sitting, upright 기준 없음 | 동일 Unknown, 확정 0 |
| Fall_05 | Falling 3 / Lying 8 / Unknown 12 / 확정 0 | Falling 3 / Lying 15 / Unknown 5 / 확정 표시 5프레임 |

Fall_05 Lying은 실제 PTS 3.008–5.824초 연속 2.816초로 관측되며 확정 시작은 5.024초다. 확정 표시 5프레임은 하나의 연속 낙상 후보이고 5개 독립 사건이 아니다. Unknown을 Lying으로 바꾸는 grace, 누락 구간 시간 보간, 끝프레임 복제는 사용하지 않았다. 이번 명확한 geometry 수정으로 관측 충분성이 확보되어 grace를 추가할 필요가 없었다.

기존 6개 낙상 운영 smoke 0/6은 원본 결과로 유지한다. S1 개발 영상 한 개 성공 후 드럼 추가 학습 종료를 확인해 고정 S2/S3 8개 영상도 동일 조건으로 비교 완료했다. S2/S3의 방향 옵션 전후 자세/확정 결과는 동일하며 낙상 4개 확정 0, ADL 4개 확정 0이다. S1을 합한 새 실험은 낙상 1/6, ADL 오확정 0/6이지만 개발/진단 영상이며 독립 수용시험이나 현장 recall 개선으로 표시하지 않는다. 입력 reference window는 시각 확인한 oracle이고 실제 운영이 자동 제공하지 않는다. S1은 cached real pose를 사용했다. S2/S3는 기존 저장의 '미탐/미probe' 합침 때문에 한 차례 실제 inference를 사용하고 raw pose를 캐시해 이후 반복 추론을 피했다. 세션은 종료했다.

검증: 실제 관절 fixture, upright bending/crouching/sitting이 Lying이 아님, 배경 불안정/미확인 및 저신뢰 관절의 Unknown, 기존 temporal 상태/2초 확정/누락 취소 시험. 안전 회귀 `analysis/fall_orientation_stage_20261005`: 153개 통과, 실패/오류 0, 네트워크 시험 7개 제외. 운영 서버·모델·threshold·경보는 변경하지 않았다.

산출물: `analysis/fall_lying_breakdown_20261005/lying_keypoints.jpg`, `geometry.json`, `analysis/public_pose_orientation_lying_20261005` per-frame/state summary, `tests/fixtures/fall05_horizontal_body.json`. S1 관절 분해는 새 model session 없이 완료했다.

S2/S3 고정 비교 및 pose 캐시는 `analysis/fall_orientation_fixed_s2s3_20261005`; 샘플별 실제 PTS/geometry 지원 여부의 요약은 `analysis/fall_lying_breakdown_20261005/support_summary.json`이다. 유효 관절 비율과 Pose가 없는 샘플을 분리하며, Pose confidence를 자세 정답률로 표현하지 않는다. 초기 Sitting/Lying과 낮은 confidence/누락 뒤 기준 복구 불가는 여전히 별도 실패로 남는다.

제품 최소 결정: 이 기능을 '빠른 비정상 하강 뒤 지속적으로 누움/쓰러짐 의심'으로 정의할 수 있는가? 사고성 낙상만으로 한정하고 빠른 의도적 눕기를 제외해야 한다면 Pose만으로는 부족하며 해당 음성 영상/행동·접촉·상황 기준이 필요하다. 초기 Sitting/Lying과 심한 가림/필수 관절 누락은 계속 Unknown 지원 경계다.
