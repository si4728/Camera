# Current Architecture

기준일: 2026-09-22

## 조사 결과

작업공간에서 기존 AI Camera 프로그램의 소스, 실행 파일, 모델 패키지, 설정 및 로그를 찾지 못했다. 따라서 기존 Build/Run 재현, Current Flow 추적, 의존성·라이선스 식별 및 성능 기준 측정은 수행할 수 없다.

확인된 입력 자료는 개발 계획서, 제품화 계획서, 열화상 카메라 사양/견적 자료이며 신규 프로젝트는 존재하지 않았다.

## 신규 기준 구조

```text
CameraRegistry -> StreamSupervisor -> Camera StreamWorker
                                      |-> FrameSource adapter
                                      |-> FrameBroker (bounded/latest-first)
                                      `-> WorkerHealth
```

- Domain 객체는 외부 영상 라이브러리에 의존하지 않는다.
- 카메라마다 독립 Worker를 사용하여 장애를 격리한다.
- FrameSource는 실제 RTSP와 시험용 Source가 동일 계약을 구현한다.
- 느린 소비자 때문에 수신이 멈추지 않도록 bounded queue에서 오래된 프레임을 제거한다.

## 확인 필요

기존 소스와 모델이 별도 위치에 있다면 이 문서를 다시 작성하고 Characterization Test를 먼저 추가해야 한다.

