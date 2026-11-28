"""카메라별 실시간 감지 루프 오케스트레이션 패키지.

프레임을 받아 vision_ai 판정 → event 저장(`lifecycle`) → 마크로버 전송
(`markrover_client`)까지 이어주는 계층이다. 이 패키지 자체는 판정 로직도, DB 스키마도
새로 정의하지 않는다 — 이미 있는 조각들(`vision_ai/pipelines`, `services/event`,
`services/pipeline_config`)을 실제로 돌아가게 연결하는 책임만 진다.

`*_processing.py`(프레임 하나 처리)와 `*_loop.py`(NVR 스트림을 계속 읽는 무한 루프)를
분리한 이유: 전자는 순수 함수에 가까워 실제 NVR/GPU 없이 단위테스트가 가능하지만, 후자는
비동기 스트림 소비·재연결이 핵심이라 통합/수동 확인에 더 가깝다.
"""
