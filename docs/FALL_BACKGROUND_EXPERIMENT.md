# Fall 배경 안정성 실험 — 2026-10-05

사람의 발 이동을 카메라 이동의 증거로 취급해 정상적인 기준축을 지우던 경로를 분리했다. `ExperimentalPoseClassifier`에 선택적 `scene_stability_check`를 추가했다. 독립 배경 증거가 True일 때만 발 이동으로 기준축을 초기화하지 않는다. False는 카메라 기준을 초기화하며 None이나 콜백 없음은 기존 보수적 발 이동 제한을 적용한다. 기본 운영 런타임에는 활성화하지 않았다.

`BackgroundStability`는 초기 영상 배경에 대한 특징점 추적/역추적/RANSAC affine을 사용한다. 사람 및 Pose box 주변을 마스킹하고 여러 배경 영역의 충분한 inlier, 미세 이동·회전·scale 조건을 모두 확인한다. 320×180 기준 translation 1.5px, rotation 0.5도, scale 0.005 한도; 배경 포인트 부족은 Unknown이며 임의로 stable이라 가정하지 않는다. 이 수치는 실험 설정이며 현장 검증값이 아니다. 몸 joint로 장면 안정성을 추정하지 않는다.

S1 개발 영상: 기존 Pose-only dense 진단과 동일한 입력·threshold·upright reference window로 비교했다. ADL_11 Unknown 33→30, Standing 8→11. ADL_15 변화 없음(Bending 3). Fall_03은 처음부터 앉아 upright 기준이 없어 그대로 실패한다. Fall_05 Unknown 23→14, Lying 0→8, 낙상 확정 0→0. Pose 제안은 camera person 검출과 독립된 실험이며 일반 person 검출을 교체하지 않는다. S1 낙상 person-missing 32프레임 중 Pose available 31 통계는 별도로 유지한다.

Fall_05 실제 keypoint overlay를 확인했다. t=2.000/2.208초의 hip descent speed 1.030/1.363은 기존 threshold 1을 넘지만 support axis alignment 0.963/0.987 때문에 Falling의 회전 조건을 충족하지 않는다. t=2.416초에 alignment 0.680으로 회전 조건에 들어올 때 speed는 0.512로 이미 떨어졌다. 서로 다른 시점의 운동 단계를 같은 프레임에서 요구하는 조건이 남은 차단 요인이다. 이를 해결하려면 하강 시작과 이후 회전을 연결하는 시간 상태의 명세 및 빠른 앉기·쪼그림·의도적 눕기 음성 영상 검증이 필요하다. 임계값을 낮추거나 Falling을 허위 확정하지 않았다.

정정: Lying은 3.008초부터 보이며 실제 영상은 약 6초로 2초 이상 남아 있다. 이전 잔여 구간 2초 미만 설명은 CSV의 약 5초 표기에 따른 잘못된 추정이었다. 실제 PTS에서는 4.224초 Crouching 및 4.624초 이후 Unknown이 연속 Lying을 끊는다. 직접 병목은 누운 상태의 자세 판단 불연속이다. 이미 누운 상태/기준 없음/가림은 계속 미지원·Unknown으로 기록한다. 전체 기존 6개 낙상 smoke 결과 0/6은 바뀌지 않았으며 이번 실험 결과를 별도 독립 수용시험이라고 표현하지 않는다.

비용: S1 기존 실제 16프레임 CPU Pose inference 평균 33.4ms, 최대 43.7ms(첫 cold inference 포함). 배경 확인 평균 5.2–25.0ms/샘플. 작은 샘플 실험 비용이며 장기 서버 처리량을 보장하지 않는다. Pose dense 5FPS는 기존 주기적 후보 방식보다 모델 호출을 늘리며 오검출·추적 병합 위험이 있다. S1 2개 ADL 영상 낙상 확정은 0건이지만 false-alarm rate의 모집단 추정은 아니다.

산출물: `analysis/public_pose_background_stability_20261005`의 summary, per-frame geometry/background metrics, costs, transition_keypoints.jpg. 회귀 `analysis/fall_background_stage_20261005_final`: 145개 통과, 실패/오류 0, 운영 네트워크 테스트 7개 제외. 고정배경/이동배경/무특징, 인증/저장/녹화 회귀와 기존 posture 안전조건 포함.


## 고정 S2/S3 진단 결과

8개 영상에 개발 단계에서 고정한 동일 threshold/reference window/5FPS를 사용했다. 이미 검토한 자료이므로 독립 acceptance set은 아니다. `analysis/fall_background_fixed_s2s3_20261005_run2/summary.json` 참조. 첫 실행은 object detector JPEG 입력 계약을 놓쳐 종료했고 두 번째 실행은 기존 정규화 함수를 사용해 완료했다.

S2 ADL_09 Unknown 41→30, Sitting 0→5, Crouching 0→2. S3 Fall_03 Unknown 22→19, Lying 0→2, Sitting 0→1. 나머지 6개 영상의 주요 자세 결과는 동일하다. 모든 ADL 낙상 확정 0, 모든 낙상 영상 확정 0이다. 개선은 기준 유지와 일부 자세 관측이며 낙상 recall 개선을 주장하지 않는다.

4개 S2/S3 낙상 sampled frame은 110개이며 Pose 없음 41개(5+14+2+20), 일반 person 검출 없음은 1개이고 그 프레임에서도 Pose가 없었다. S1의 person 검출 병목과 S2/S3의 Pose 누락 병목을 분리한다. S3 Fall_16은 31샘플 중 Pose 20개 누락과 저신뢰 초기 joint 때문에 upright 기준을 만들지 못한다. per-frame 기록에 이유와 track 결과를 남겼다.

현재 Falling→Lying 2초 명세에서 0/6을 해소하려면 시간 순서로 하강→몸 회전을 연결하는 별도 후보 상태와 누운 상태의 연속 자세 판단 검증이 필요하다. 빠른 앉기/쪼그림/의도적 눕기/실제 camera motion의 완전 GT가 추가로 필요하며 Fall_05의 실제 누운 프레임과 불연속 자세 판단을 검증해야 한다. 기본 threshold나 지속시간을 바꾸지 않았다. CPU 집중 실행은 종료했고 모델·decoder 자원은 닫았다.
