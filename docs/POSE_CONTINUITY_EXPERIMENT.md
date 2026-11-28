# 기존 사람 트랙의 유한 Pose 보조 실험 — 2026-10-05

제품 정의 답변과 운영 적용은 대기 중이다. `PoseContinuityBridge`는 운영 런타임에 연결하지 않은 별도 실험이다. 일반 person detector 출력이나 GT를 수정하지 않는다. 반환값은 기존 ID의 `continuity_only` Pose 증거이며 새 person ID를 만들거나 ROI/person 저장으로 넣지 않는다.

Anchor는 동일 기존 person ID와 Pose의 IoU≥0.5 유일 대응을 2회 이상 확인해야 한다. 필수 8관절 confidence≥0.6, 좌표 유효성, 최소 body span을 확인한다. Pose 없는 드럼 person 오검출은 anchor가 되지 않는다. 보조 단계는 이전 Pose box IoU≥0.3(기존 IoU tracker 기준), 관절 변위율 제한 4 body-diagonal/sec, 서로 유일한 track/Pose 대응을 요구한다. 여러 사람/Pose 오연결·가림·저신뢰·신규 ID·공간/시간 gap은 거절한다. 이 증거만으로 실제 사람 정답을 보장하지 않으며 hallucinated 고신뢰 Pose 위험은 별도 음성 영상 검증 대상이다.

최대 detector 누락 2초, Pose 사이 최대 gap 0.5초다. 연속 Pose가 있어도 마지막 실제 person detector 확인 시간은 갱신하지 않는다. 약한 증거를 만나면 anchor를 지우고 다시 실제 person+Pose 확인 없이 복구하지 않는다. 한 카메라 evidence를 다른 카메라로 넘기지 않는다.

같은 실제 cached 출력으로 S1 개발 후 동일 설정의 S2/S3를 비교했다. reference window는 기존 explicit oracle, 자세 옵션은 temporal descent + verified background + orientation lying이며 fixed thresholds다. 이 실험은 dense cached Pose 가용성 조건이고 실제 기존 주기적 실행의 recall이라고 표현하지 않는다.

| 영상 | person gate만 | bounded fallback |
|---|---|---|
| S1 Fall_05 | person 누락 18, Falling/Lying 0, 확정 0 | 누락 9프레임 보조, Falling 3/Lying 6, 확정 0 |
| S1 Fall_03 | person 누락 14, 초기 Sitting 기준 없음 | 보조 0, 확정 0 |
| S3 Fall_03 | 일부 기존 ID 관측 단절, 확정 0 | 해당 기존 ID 2프레임 보조, Lying 2, 확정 0 |
| S3 ADL_05 | 확정 0 | 기존 ID 2프레임 보조, 확정 0 |
| 나머지 8개 | 확정 0 | 보조 0, 확정 0 |

S1 Fall_05의 마지막 실제 person 검출은 2.208초, 허용 보조는 2.416–4.016초다. 4.224초에는 실제 person 누락이 2.016초라 만료된다. 3.008초 시작 Lying의 2초 확정 시점인 5.024초까지는 이어갈 수 없으므로 현재 bounded fallback에서도 낙상 0/6이다. 앞선 Pose-only 제안의 실험 1/6과 조건을 구분한다. 2초 제한을 실패 영상에 맞춰 늘리지 않았다.

Fall_03은 3.008/3.216초 최소 필수 관절 confidence 0.490/0.458로 anchor를 끊는다. 이후 좋은 Pose만 돌아와도 기존 신뢰 anchor를 자동 재생성하지 않는다. 최초 32개 person-missing 프레임 중 31개 Pose available이라는 통계는 high-confidence 필수 관절과 신뢰 track 지속성을 뜻하지 않는다.

S3에서 화면 내 다른 person 예측은 존재하므로 'person count=0'은 아니지만, 실제 검증했던 특정 ID가 없어진 구간의 보조다. per-track과 per-frame 누락을 혼동하지 않으며 ground truth로 확인한 ID precision을 주장하지 않는다. 6개 ADL의 확정은 모두 0이나 소수 진단셋의 false alarm rate로 일반화하지 않는다.

CPU: 기존 출력만 재생하여 새 모델 호출 0. 실제 S1 Fall_05 매칭 30프레임을 1000회 반복(30,000회), CPU 0.21875초, 평균 약 7.3μs/호출. decode/추론 제외다. 실제 적용에는 누락 시 Pose 추론이 추가 필요하며 앞선 실제 CPU Pose 평균 33.4ms/프레임 기준 9회는 약 0.30초라는 예상 비용이다. 이 추정은 동시 모델 부하나 장기 처리량을 보장하지 않는다. 현재 드럼 학습과 CPU 경쟁 없이 캐시만 사용했다.

6개 새 단위시험은 신규 ID 생성 금지, 반복 anchor 필요, detector deadline 불연장, 다중 대응/저신뢰/가림/누락/변위/시간/카메라 경계 거절을 검증한다. 전체 안전 회귀 159개 통과, 실패/오류 0, 네트워크 시험 7개 제외. 모델/운영 설정/경보는 변경하지 않았다.

산출물: 최종 `analysis/pose_continuity_cached_20261005_final/summary.json` 및 per-frame files, 비용 `analysis/pose_continuity_cached_20261005/costs.json`, 최종 회귀 `analysis/pose_continuity_stage_20261005_final`. 해상도 변경/현재 primary의 가림도 anchor 취소 조건으로 확인했고 최종 재생 결과는 동일하다. 입력 cached Pose는 기존 실제 모델 출력이며 synthetic 성능 결과로 대체하지 않았다.

현재 경계: 짧은 누락에서 Falling과 초기 Lying 단절은 줄지만, 실제 긴 누락·기준 없음·관절 저신뢰로 남은 0/6은 해결하지 못한다. 이후 필요한 입력은 연속 사람/Pose/ID의 완전 GT(다중 사람·가림·드럼 포함), 허용 누락 수명과 오연결 허용 기준이다. 제품 정의 답변 전 운영 활성화나 장기 gap 연결은 진행하지 않는다.
