# 최종 오프라인 자동 검증 결과

2026-10-05. 최종 코드로 **전체 wrapper를 실제 실행해 exit code 0**을 확인했다.
최종 실행 경로: `analysis/comparison_20261005_e2e_run2`.

## 한 명령 실행 증거

1. 기존/신규 unittest 72개 통과: `analysis/comparison_20261005_e2e_run2_tests.log`.
2. 같은 checkpoint의 640 CPU ONNX export 완료. 재학습하지 않았다.
3. 동일 RGB letterbox tensor로 fused PyTorch↔ONNX raw 출력 16개 통과.
4. external_test 667장·949 GT 중 person 433개 전체 비교 완료.
5. 6,796장 split encoded hash/알려진 sequence 교집합 없음.
6. validation 64장 threads 1/2/4 비교 완료, 모든 출력이 4 threads와 허용오차 내 동일.
7. 마지막 evidence gate: `validation.json` status=passed, issues=[], wrapper exit=0.

정확도 전체 threshold 지표와 dataset content hash는 이전 완결 실행
`comparison_20261005_run2`와 동일했다. 실제 한 번의 wrapper 실행을 검증했으며
구성 단계별 시험만으로 전체 실행 성공을 대체하지 않았다. 앞선 중단 실행은
원본 그대로 보존하고 `INCOMPLETE.md`로 구분했다.

## 정확도와 속도

동일 confidence=0.25, TP IoU≥0.50 기준:

|후보|P|R|FP|FN|작은 사람 R|이번 p95 ms|첫 실행 p95 ms|
|---|---:|---:|---:|---:|---:|---:|---:|
|320 기본|0.903|0.898|42|44|0.861|39.9|27.3|
|320 2×2 타일|0.812|0.956|96|19|0.948|151.5|101.7|
|640 동일 가중치|0.912|0.954|40|20|0.945|90.5|61.3|

작은 사람은 후보와 무관하게 GT를 320 full-frame letterbox로 환산한 높이
<32px이다. 640은 **external_test 결과에서 선정한 실험 후보**이며 독립 검증
이전 운영 기본값에 적용하지 않는다. 타일과 비슷한 recall을 더 적은 FP와
낮은 지연으로 얻었지만 320 기본보다 느리다. 운영 threshold는 아직 선정하지 않았다.

절대 지연은 실행 간 변동했다. 원인/시스템 배경 부하/온도 등은 측정하지 않아
특정 원인을 단정하지 않는다. 상대 순위가 재현됐어도 절대 지연이나 실제
다채널 용량이 안정적으로 보장됐다고 기록하지 않는다.

각 p95는 해당 후보·operating confidence별 **667장×2회=1,334개** latency
표본의 percentile이며, 전체 CSV에는 3후보×2threshold×1,334=8,004행이 있다.
후보별 confidence 0.001/0.25/0.40마다 첫 이미지 10회 warmup을 제외한다.
시간 범위는 JPEG decode→RGB letterbox→CPU ONNX→NMS이며 타일 JPEG 재인코딩,
4회 추론, global NMS도 포함한다. 파일 읽기/카메라 수신/tracking/event/Web는 제외한다.
실행 순서를 이미지/반복별 회전했고 batch=1, ORT intra-op=4/inter-op=1,
sequential, OpenCV=1이다. CPU 모델/코어는 권한 제한으로 미확인이다.

스레드 비교는 별도 validation 64장에서 수행했다. 640의 threads 1/2/4 p95는
225.4/140.0/87.4ms였고, 세 후보 모두 4 threads가 측정된 설정 중 p95 최저였다.
이는 이 표본·설정에 한정한 결론이다.

## FN36과 FN44의 관계

기존 분석의 strict FN 36은 IoU<0.10, low-IoU 8은 0.10≤IoU<0.50이다.
성능 지표에서 TP는 IoU≥0.50이므로 **FN44=36+8**이다. 하나의 GT는 하나의
상태에만 속해 중복 집계하지 않는다. 예측이 있으나 IoU가 부족하면 그 GT는 FN,
그 non-TP 예측은 FP에도 속한다. 이는 GT와 prediction의 별도 오류 집계다.
동일 클래스에서 양의 IoU 내림차순 greedy 1:1 matching을 사용한다.

## 실제 수정과 추가 검증

`StreamWorker`의 factory 생성이 try 밖에 있어 생성 예외가 thread를 종료시키는
결함을 신규 모의 시험으로 재현했다. 생성/open/read를 같은 기존 backoff 복구
경로로 넣고 생성되지 않은 source는 close하지 않도록 수정했다.
4/8채널 모의 수신·장애격리·동적 제거·종료 및 생성 실패 복구 시험을 통과했다.
자세한 경로와 범위는 `test/MOCK_MULTICHANNEL.md`를 참조한다.

모의 문자열 frame은 H.264/실제 네트워크/AI 부하를 대표하지 않는다. 제품
4/8채널 성능, drop≤1%, 72시간/7일 시험 통과로 해석하지 않는다. split 감사도
re-encode/변형/near-duplicate나 모든 누출이 없음을 증명하지 못한다.
PyTorch parity는 같은 tensor의 raw 출력이며 독립 Ultralytics 전처리/NMS parity는 아니다.

## 재실행과 남은 경계

프로젝트 루트에서 새 output을 지정한다:

```powershell
..\Scripts\python.exe -B training\cpu\validate_offline_comparison.py `
  --output analysis\comparison_next_run --threads 4 --warmup 10 --repeats 2
```

모의 스트림 회귀시험만 실행:

```powershell
..\Scripts\python.exe -B -m unittest tests.test_multichannel_stream -v
```

기존 결과 파일/데이터/모델은 보존했고 보안/운영 설정은 변경하지 않았다.
운영 카메라·릴레이·경보·외부 공유·배포/push는 실행하지 않았다.
Git 메타데이터가 없어 git diff/status 검증은 불가능하다.

전체 프로젝트 완료는 아니다. `OFFLINE_COMPLETION_GATES.md`에 나머지 요구사항을
추적한다. PPE/Fall 범위·확정시간, 보존기간/용량/삭제 정책, 외부 interface와
alarm 정책, 기준 H/W와 정확도/오경보 수용 기준은 결정이 필요하다. 실제 장치
호환성·독립 데이터·장기/다채널 운영시험은 입력/별도 승인이 필요하다.
보안 기능은 현 상태 유지 지시에 따라 보류한다.
# 후속 검증: RTSP RGB 경로

최신 우선순위는 영상 판단이다. 이후 영상 관련 **55개/3.253초**, 영상 전용 반복
**13개**가 통과했고 관련 코드 해시 일치/51개 Python AST parse를 확인했다.
현재 기준은 `VIDEO_JUDGMENT_STATUS.md`이며 아래 전체 110개는 이전 단계 기록이다.
MQTT/relay/이벤트 확장과 프로토콜 감사는 중단했으며 현장 정확도는 미검증이다.

최신 저장 내구성/MQTT wire/Pose 실험 단계 전체 suite는 **110개/7.954초, OK**다.
관련 29개 반복 회귀 및 전후 코드 해시 일치도 확인했다. 상세 구현/한계는
`DURABLE_MQTT_POSE_STATUS.md`를 따른다. 운영 broker/장치/실제 정확도 검증은 아니다.

2026-10-05 worker/event 로컬 연결 및 외부 계약 후 최종 전체 suite는
**91개/5.933초, OK**, 해당 신규 10개 회귀 재실행도 통과했다.
실행 전후 관련 코드·fixture SHA256이 동일했다. 상세 범위와 미완료 항목은
`SAFETY_INTEGRATION_STATUS.md`에 관리한다. 기존 81/74개는 앞선 단계 기록이다.

2026-10-05 후속 PPE/Fall 계약 연결 이후 전체 suite는 **81개/5.111초, OK**다.
신규 7개 회귀 재실행도 통과했고 두 기존 ONNX 모델은 세 RGB fixture씩 반복 CPU
실행했다. 자세 분류·후보 선정·운영 worker/event 연결은 아직 미완료다.
범위와 권리/데이터 입력은 `SAFETY_PIPELINE_STATUS.md`에 기록했다.

RTSP rgb24→JPEG 추론/증거/클립 및 웹 snapshot/live 연결을 수정하고 두 회귀를
추가했다. 최종 전체 suite는 74개 테스트, 5.109초, OK다. 기존 72개 전체 wrapper
실행 이후의 수정이므로 과거 wrapper가 이 추가 수정까지 검증했다고 표현하지 않는다.
기존 비교 지연에는 RTSP decode/재인코딩/웹이 포함되지 않는다.
요구사항의 확정값, 남은 입력, 검증 시점/해시와 지연 해석은
`REMAINING_DECISIONS.md`를 최신 기준으로 참고한다.
