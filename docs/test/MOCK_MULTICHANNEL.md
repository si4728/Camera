# 모의 다채널 장애격리·복구 회귀시험

2026-10-05. 실행: 프로젝트 루트에서

```powershell
..\Scripts\python.exe -B -m unittest tests.test_multichannel_stream -v
```

`tests/test_multichannel_stream.py`는 전용 mock factory만 사용한다. URL은
테스트 객체의 placeholder이고 network adapter를 호출하지 않는다. Frame payload도
모의 문자열이며 RTSP/H.264 decode·AI 모델·운영 카메라·릴레이·경보를 실행하지 않는다.

## 검증한 요구사항

- 4채널·8채널 worker를 함께 실행해 채널마다 frame 수신과 queue overflow를 검증.
- cam0 최초 read 장애 후 1회 backoff/재연결로 복구하고 나머지 채널 reconnect=0 확인.
- 각 broker가 해당 camera_id의 최신 frame을 유지하는지 확인.
- 한 채널 동적 제거 후 나머지 채널 수신이 계속되는지 확인.
- `stop_all` 후 모든 mock source가 닫히고 남은 worker 상태가 STOPPED인지 확인.
- source factory 자체의 최초 예외도 backoff/재시도로 회복하고 다른 채널은 영향 없음.

## 재현·수정한 결함

기존 `StreamWorker._run`은 `source_factory(camera)`를 try 밖에서 실행해
adapter 생성 예외가 worker thread를 종료시켰다. 신규 회귀시험이 이를 재현했다.
생성 경로를 기존 open/read 복구 범위에 넣고 생성되지 않은 source는 close하지
않도록 수정했다. 보안/운영 설정은 변경하지 않았다.

## 증거와 한계

최종 전체 suite는 `analysis/final_stream_recovery_tests.log`에 기록한다.
새 end-to-end wrapper 실행에서도 동일 suite를 가장 먼저 실행한다.
이 시험의 queue drop은 의도적으로 consumer를 두지 않아 발생시킨 현상이며
제품의 drop≤1% gate를 통과했다는 뜻이 아니다. 모의 source의 짧은 wait/작은
payload는 실제 codec, 네트워크, AI CPU 부하나 4/8채널 운영 처리량을 대표하지 않는다.
NFR-P01~P07·72시간/7일·실장비 M2는 기준 장비와 별도 승인이 필요하다.
