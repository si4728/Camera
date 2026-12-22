# 메인 콘솔 카메라 TRUE/FALSE 제어

- 작성일: 2026-12-03
- 대상: config 기반 `VideoApplicationRuntime`과 메인 Dashboard

## 사용 방법

메인 콘솔의 가장 아래 **카메라 사용 설정**에서 각 카메라의 버튼을 선택한다.

- **TRUE · 사용**: 설정의 카메라 `enabled`를 true로 저장하고 해당 카메라의 수신·AI를 시작한다.
- **FALSE · 미사용**: 해당 카메라의 수신·AI를 중지하고 수락한 녹화 프레임을 마무리한 뒤 영상 카드에서 제외한다.
- FALSE인 카메라도 하단 관리 목록에는 남아 있으므로 다시 TRUE로 바꿀 수 있다.
- 변경 성공 후 화면을 새로 불러와 활성 카메라만 표시한다. 서버 프로세스는 재시작하지 않는다.

새 코드를 실행 중 서버에 처음 반영하려면 기존 서버를 한 번 재시작해야 한다. 그 이후 버튼 조작은 서버 재시작 없이 적용된다. config 파일을 수동 편집한 경우에는 기존처럼 재시작이 필요하다.

## 동작 범위

- 비활성 카메라는 영상 카드·ROI·라벨링·녹화 제어 카드 자체를 HTML에 생성하지 않는다.
- 해당 카메라의 이미지 URL도 생성하지 않아 숨겨진 카드가 계속 미리보기를 요청하지 않는다.
- 비활성 카메라의 Snapshot/Live 요청을 거부하며 기존 Live 요청도 종료한다.
- 하단 제어에는 등록된 모든 카메라를 표시한다. 모두 OFF여도 다시 켤 수 있다.
- 켜거나 끄는 대상의 수신·분석 작업과 녹화만 변경하며 다른 카메라는 계속 동작한다.
- 다시 켤 때 녹화 객체를 새로 준비하고 추적·Pose·화면의 이전 결과를 초기화한다.
- 객체·차량·PPE·Pose 모델은 활성 카메라가 함께 사용한다. 마지막 카메라가 꺼지면 해제하고 다음 활성화 때 한 번씩 로드한다. [공유 추론 설정](SHARED_INFERENCE.md)을 참고한다.

## 저장·녹화·오류

- `config/cameras.json`의 해당 카메라 `enabled`만 원자적으로 갱신한다.
- 다른 카메라·입력 URL·ROI·AI·신뢰도·녹화 설정과 기존 자료를 유지한다.
- 카메라 OFF는 `video_recording.enabled` 설정을 변경하지 않는다. 다시 ON하면 저장된 녹화 설정을 사용한다.
- 모델 준비 또는 설정 저장에 실패하면 활성 상태를 바꾸지 않고 준비한 리소스를 정리한다.
- 저장 후 Runtime 적용에 실패한 경우 설정과 대상 리소스를 되돌리는 경로를 제공한다.
- 활성 수 상한, 입력 미설정, 잘못된 true/false, 설정 변경 충돌 등을 검증한다.
- 녹화 마무리나 모델 준비 중에는 버튼이 변경 중으로 표시된다. 성공 여부가 확인되기 전까지 재요청하지 않는다.

## API

```http
PUT /api/v1/cameras/camera3/enabled
Content-Type: application/json

{"enabled": false}
```

성공 응답 예:

```json
{"camera_id": "camera3", "enabled": false, "applied": true}
```

문자열 `"false"`, 숫자 0/1, 추가 필드는 허용하지 않는다. 다른 출처의 제어 요청도 거부한다.

실시간 카메라 제어 연결이 없는 구형 단일 카메라 실행 모드에서는 하단 버튼을 비활성화하고 안내한다. config 기반 영상 서버에서 사용한다.

## 검증

GitHub에서 확인할 수 있는 최종 결과 요약: [2026-12-03 검증 결과](verification_261203.json). 원본 로그·영상·로컬 설정은 저장소에서 제외한다.

- 반복 ON/OFF 시 Worker·모델 중복 및 다른 카메라 재시작 없음.
- 모든 카메라가 OFF인 시작 상태에서 첫 카메라 ON 및 분석 상태 전달.
- 카메라 OFF 시 녹화 마무리, 녹화 설정 보존 및 재활성화 시 새 녹화 객체 사용.
- 설정 저장 실패, 모델 로딩 실패, Runtime 적용 실패의 복구.
- 비활성 카드·이미지 URL 제외, 하단 모든 카메라 버튼 유지, 하단 배치 확인.
- 실제 localhost HTTP PUT → 설정 → Runtime → Dashboard/Snapshot 연결 시험.
- 실제 현재 설정 렌더링: camera4·5·6만 영상 카드에 표시, 하단 제어는 6개.
- JavaScript 문법 검사.

신규 관련 테스트 12개를 직접 실행해 통과했다. 브라우저 자동화 도구는 초기화 오류로 두 차례 실패했으므로 실제 브라우저 클릭·화면 육안 검증은 완료로 표시하지 않는다.

최종 오프라인 회귀는 **302개 실행·302개 통과**, localhost 관련 19개는 오프라인 실행에서 제외하고 전체 321개 시험에서 실행했다. 결과는 `artifacts/camera_enabled_safe_regression_261203.json`에 저장했다. JavaScript 문법 검사와 변경 파일 공백 점검도 통과했다.

최초 전체 회귀에서는 기존 `test_actual_worker_to_rest_and_recovers_model_failure`의 localhost 이벤트 조회가 2초 제한에 걸렸다. 이 시험은 단독 재실행에서 0.805초로 통과했다. 아래 동기화 보완 후 최종 전체 회귀는 **321개 실행·321개 통과, 실패·오류·skip 0개, 141.449초**다. 결과는 `artifacts/camera_enabled_verification_261203.json`과 `artifacts/camera_enabled_full_tests_261203.log`에 기록했다. 실패를 숨기기 위한 timeout 변경이나 시험 제외는 하지 않았다.

```powershell
..\Scripts\python.exe -B -m unittest tests.test_camera_enabled_controls tests.test_camera_enabled_loopback -v
..\Scripts\python.exe -B -m unittest discover -s tests -t . -v
```

재검증 중 기존 Pose 통합 시험에서 연속 프레임 주입이 AI 샘플링 간격보다 빨라져 한 프레임이 생략될 수 있는 조건도 확인했다. 시험이 Worker의 처리 간격을 지키도록 하고, 이벤트 API 시험은 해당 프레임 전체 처리가 끝난 뒤 조회하도록 동기화했다. 판정 조건·시간 제한은 변경하지 않았다. 이 두 시험과 신규 제어 시험을 묶은 14개 재검증을 통과했다. 재시험 실패 기록은 `artifacts/camera_enabled_retry1_failed_261203.json`과 해당 로그에 보존했다.

작업 중 실제 사용자 config의 camera1·2·3=false, camera4·5·6=true는 유지했다. 기능 시험의 ON/OFF는 임시 설정과 합성 영상만 사용했다.
