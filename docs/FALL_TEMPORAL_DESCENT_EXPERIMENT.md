# 하강→회전 시간 후보 실험 — 2026-10-05

`ExperimentalPoseClassifier(temporal_descent=True)`는 빠른 hip 하강, 접힌 하체, 낮아진 hip height, 정렬된 torso/leg로 하강 후보를 시작한다. 기존 confidence/속도/geometry threshold 그대로 사용한다. 최대 수명은 기존 maximum_gap_seconds=2이며 기립 회복·hip height 상승·저신뢰/가림/Pose 누락·트랙 변경·시간 gap·카메라 이동으로 취소된다. 후보는 그 자체로 Falling이나 확정이 아니다. 후보 수명 내 이후 하체 축 회전이 관측되어야 Falling으로 이어진다. Lying 2초 확정 요구는 그대로다. 기본값 False이고 운영 경로에 활성화하지 않았다.

S1에서만 설계했다. 실제 Fall_05 PTS에서 2.000초 하강 후보, 2.416/2.608/2.816초 Falling 3프레임, Lying 8프레임을 관측했다. 동일 프레임 조건의 Falling 0→3이며 Unknown 14→11이다. 원래 6개 낙상 분모의 확정은 여전히 0/6이다. S1 ADL 2개에는 후보/확정 0, 초기 앉음 Fall_03은 upright 기준 없음으로 계속 Unknown이다.

중요 정정: 원본 Fall_05의 CSV 길이는 5초, falling interval 1.8–5초로 표기되어 있지만 decoder PTS는 5.824초까지 관측된다. 이전 보고의 'Lying 이후 2초 미만 영상만 남았다'는 잘못된 추정이다. Lying 3.008→4.016초의 연속 관측은 1.008초이며, 4.224초 Crouching이 arming/연속성을 취소한다. 4.416초 다시 Lying, 4.624/4.816초 Unknown, 5.024초 Lying 후 다시 Unknown이다. 현재 실패의 직접 원인은 누운 상태 자세 판단 불연속이다. 원본 프레임을 복제하거나 종료 시간으로 확인을 보간하지 않았다.

S2/S3는 동일 고정 threshold/reference/5FPS로 진단했으며 이미 검토한 자료라 독립 acceptance set은 아니다. S2 ADL_09에서 하강 후보가 발생했지만 Falling/확정은 0이다. 회복 취소 조건의 최종 고정 재검증은 55샘플 중 후보 1프레임, false confirmed 0이다. 나머지 S2/S3 7개에서는 하강 후보 0이며 기존 자세 결과와 동일하다. S2/S3를 보고 임계값을 조정하지 않았다. 후보를 false alarm과 섞어 성공률을 계산하지 않는다.

단위시험은 빠른 앉기/쪼그림 후보와 확정의 차이, bending, 느린 의도적 낮춤, upright 기준 없음, 회복/부분회복, 만료, Pose 누락/저신뢰, track change, gap을 검증한다. 동일 joint 궤적의 빠른 의도적 눕기는 낙상과 구분할 수 없고 synthetic에서는 확정된다. 이는 실험의 알려진 false-confirmed 위험으로 시험에 명시했으며 실제 영상 성능이 아니다. 실제 빠른 의도적 눕기 음성 영상과 요구사항이 필요하다. 무조건 새 입력 조건을 조용히 추가하거나 duration을 줄이지 않았다.

최종 회귀 150개 통과, 네트워크 시험 7개 제외. 처음 전체 회귀에서 기존 비동기 worker 2초 대기 시험 1개가 실패했고, 해당 단독 시험(0.653초)과 전체 재검증이 통과했다. 실패 기록도 보존했다. 영상 CPU 배치는 종료하고 모델/decoder 자원을 닫았다. 공유 CPU 부하 중 S2 ADL_09 Pose 55회가 14.68초여서 앞선 소규모 평균 비용과 동일 처리량을 보장하지 않는다.

산출물: `analysis/public_pose_temporal_descent_20261005_final`, `analysis/fall_temporal_fixed_s2s3_20261005`, `analysis/fall_temporal_fixed_s2adl09_20261005_final`, `analysis/fall_temporal_stage_20261005_final_retry`. 모든 실제 영상은 기존 파일만 사용했다.

다음 최소 입력: 의도적 빠른 눕기·빠른 앉기/쪼그림을 낙상 확정에서 반드시 제외해야 하는가? 그렇다면 joint geometry만으로 부족한 행동/접촉/상황 기준과 해당 음성 영상의 GT가 필요하다. 우선 실제 Fall_05의 4.224초와 4.624초 이후 누운 프레임을 사람 GT로 검토해 geometry 불연속 원인을 확인할 수 있다.
